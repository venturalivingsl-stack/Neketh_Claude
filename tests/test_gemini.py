"""Gemini integration layer: request translation, response parsing, every error path,
configuration, and white-labeling of the finished PDF. No network: httpx.MockTransport."""
import json
import logging
import sys
from pathlib import Path

import httpx
import pytest

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
from app import gemini, narrative, pdf  # noqa: E402
from tests.test_narrative import CLIENT, F, GOOD, approved  # noqa: E402,F401

KEY = "test-key-1234567890"


def ok_body(text="Hello", finish="STOP", **extra):
    return {"candidates": [{"content": {"role": "model", "parts": [{"text": text}]}, "finishReason": finish}],
            "usageMetadata": {"promptTokenCount": 11, "candidatesTokenCount": 7, "thoughtsTokenCount": 30,
                              "totalTokenCount": 48},
            "modelVersion": "gemini-3.8-flash-001", **extra}


def err_body(code, status, message):
    return {"error": {"code": code, "status": status, "message": message}}


class Script:
    """Returns queued responses (or raises queued exceptions) and records requests and sleeps."""

    def __init__(self, *items):
        self.items, self.requests, self.sleeps = list(items), [], []

    def handler(self, request):
        self.requests.append(request)
        item = self.items.pop(0)
        if isinstance(item, Exception):
            raise item
        status, body, headers = item if len(item) == 3 else (*item, {})
        if isinstance(body, (dict, list)):
            return httpx.Response(status, json=body, headers=headers)
        return httpx.Response(status, text=body, headers=headers)

    def client(self, max_retries=3, model="gemini-3.8-flash"):
        return gemini.GeminiClient(KEY, model, max_retries=max_retries,
                                   transport=httpx.MockTransport(self.handler), sleep=self.sleeps.append)


def run(script, **kw):
    return gemini.generate_text("SYS", [{"role": "user", "content": "hi"}], api_key=KEY, model="gemini-3.8-flash",
                                client=script.client(**kw))


# ---------------------------------------------------------------- request translation
def test_request_translation_roles_system_and_limits():
    msgs = [{"role": "user", "content": "facts"},
            {"role": "assistant", "content": "draft"},
            {"role": "user", "content": "fix these"}]
    body = gemini.to_gemini_request("SYSTEM TEXT", msgs, max_tokens=2000)
    assert body["systemInstruction"] == {"parts": [{"text": "SYSTEM TEXT"}]}
    assert [c["role"] for c in body["contents"]] == ["user", "model", "user"]
    assert body["contents"][1]["parts"] == [{"text": "draft"}]
    assert body["generationConfig"] == {"maxOutputTokens": 2000, "candidateCount": 1}
    assert "system" not in body and "messages" not in body


def test_request_translation_sampling_and_stops():
    body = gemini.to_gemini_request(None, [{"role": "user", "content": [{"type": "text", "text": "a"},
                                                                        {"type": "text", "text": "b"}]}],
                                    max_tokens=10, temperature=0.3, top_p=0.9, top_k=20, stop_sequences=["END"])
    assert "systemInstruction" not in body
    assert body["contents"] == [{"role": "user", "parts": [{"text": "a"}, {"text": "b"}]}]
    cfg = body["generationConfig"]
    assert cfg["temperature"] == 0.3 and cfg["topP"] == 0.9 and cfg["topK"] == 20 and cfg["stopSequences"] == ["END"]


def test_consecutive_same_role_messages_are_merged():
    body = gemini.to_gemini_request(None, [{"role": "user", "content": "a"}, {"role": "user", "content": "b"}],
                                    max_tokens=5)
    assert body["contents"] == [{"role": "user", "parts": [{"text": "a"}, {"text": "b"}]}]


@pytest.mark.parametrize("kw", [{"stop_sequences": list("abcdef")}])
def test_too_many_stop_sequences(kw):
    with pytest.raises(gemini.GeminiBadRequest):
        gemini.to_gemini_request(None, [{"role": "user", "content": "a"}], max_tokens=5, **kw)


