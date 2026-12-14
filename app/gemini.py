"""Gemini API client (REST, generativelanguage.googleapis.com) for the narrative step.

Translates the role/content message list used by the rest of the app
    (system: str, messages: [{"role": "user"|"assistant", "content": str}], max_tokens, ...)
into Gemini's generateContent schema
    {systemInstruction, contents[{role: "user"|"model", parts[{text}]}], generationConfig}
and parses candidates[0].content.parts[].text back into a plain string.

Errors are raised as subclasses of GeminiError so callers can tell them apart:
    400 -> GeminiBadRequest             (not retried)
    401/403 -> GeminiAuthError          (not retried)
    429 -> GeminiRateLimited            (NEVER retried: each retry would spend another request of the quota;
                                         carries retry_after and whether the daily or per-minute quota was hit)
    5xx -> GeminiServerError            (not retried by default, max_retries=0; the card's Retry button re-runs)
    timeout -> GeminiTimeout            (not retried by default)
    network -> GeminiNetworkError       (not retried by default)
    blocked / empty / truncated -> GeminiBlocked / GeminiEmptyResponse
Only httpx is used (already a dependency); no SDK is required.
"""
from __future__ import annotations

import json
import logging
import random
import re
import time
from dataclasses import dataclass, field

import httpx

log = logging.getLogger("nekath")

API_BASE = "https://generativelanguage.googleapis.com/v1beta"
MODEL_PATTERN = re.compile(r"^[a-z0-9][a-z0-9.\-]{1,80}$")
BLOCK_FINISH = {"SAFETY", "RECITATION", "LANGUAGE", "BLOCKLIST", "PROHIBITED_CONTENT", "SPII",
                "IMAGE_SAFETY", "IMAGE_PROHIBITED_CONTENT", "ESCALATION", "PUP_LIMITED_DISABLED"}
INCOMPLETE_FINISH = {"MAX_TOKENS", "CONTINUATION", "MALFORMED_RESPONSE", "OTHER",
                     "FINISH_REASON_UNSPECIFIED", "MALFORMED_FUNCTION_CALL",
                     "UNEXPECTED_TOOL_CALL", "TOO_MANY_TOOL_CALLS", "MISSING_THOUGHT_SIGNATURE"}


# ---------------------------------------------------------------- errors
class GeminiError(Exception):
    """Base class. `status` is the HTTP status (or None), `api_status` Gemini's error status string."""

    def __init__(self, message: str, *, status: int | None = None, api_status: str | None = None,
                 model: str | None = None, attempts: int = 1):
        super().__init__(message)
        self.status, self.api_status, self.model, self.attempts = status, api_status, model, attempts


class GeminiConfigError(GeminiError):
    pass


class GeminiBadRequest(GeminiError):
    pass


class GeminiAuthError(GeminiError):
    pass


class GeminiRateLimited(GeminiError):
    """429 RESOURCE_EXHAUSTED. quota: "daily" | "per-minute" | None; retry_after: seconds the API asked us to
    wait, if it said; limit: the quota value, if given (e.g. 20 requests per day on the free tier)."""

    def __init__(self, message: str, *, retry_after: float | None = None, quota: str | None = None,
                 limit: str | None = None, **kw):
        super().__init__(message, **kw)
        self.retry_after, self.quota, self.limit = retry_after, quota, limit


class GeminiServerError(GeminiError):
    pass


class GeminiTimeout(GeminiError):
    pass


class GeminiNetworkError(GeminiError):
    pass


class GeminiBlocked(GeminiError):
    """The prompt or the answer was blocked (promptFeedback.blockReason or a safety finishReason)."""

    def __init__(self, message: str, *, reason: str, **kw):
        super().__init__(message, **kw)
        self.reason = reason


class GeminiEmptyResponse(GeminiError):
    """No usable text: no candidates, no text parts, or generation stopped early (e.g. MAX_TOKENS)."""

    def __init__(self, message: str, *, reason: str, **kw):
        super().__init__(message, **kw)
        self.reason = reason


