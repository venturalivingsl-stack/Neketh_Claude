"""Quota-safe retries, backup-key switching without restart, and the merge-all endpoint."""
import json
import sys
from pathlib import Path

import httpx
import pytest

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
from app import book, chapters, gemini, narrative  # noqa: E402
from tests.test_chapters import RONALD, fake_chapter  # noqa: E402

BODY = {"name": RONALD.name, "dob": "1985-08-30", "tob": "06:55", "city": "Colombo", "country": "Sri Lanka",
        "lat": RONALD.lat, "lon": RONALD.lon, "tz": "Asia/Colombo", "report_date": "2026-12-14", "language": "si"}
PRIMARY, BACKUP = "AIzaPRIMARYkey-0000000001", "AIzaBACKUPkey-00000000002"


@pytest.fixture
def app_env(tmp_path, monkeypatch):
    """The real app with Gemini behind a mock transport that records every HTTP request."""
    from fastapi.testclient import TestClient
    from app import main
    monkeypatch.setattr(narrative, "ENV_FILE", tmp_path / ".env")
    for k in ("GEMINI_API_KEY", "GEMINI_API_KEY_BACKUP", "GEMINI_ACTIVE_KEY", "GEMINI_MODEL"):
        monkeypatch.delenv(k, raising=False)
    monkeypatch.setattr(main, "REPORTS", tmp_path)
    state = {"requests": [], "mode": "ok"}

    def handler(request: httpx.Request):
        state["requests"].append(request)
        if state["mode"] == "429" or (state.get("fail_after") is not None and len(state["requests"]) > state["fail_after"]):
            body = {"error": {"code": 429, "status": "RESOURCE_EXHAUSTED", "message": "You exceeded your current quota.",
                              "details": [{"@type": "type.googleapis.com/google.rpc.QuotaFailure",
                                           "violations": [{"quotaId": "GenerateRequestsPerDayPerProjectPerModel-FreeTier",
                                                           "quotaValue": "20"}]},
                                          {"@type": "type.googleapis.com/google.rpc.RetryInfo", "retryDelay": "41s"}]}}
            return httpx.Response(429, json=body)
        req = json.loads(request.content)
        text = fake_chapter("", [{"content": req["contents"][0]["parts"][0]["text"]}], {})
        return httpx.Response(200, json={"candidates": [{"content": {"parts": [{"text": text}]}, "finishReason": "STOP"}]})

    real_init = gemini.GeminiClient.__init__

    def init(self, *a, **kw):
        kw.setdefault("transport", httpx.MockTransport(handler))
        kw["sleep"] = lambda s: state.setdefault("sleeps", []).append(s)
        real_init(self, *a, **kw)
    monkeypatch.setattr(gemini.GeminiClient, "__init__", init)
    c = TestClient(main.app)
    c.post("/api/ai-settings", json={"api_key": PRIMARY})
    return c, state


def test_429_on_a_chapter_sends_exactly_one_request(app_env):
    c, state = app_env
    state["mode"] = "429"
    r = c.post("/api/sections/ch1/write", json=BODY)
    assert r.status_code == 429
    d = r.json()["detail"]
    assert len(state["requests"]) == 1 and not state.get("sleeps")          # one request, no retry, no waiting
    assert d["kind"] == "rate_limited" and d["retry_after"] == 41.0 and d["quota"] == "daily"
    assert "daily request quota" in d["message_en"] and "41 seconds" in d["message_en"] and "Nothing was retried" in d["message_en"]


def test_backup_key_takes_effect_on_the_next_call_without_restart(app_env):
    c, state = app_env
    c.post("/api/sections/ch1/write", json=BODY)
    assert state["requests"][-1].headers["x-goog-api-key"] == PRIMARY
    r = c.post("/api/ai-settings", json={"backup_key": BACKUP}).json()
    assert r["active_key"] == "backup" and r["backup_hint"] == "…0002" and BACKUP not in json.dumps(r)
    assert PRIMARY not in json.dumps(c.get("/api/ai-settings").json())
    c.post("/api/sections/ch2/write", json=BODY)
    assert state["requests"][-1].headers["x-goog-api-key"] == BACKUP
    c.post("/api/ai-settings", json={"active_key": "primary"})                  # and back again
    c.post("/api/sections/ch3/write", json=BODY)
    assert state["requests"][-1].headers["x-goog-api-key"] == PRIMARY


def test_backup_key_wins_over_a_windows_environment_key(app_env, monkeypatch):
    c, state = app_env
    monkeypatch.setenv("GEMINI_API_KEY", "AIzaFROMWINDOWSENV-000003")
    c.post("/api/ai-settings", json={"backup_key": BACKUP})
    c.post("/api/sections/ch1/write", json=BODY)
    assert state["requests"][-1].headers["x-goog-api-key"] == BACKUP


def test_merge_refused_until_all_five_approved_then_prints_in_order(app_env):
    c, state = app_env
    cid, texts = None, {}
    for ch in chapters.CHAPTER_IDS:
        j = c.post(f"/api/sections/{ch}/write", json=dict(BODY, client_id=cid) if cid else BODY).json()
        cid, texts[ch] = j["client_id"], j["text"]
    body = dict(BODY, client_id=cid)
    for n, ch in enumerate(chapters.CHAPTER_IDS):
        r = c.post("/api/book", json=body)
        assert r.status_code == 409 and r.json()["detail"]["missing"] == chapters.CHAPTER_IDS[n:]
        c.post(f"/api/sections/{ch}/approve", json={"client_id": cid, "language": "si", "text": texts[ch]})
    rep = c.post("/api/book", json=body).json()
    assert rep["ok"], [x for x in rep["preflight"] if not x["ok"]]
    import pymupdf
    from app import main
    doc = pymupdf.open(str(main.REPORTS / rep["filename"]))
    titles = [t["title"] for t in c.post("/api/chapters/titles", json=BODY).json()]
    assert [t[1] for t in doc.get_toc()][3:] == titles                       # chapters 1–5 in order
    starts = book.chapter_pages(doc, after=5)
    assert starts == sorted(starts) and starts[0] == 6                      # after Ronald's 5 data pages


def test_retry_rewrites_only_that_chapter(app_env):
    c, state = app_env
    cid = None
    for ch in chapters.CHAPTER_IDS:
        j = c.post(f"/api/sections/{ch}/write", json=dict(BODY, client_id=cid) if cid else BODY).json()
        cid = j["client_id"]
        c.post(f"/api/sections/{ch}/approve", json={"client_id": cid, "language": "si", "text": j["text"] + f" ({ch})"})
    before = {r["section"]: r for r in c.get(f"/api/sections?client_id={cid}&language=si").json()}
    n = len(state["requests"])
    c.post("/api/sections/ch3/write", json=dict(BODY, client_id=cid))
    after = {r["section"]: r for r in c.get(f"/api/sections?client_id={cid}&language=si").json()}
    assert len(state["requests"]) == n + 1
    for ch in ("ch1", "ch2", "ch4", "ch5"):
        assert after[ch]["text"] == before[ch]["text"] and after[ch]["approved"] == 1
    assert after["ch3"]["approved"] == 0