def test_unknown_role_rejected():
    with pytest.raises(gemini.GeminiBadRequest):
        gemini.to_gemini_request(None, [{"role": "system", "content": "a"}], max_tokens=5)


def test_http_call_uses_header_key_and_endpoint():
    s = Script((200, ok_body()))
    run(s)
    req = s.requests[0]
    assert str(req.url) == "https://generativelanguage.googleapis.com/v1beta/models/gemini-3.8-flash:generateContent"
    assert req.headers["x-goog-api-key"] == KEY and KEY not in str(req.url)
    sent = json.loads(req.content)
    assert sent["systemInstruction"]["parts"][0]["text"] == "SYS"
    assert sent["contents"] == [{"role": "user", "parts": [{"text": "hi"}]}]


# ---------------------------------------------------------------- response parsing
def test_parse_text_usage_and_model_version():
    r = gemini.parse_response(ok_body(" Hello world "), "m")
    assert r.text == "Hello world" and r.finish_reason == "STOP" and r.model_version == "gemini-3.8-flash-001"
    assert r.usage == {"prompt_tokens": 11, "output_tokens": 7, "thinking_tokens": 30, "total_tokens": 48}


def test_parse_joins_parts_and_skips_thoughts():
    data = {"candidates": [{"finishReason": "STOP", "content": {"parts": [
        {"text": "thinking...", "thought": True}, {"text": "Part one. "}, {"text": "Part two."}]}}]}
    r = gemini.parse_response(data, "m")
    assert r.text == "Part one. Part two." and r.usage["total_tokens"] == 0


def test_prompt_blocked():
    with pytest.raises(gemini.GeminiBlocked) as e:
        gemini.parse_response({"promptFeedback": {"blockReason": "PROHIBITED_CONTENT"}}, "m")
    assert e.value.reason == "PROHIBITED_CONTENT"


@pytest.mark.parametrize("reason", ["SAFETY", "RECITATION", "BLOCKLIST", "SPII", "PROHIBITED_CONTENT"])
def test_safety_finish_without_text_is_blocked(reason):
    with pytest.raises(gemini.GeminiBlocked) as e:
        gemini.parse_response({"candidates": [{"finishReason": reason, "safetyRatings": []}]}, "m")
    assert e.value.reason == reason


def test_safety_finish_with_partial_text_is_still_blocked():
    with pytest.raises(gemini.GeminiBlocked):
        gemini.parse_response(ok_body("half a sentence", finish="SAFETY"), "m")


@pytest.mark.parametrize("data,reason", [
    ({}, "NO_CANDIDATES"),
    ({"candidates": []}, "NO_CANDIDATES"),
    ({"candidates": [{"finishReason": "STOP"}]}, "STOP"),
    ({"candidates": [{"finishReason": "STOP", "content": {"parts": [{"text": "  "}]}}]}, "STOP"),
    ({"candidates": [{"finishReason": "MAX_TOKENS", "content": {}}]}, "MAX_TOKENS"),
    ({"candidates": [{"finishReason": "OTHER", "content": {"parts": [{"text": "x"}]}}]}, "OTHER"),
    ({"candidates": [{"content": {"parts": [{"functionCall": {"name": "f"}}]}}]}, "EMPTY"),
])
def test_empty_or_incomplete_responses(data, reason):
    with pytest.raises(gemini.GeminiEmptyResponse) as e:
        gemini.parse_response(data, "m")
    assert e.value.reason == reason


# ---------------------------------------------------------------- HTTP errors
def test_400_is_bad_request_and_not_retried(caplog):
    s = Script((400, err_body(400, "INVALID_ARGUMENT", "Invalid JSON payload received.")))
    with caplog.at_level(logging.ERROR, "nekath"), pytest.raises(gemini.GeminiBadRequest) as e:
        run(s)
    assert len(s.requests) == 1 and e.value.status == 400 and e.value.api_status == "INVALID_ARGUMENT"
    assert "Invalid JSON payload received." in str(e.value)
    assert "Invalid JSON payload received." in caplog.text and KEY not in caplog.text