# ---------------------------------------------------------------- translation
def to_gemini_request(system: str | None, messages: list[dict], *, max_tokens: int,
                      temperature: float | None = None, top_p: float | None = None,
                      top_k: int | None = None, stop_sequences: list[str] | None = None) -> dict:
    """(system, [{role, content}], limits) -> Gemini generateContent body."""
    contents = []
    for m in messages:
        role = {"user": "user", "assistant": "model"}.get(m["role"])
        if role is None:
            raise GeminiBadRequest(f"Unsupported message role: {m['role']!r}")
        content = m["content"]
        if isinstance(content, str):
            parts = [{"text": content}]
        else:  # list of {"type": "text", ...} blocks; only text blocks are used in this app
            parts = [{"text": b["text"]} for b in content if b.get("type") == "text"]
        if contents and contents[-1]["role"] == role:      # Gemini prefers alternating turns
            contents[-1]["parts"].extend(parts)
        else:
            contents.append({"role": role, "parts": parts})
    cfg: dict = {"maxOutputTokens": int(max_tokens), "candidateCount": 1}
    if temperature is not None:
        cfg["temperature"] = temperature      # ignored by Gemini 3.6 Flash and newer
    if top_p is not None:
        cfg["topP"] = top_p
    if top_k is not None:
        cfg["topK"] = top_k
    if stop_sequences:
        if len(stop_sequences) > 5:
            raise GeminiBadRequest("Gemini accepts at most 5 stop sequences")
        cfg["stopSequences"] = list(stop_sequences)
    body = {"contents": contents, "generationConfig": cfg}
    if system:
        body["systemInstruction"] = {"parts": [{"text": system}]}
    return body


@dataclass
class GeminiResult:
    text: str
    finish_reason: str | None
    usage: dict = field(default_factory=dict)      # prompt_tokens, output_tokens, thinking_tokens, total_tokens
    model_version: str | None = None


def parse_response(data: dict, model: str) -> GeminiResult:
    """Gemini response -> text. Raises GeminiBlocked / GeminiEmptyResponse instead of failing on missing fields."""
    um = data.get("usageMetadata") or {}
    usage = {"prompt_tokens": um.get("promptTokenCount", 0),
             "output_tokens": um.get("candidatesTokenCount", 0),
             "thinking_tokens": um.get("thoughtsTokenCount", 0),
             "total_tokens": um.get("totalTokenCount", 0)}
    fb = data.get("promptFeedback") or {}
    if fb.get("blockReason"):
        raise GeminiBlocked(f"The request was blocked by Gemini ({fb['blockReason']}).",
                            reason=fb["blockReason"], model=model)
    cands = data.get("candidates") or []
    if not cands:
        raise GeminiEmptyResponse("Gemini returned no candidates.", reason="NO_CANDIDATES", model=model)
    cand = cands[0]
    reason = cand.get("finishReason")
    parts = ((cand.get("content") or {}).get("parts")) or []
    text = "".join(p.get("text", "") for p in parts if not p.get("thought")).strip()
    if reason in BLOCK_FINISH:
        raise GeminiBlocked(f"Gemini stopped the answer ({reason}).", reason=reason, model=model)
    if reason in INCOMPLETE_FINISH:
        raise GeminiEmptyResponse(f"Gemini did not finish the answer ({reason}).", reason=reason, model=model)
    if not text:
        raise GeminiEmptyResponse(f"Gemini returned no text (finishReason={reason}).",
                                  reason=reason or "EMPTY", model=model)
    return GeminiResult(text=text, finish_reason=reason, usage=usage, model_version=data.get("modelVersion"))


def _quota_info(resp: httpx.Response) -> tuple[str | None, str | None]:
    """("daily" | "per-minute" | None, quota value) from a 429 body's QuotaFailure details."""
    try:
        err = resp.json().get("error", {})
    except (ValueError, json.JSONDecodeError, AttributeError):
        return None, None
    for d in err.get("details") or []:
        if str(d.get("@type", "")).endswith("QuotaFailure"):
            for v in d.get("violations") or []:
                qid = f"{v.get('quotaId', '')} {v.get('quotaMetric', '')}".lower()
                kind = "daily" if "perday" in qid or "per_day" in qid else \
                    "per-minute" if "perminute" in qid or "per_minute" in qid else None
                return kind, (str(v["quotaValue"]) if v.get("quotaValue") is not None else None)
    msg = str(err.get("message", "")).lower()
    if "per day" in msg or "perday" in msg:
        return "daily", None
    if "per minute" in msg or "perminute" in msg:
        return "per-minute", None
    return None, None


def _error_message(resp: httpx.Response) -> tuple[str, str | None, float | None]:
    """(message, api_status, retry_after_seconds) from a Gemini error body."""
    retry_after = None
    ra = resp.headers.get("retry-after")
    if ra:
        try:
            retry_after = float(ra)
        except ValueError:
            pass
    try:
        err = resp.json().get("error", {})
    except (ValueError, json.JSONDecodeError, AttributeError):
        return (resp.text[:500] or f"HTTP {resp.status_code}"), None, retry_after
    for d in err.get("details") or []:
        if str(d.get("@type", "")).endswith("RetryInfo") and d.get("retryDelay"):
            try:
                retry_after = float(str(d["retryDelay"]).rstrip("s"))
            except ValueError:
                pass
    return err.get("message") or f"HTTP {resp.status_code}", err.get("status"), retry_after


