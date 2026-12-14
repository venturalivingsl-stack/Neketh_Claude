"""Step-by-step book builder: one step at a time in the background, resumable, quota-safe."""
import json
import sys
import time
from pathlib import Path

import pytest

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
from app import book, chapters  # noqa: E402
from tests.test_quota_keys_merge import BODY, app_env  # noqa: E402,F401


def run(c, body, timeout=120):
    j = c.post("/api/book/build", json=body).json()
    t0 = time.time()
    while True:
        j = c.get(f"/api/book/jobs/{j['id']}").json()
        if j["state"] != "running":
            return j
        assert time.time() - t0 < timeout
        time.sleep(0.2)


@pytest.fixture
def builder(app_env, monkeypatch):
    from app import main
    monkeypatch.setattr(main, "PIPE_PAUSE_S", 0)
    return app_env


def chapter_calls(state):
    return [json.loads(json.loads(r.content)["contents"][0]["parts"][0]["text"])["request"]["chapter"] for r in state["requests"]]


def test_one_click_book_with_auto_approve(builder):
    c, state = builder
    j = run(c, dict(BODY, auto_approve=True))
    assert j["state"] == "done", j
    assert [s["status"] for s in j["steps"]] == ["done"] * 8 and j["progress"] == 8
    assert chapter_calls(state) == chapters.CHAPTER_IDS                       # one call per chapter, in order
    assert all(s["ms"] is not None for s in j["steps"])
    rep = j["report"]
    assert rep["ok"]
    from app import main
    import pymupdf
    doc = pymupdf.open(str(main.REPORTS / rep["filename"]))
    assert [t[1] for t in doc.get_toc()][3:] == [s["title"] for s in j["steps"][1:6]]


def test_stops_for_review_then_resumes_without_new_calls(builder):
    c, state = builder
    j = run(c, BODY)
    assert j["state"] == "needs_review" and j["steps"][6]["status"] == "waiting"
    assert [s["status"] for s in j["steps"][:6]] == ["done"] * 6 and j["steps"][7]["status"] == "pending"
    cid = j["client_id"]
    for r in c.get(f"/api/sections?client_id={cid}&language=si").json():
        c.post(f"/api/sections/{r['section']}/approve", json={"client_id": cid, "language": "si", "text": r["text"]})
    n = len(state["requests"])
    j2 = run(c, dict(BODY, client_id=cid))
    assert j2["state"] == "done" and len(state["requests"]) == n                # nothing rewritten
    assert [s["status"] for s in j2["steps"][1:6]] == ["skipped"] * 5


def test_quota_error_stops_the_job_and_resume_writes_only_what_is_missing(builder):
    c, state = builder
    state["fail_after"] = 2                                                   # the third chapter call gets a 429
    j = run(c, dict(BODY, auto_approve=True))
    assert j["state"] == "failed" and j["error"]["kind"] == "rate_limited"
    failed = [s for s in j["steps"] if s["status"] == "failed"]
    assert len(failed) == 1 and "daily request quota" in failed[0]["message"]
    n_fail = failed[0]["n"]
    assert len(state["requests"]) == n_fail - 1                                # exactly one request for the failed chapter
    assert all(s["status"] == "pending" for s in j["steps"][n_fail:])        # later steps untouched
    state["fail_after"] = None
    j2 = run(c, dict(BODY, client_id=j["client_id"], auto_approve=True))
    assert j2["state"] == "done"
    assert [s["status"] for s in j2["steps"][1:n_fail - 1]] == ["skipped"] * (n_fail - 2)
    assert len(state["requests"]) == (n_fail - 1) + (6 - n_fail + 1)          # only the missing chapters


def test_only_one_build_at_a_time(builder, monkeypatch):
    from app import main
    monkeypatch.setattr(main, "PIPE_PAUSE_S", 2)
    c, state = builder
    j = c.post("/api/book/build", json=dict(BODY, auto_approve=True)).json()
    r = c.post("/api/book/build", json=BODY)
    assert r.status_code == 409 and r.json()["detail"]["job_id"] == j["id"]
    c.post(f"/api/book/jobs/{j['id']}/stop")
    t0 = time.time()
    while c.get(f"/api/book/jobs/{j['id']}").json()["state"] == "running":
        assert time.time() - t0 < 30
        time.sleep(0.2)
    assert c.get(f"/api/book/jobs/{j['id']}").json()["state"] == "stopped"