@pytest.mark.parametrize("code,status", [(401, "UNAUTHENTICATED"), (403, "PERMISSION_DENIED")])
def test_auth_errors_not_retried(code, status, caplog):
    s = Script((code, err_body(code, status, "API key not valid. Please pass a valid API key.")))
    with caplog.at_level(logging.ERROR, "nekath"), pytest.raises(gemini.GeminiAuthError) as e:
        run(s)
    assert len(s.requests) == 1 and e.value.status == code
    assert "API key not valid" in caplog.text


def _quota_body(quota_id, value, delay=None):
    body = err_body(429, "RESOURCE_EXHAUSTED", "You exceeded your current quota, please check your plan and billing details.")
    body["error"]["details"] = [{"@type": "type.googleapis.com/google.rpc.QuotaFailure",
                                 "violations": [{"quotaMetric": "generativelanguage.googleapis.com/generate_content_free_tier_requests",
                                                 "quotaId": quota_id, "quotaValue": value}]}]
    if delay:
        body["error"]["details"].append({"@type": "type.googleapis.com/google.rpc.RetryInfo", "retryDelay": delay})
    return body


def test_429_daily_quota_stops_after_exactly_one_request():
    s = Script((429, _quota_body("GenerateRequestsPerDayPerProjectPerModel-FreeTier", "20", "37s")),
               (200, ok_body("never reached")))
    with pytest.raises(gemini.GeminiRateLimited) as e:
        run(s)
    assert len(s.requests) == 1 and s.sleeps == []          # one request, no retry, no waiting
    assert e.value.quota == "daily" and e.value.limit == "20" and e.value.retry_after == 37.0


def test_429_per_minute_quota_and_retry_after_header():
    s = Script((429, _quota_body("GenerateRequestsPerMinutePerProjectPerModel-FreeTier", "5"), {"Retry-After": "12"}))
    with pytest.raises(gemini.GeminiRateLimited) as e:
        run(s)
    assert len(s.requests) == 1 and e.value.quota == "per-minute" and e.value.retry_after == 12.0


def test_429_is_never_retried_even_when_retries_are_enabled():
    s = Script(*[(429, err_body(429, "RESOURCE_EXHAUSTED", "Quota exceeded"))] * 4)
    with pytest.raises(gemini.GeminiRateLimited):
        run(s, max_retries=3)
    assert len(s.requests) == 1 and s.sleeps == []


def test_default_client_does_not_retry_anything():
    s = Script((503, err_body(503, "UNAVAILABLE", "overloaded")), (200, ok_body()))
    with pytest.raises(gemini.GeminiServerError):
        gemini.generate_text("S", [{"role": "user", "content": "x"}], api_key=KEY, model="gemini-3.8-flash",
                             client=gemini.GeminiClient(KEY, "gemini-3.8-flash", transport=httpx.MockTransport(s.handler),
                                                        sleep=s.sleeps.append))
    assert len(s.requests) == 1


def test_quota_message_is_plain_and_says_when():
    e = gemini.GeminiRateLimited("x", retry_after=37.0, quota="daily", limit="20")
    m = narrative.quota_message(e)
    assert "daily request quota" in m and "20 requests" in m and "37 seconds" in m and "Nothing was retried" in m
    m2 = narrative.quota_message(gemini.GeminiRateLimited("x", quota="per-minute"))
    assert "per-minute" in m2 and "midnight Pacific" in m2


@pytest.mark.parametrize("code", [500, 502, 503, 504])
def test_5xx_retried_then_succeeds(code):
    s = Script((code, err_body(code, "UNAVAILABLE", "The model is overloaded.")), (200, ok_body("ok")))
    assert run(s).text == "ok" and len(s.requests) == 2


def test_5xx_gives_up_with_message(caplog):
    s = Script(*[(503, err_body(503, "UNAVAILABLE", "The model is overloaded."))] * 3)
    with caplog.at_level(logging.ERROR, "nekath"), pytest.raises(gemini.GeminiServerError) as e:
        run(s, max_retries=2)
    assert len(s.requests) == 3 and "overloaded" in str(e.value) and "overloaded" in caplog.text