# ---------------------------------------------------------------- client
class GeminiClient:
    def __init__(self, api_key: str, model: str, *, timeout: float = 120.0, max_retries: int = 0,
                 backoff_base: float = 1.0, backoff_cap: float = 20.0, transport: httpx.BaseTransport | None = None,
                 sleep=time.sleep):
        if not api_key:
            raise GeminiConfigError("No Gemini API key is configured (GEMINI_API_KEY).")
        if not MODEL_PATTERN.match(model or ""):
            raise GeminiConfigError(f"Invalid Gemini model name: {model!r}")
        self.api_key, self.model = api_key, model
        self.timeout = httpx.Timeout(timeout, connect=15.0)
        self.max_retries, self.backoff_base, self.backoff_cap = max_retries, backoff_base, backoff_cap
        self.transport, self.sleep = transport, sleep

    @property
    def url(self) -> str:
        return f"{API_BASE}/models/{self.model}:generateContent"

    def _delay(self, attempt: int, hint: float | None) -> float:
        if hint is not None:
            return min(max(hint, 0.0), self.backoff_cap)
        return min(self.backoff_cap, self.backoff_base * 2 ** (attempt - 1)) * (0.75 + random.random() * 0.5)

    def generate(self, body: dict) -> GeminiResult:
        headers = {"x-goog-api-key": self.api_key, "Content-Type": "application/json"}
        last: GeminiError | None = None
        with httpx.Client(timeout=self.timeout, transport=self.transport) as http:
            for attempt in range(1, self.max_retries + 2):
                ctx = f"model={self.model} attempt={attempt}"
                try:
                    resp = http.post(self.url, headers=headers, json=body)
                except httpx.ConnectTimeout as e:
                    last = GeminiTimeout(f"Timed out connecting to Gemini ({ctx}).", model=self.model, attempts=attempt)
                    log.warning("gemini connect timeout %s: %r", ctx, e)
                    retry_hint = None
                except httpx.TimeoutException as e:
                    log.error("gemini read timeout %s after %.0fs: %r", ctx, self.timeout.read or 0, e)
                    raise GeminiTimeout(f"Gemini did not answer within {self.timeout.read:.0f}s ({ctx}).",
                                        model=self.model, attempts=attempt) from e
                except httpx.TransportError as e:
                    last = GeminiNetworkError(f"Network error reaching Gemini: {type(e).__name__} ({ctx}).",
                                              model=self.model, attempts=attempt)
                    log.warning("gemini network error %s: %r", ctx, e)
                    retry_hint = None
                else:
                    if resp.status_code == 200:
                        try:
                            data = resp.json()
                        except ValueError as e:
                            raise GeminiServerError("Gemini returned a response that is not JSON.",
                                                    status=200, model=self.model, attempts=attempt) from e
                        result = parse_response(data, self.model)
                        log.info("gemini ok model=%s version=%s finish=%s usage=%s", self.model,
                                 result.model_version, result.finish_reason, result.usage)
                        return result
                    msg, api_status, retry_hint = _error_message(resp)
                    code = resp.status_code
                    log.error("gemini HTTP %s %s %s: %s", code, api_status or "", ctx, msg)
                    kw = dict(status=code, api_status=api_status, model=self.model, attempts=attempt)
                    if code == 400:
                        raise GeminiBadRequest(f"Gemini rejected the request as malformed: {msg}", **kw)
                    if code in (401, 403):
                        raise GeminiAuthError(f"Gemini authentication or permission failure: {msg}", **kw)
                    if code == 429:          # stop at once: a retry would spend more of the quota
                        quota, limit = _quota_info(resp)
                        raise GeminiRateLimited(f"Gemini rate limit or quota reached: {msg}", retry_after=retry_hint,
                                                quota=quota, limit=limit, **kw)
                    elif 500 <= code < 600:
                        last = GeminiServerError(f"Gemini server error {code}: {msg}", **kw)
                    else:
                        raise GeminiError(f"Unexpected Gemini response {code}: {msg}", **kw)
                if attempt > self.max_retries:
                    break
                wait = self._delay(attempt, retry_hint)
                log.info("gemini retry in %.1fs (%s)", wait, type(last).__name__)
                self.sleep(wait)
        assert last is not None
        last.attempts = self.max_retries + 1
        raise last


def generate_text(system: str | None, messages: list[dict], *, api_key: str, model: str,
                  max_tokens: int = 8192, client: GeminiClient | None = None, timeout: float = 120.0,
                  **sampling) -> GeminiResult:
    client = client or GeminiClient(api_key, model, timeout=timeout)
    return client.generate(to_gemini_request(system, messages, max_tokens=max_tokens, **sampling))