def test_non_json_error_body_is_surfaced():
    s = Script((502, "<html>Bad Gateway</html>"), (502, "<html>Bad Gateway</html>"))
    with pytest.raises(gemini.GeminiServerError) as e:
        run(s, max_retries=1)
    assert "Bad Gateway" in str(e.value)


def test_unexpected_status_not_retried():
    s = Script((404, err_body(404, "NOT_FOUND", "models/gemini-x is not found")))
    with pytest.raises(gemini.GeminiError) as e:
        run(s)
    assert len(s.requests) == 1 and "not found" in str(e.value)


def test_200_with_non_json_body():
    s = Script((200, "not json"))
    with pytest.raises(gemini.GeminiServerError):
        run(s)


def test_blocked_200_response_does_not_retry():
    s = Script((200, {"promptFeedback": {"blockReason": "SAFETY"}}))
    with pytest.raises(gemini.GeminiBlocked):
        run(s)
    assert len(s.requests) == 1


# ---------------------------------------------------------------- timeouts and network
def test_read_timeout_not_retried_and_reported(caplog):
    s = Script(httpx.ReadTimeout("timed out"))
    with caplog.at_level(logging.ERROR, "nekath"), pytest.raises(gemini.GeminiTimeout) as e:
        run(s)
    assert len(s.requests) == 1 and "gemini-3.8-flash" in str(e.value) and "attempt=1" in str(e.value)
    assert "read timeout" in caplog.text


def test_connect_timeout_retried():
    s = Script(httpx.ConnectTimeout("connect"), (200, ok_body("ok")))
    assert run(s).text == "ok"


def test_network_error_retried_then_reported():
    s = Script(*[httpx.ConnectError("Name or service not known")] * 3)
    with pytest.raises(gemini.GeminiNetworkError) as e:
        run(s, max_retries=2)
    assert len(s.requests) == 3 and "ConnectError" in str(e.value)


def test_missing_key_and_bad_model():
    with pytest.raises(gemini.GeminiConfigError):
        gemini.GeminiClient("", "gemini-3.8-flash")
    with pytest.raises(gemini.GeminiConfigError):
        gemini.GeminiClient(KEY, "../../evil")


# ---------------------------------------------------------------- narrative integration
def _raise(exc):
    def f(*a, **k):
        raise exc
    return f


@pytest.mark.parametrize("exc,kind", [
    (gemini.GeminiConfigError("no key"), "config"),
    (gemini.GeminiAuthError("bad key", status=401), "auth"),
    (gemini.GeminiBadRequest("bad", status=400), "bad_request"),
    (gemini.GeminiRateLimited("quota", status=429, attempts=5), "rate_limited"),
    (gemini.GeminiServerError("down", status=503, attempts=5), "server"),
    (gemini.GeminiTimeout("slow"), "timeout"),
    (gemini.GeminiNetworkError("offline"), "network"),
])
def test_call_maps_errors_to_service_error(monkeypatch, exc, kind):
    monkeypatch.setattr(gemini, "generate_text", _raise(exc))
    with pytest.raises(narrative.ServiceError) as e:
        narrative._call_gemini("s", [{"role": "user", "content": "x"}], {"api_key": KEY, "model": "gemini-3.8-flash"})
    assert e.value.kind == kind and isinstance(e.value, narrative.NarrativeError)


def test_call_returns_plain_text(monkeypatch):
    seen = {}

    def fake(system, messages, **kw):
        seen.update(kw)
        return gemini.GeminiResult(text="TEXT", finish_reason="STOP")
    monkeypatch.setattr(gemini, "generate_text", fake)
    assert narrative._call_gemini("s", [], {"api_key": KEY, "model": "gemini-2.5-pro", "max_tokens": 4000}) == "TEXT"
    assert seen == {"api_key": KEY, "model": "gemini-2.5-pro", "max_tokens": 4000}


def test_safety_block_returns_needs_manual(approved):
    calls = []

    def call(*a):
        calls.append(1)
        raise narrative.Blocked("blocked", "SAFETY", retryable=False)
    r = narrative.write_section("lagna", F, CLIENT, "si", call=call)
    assert r["status"] == "needs_manual" and len(calls) == 1 and "SAFETY" in r["problems"][0] and r["text"] == ""


def test_empty_response_is_not_retried(approved):
    calls = []

    def call(*a):
        calls.append(1)
        raise narrative.Blocked("empty", "MAX_TOKENS", retryable=True)
    r = narrative.write_section("lagna", F, CLIENT, "si", call=call)
    assert r["status"] == "needs_manual" and len(calls) == 1


def test_fact_check_failures_are_retried_at_most_twice(approved):
    calls = []

    def call(*a):
        calls.append(1)
        return "ඔබේ ලග්නය {s:Kany} වේ."            # a reply that always fails the fact check
    r = narrative.write_section("lagna", F, CLIENT, "si", call=call)
    assert r["status"] == "needs_manual" and len(calls) == 3      # first try + 2 retries


def test_quota_error_during_a_fact_check_retry_stops_and_keeps_the_draft(approved):
    seq = ["ඔබේ ලග්නය {s:Kany} වේ."]

    def call(*a):
        if seq:
            return seq.pop()
        raise narrative.ServiceError("Gemini quota reached", "rate_limited", 429)
    r = narrative.write_section("lagna", F, CLIENT, "si", call=call)
    assert r["status"] == "needs_manual" and r["service_error"]["kind"] == "rate_limited" and r["raw"]


def test_write_section_end_to_end_through_http(approved, monkeypatch):
    """Full path: write_section -> _call_gemini -> GeminiClient over a mock transport."""
    s = Script((503, err_body(503, "UNAVAILABLE", "busy")), (200, ok_body(GOOD)))
    real = gemini.generate_text
    monkeypatch.setattr(gemini, "generate_text",
                        lambda system, messages, **kw: real(system, messages, client=s.client(), **kw))
    monkeypatch.setenv("GEMINI_API_KEY", KEY)
    r = narrative.write_section("lagna", F, CLIENT, "si")
    assert r["status"] == "ok"
    sent = json.loads(s.requests[-1].content)
    text = json.dumps(sent, ensure_ascii=False)
    for personal in ("Kavinda", "Galle", "1981", "11:34"):
        assert personal not in text
    assert sent["generationConfig"]["maxOutputTokens"] == narrative.MAX_OUTPUT_TOKENS


# ---------------------------------------------------------------- configuration
def test_settings_from_env_file_and_environment(approved, monkeypatch):
    env = approved / ".env"
    assert narrative.load_ai_settings()["model"] == narrative.DEFAULT_MODEL
    env.write_text('# comment\nOTHER=1\nGEMINI_API_KEY="file-key-123456"\nGEMINI_MODEL=gemini-2.5-pro\n')
    s = narrative.load_ai_settings()
    assert s["api_key"] == "file-key-123456" and s["model"] == "gemini-2.5-pro" and s["key_source"] == ".env"
    monkeypatch.setenv("GEMINI_API_KEY", "env-key-abcdefgh")
    monkeypatch.setenv("GEMINI_MODEL", "gemini-3.6-flash")
    s = narrative.load_ai_settings()
    assert s["api_key"] == "env-key-abcdefgh" and s["model"] == "gemini-3.6-flash" and s["key_source"] == "environment"


def test_save_settings_writes_env_and_never_exposes_key(approved):
    env = approved / ".env"
    env.write_text("OTHER=keep\nGEMINI_MODEL=old\n")
    narrative.save_ai_settings("new-key-0987654321", "gemini-3.8-flash")
    text = env.read_text()
    assert "OTHER=keep" in text and "GEMINI_API_KEY=new-key-0987654321" in text
    assert "GEMINI_MODEL=gemini-3.8-flash" in text and "old" not in text
    pub = narrative.public_ai_settings()
    assert pub["key_set"] and pub["key_hint"] == "…4321" and "new-key-0987654321" not in json.dumps(pub)
    narrative.save_ai_settings(None, None)
    assert env.read_text() == text
    with pytest.raises(ValueError):
        narrative.save_ai_settings("bad key with spaces", None)
    with pytest.raises(ValueError):
        narrative.save_ai_settings(None, "models/../x")


def test_no_key_raises_service_error(approved):
    with pytest.raises(narrative.ServiceError) as e:
        narrative.write_section("lagna", F, CLIENT, "si")
    assert e.value.kind == "config"


# ---------------------------------------------------------------- white-labeling
@pytest.mark.parametrize("word", ["Gemini", "Google", "Claude", "AI", "ai", "OpenAI", "language model"])
def test_validator_rejects_provider_words(approved, word):
    payload, _ = narrative.build_request("lagna", F, "si")
    problems = narrative.validate(GOOD + f" {word} ලියූ කොටසකි.", payload, narrative.lang("si"))
    assert any("provider or AI" in p for p in problems)


def test_validator_does_not_flag_words_containing_ai(approved):
    payload, _ = narrative.build_request("lagna", F, "en")
    assert narrative.provider_words("Maintain a fair, detailed plan.") == []


def _chromium_like_pdf(path, body="Chart sheet"):
    import pymupdf
    doc = pymupdf.open()
    doc.new_page().insert_text((72, 72), body)
    doc.set_metadata({"title": "Client – ජන්ම පත්‍රය", "creator": "Mozilla/5.0 HeadlessChrome/158.0.0.0",
                      "producer": "Skia/PDF m158"})
    doc.save(str(path))
    doc.close()


def test_white_label_rewrites_metadata(tmp_path):
    import pymupdf
    p = tmp_path / "r.pdf"
    _chromium_like_pdf(p)
    pdf.white_label(p, title="Client – ජන්ම පත්‍රය", author="L. Abeykoon")
    doc = pymupdf.open(str(p))
    m = doc.metadata
    assert m["creator"] == "L. Abeykoon" and m["producer"] == "L. Abeykoon" and m["title"] == "Client – ජන්ම පත්‍රය"
    assert not doc.get_xml_metadata()
    doc.close()
    raw = p.read_bytes()
    assert b"HeadlessChrome" not in raw and b"Skia" not in raw
    checks = {c["check"]: c for c in pdf.preflight(p, [], 1)}
    assert checks["No provider names in PDF metadata"]["ok"] and checks["No provider names in text"]["ok"]


def test_preflight_catches_provider_names(tmp_path):
    p = tmp_path / "r.pdf"
    _chromium_like_pdf(p, body="Written by Gemini")
    checks = {c["check"]: c for c in pdf.preflight(p, [], 1)}
    assert not checks["No provider names in text"]["ok"] and "Gemini" in checks["No provider names in text"]["detail"]
    assert not checks["No provider names in PDF metadata"]["ok"]
    assert "Skia" in checks["No provider names in PDF metadata"]["detail"]


# ---------------------------------------------------------------- API endpoint mapping
@pytest.mark.parametrize("kind,status,code", [
    ("config", 503, "ai_not_configured"), ("auth", 502, "ai_auth"), ("bad_request", 502, "ai_bad_request"),
    ("rate_limited", 429, "ai_rate_limited"), ("server", 503, "ai_unavailable"),
    ("timeout", 504, "ai_timeout"), ("network", 503, "ai_network"),
])
def test_endpoint_maps_service_errors(monkeypatch, kind, status, code):
    from fastapi.testclient import TestClient
    from app import main
    monkeypatch.setattr(main.narrative, "write_section", _raise(narrative.ServiceError("boom: detail", kind)))
    body = {"name": "Test Client", "dob": "1981-11-05", "tob": "11:34", "city": "Galle", "country": "LK",
            "lat": 6.0329, "lon": 80.2168, "tz": "Asia/Colombo", "report_date": "2020-02-05", "language": "si"}
    r = TestClient(main.app).post("/api/sections/lagna/write", json=body)
    assert r.status_code == status
    d = r.json()["detail"]
    assert d["code"] == code and d["kind"] == kind and "boom: detail" in d["message_en"]
    for w in ("Claude", "Gemini", "AI"):
        assert w not in d["message_si"]
