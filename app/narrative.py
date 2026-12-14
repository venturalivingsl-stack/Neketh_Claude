"""Narrative step (writing service: Gemini API, see gemini.py): the engine's facts in, validated prose out.

Guarantees enforced in code (not just in the prompt):
  * Only approved rule meanings and the section's fact list are sent; never the
    client's name, birth date, birth time, birth place or coordinates
    (privacy_guard raises before any network call).
  * The AI must write every planet, sign, nakshatra, house number and date as a tag,
    e.g. {p:Sa} {s:Maka} {n:Suvana} {h:9} {d:2027-03-21}. Our code renders tags into the
    report language, so spelling and terms are always ours.
  * validate() rejects any tag that is not in the fact list, any untagged digit, any
    untagged planet/sign/nakshatra name, certainty wording, and missing required facts.
"""
from __future__ import annotations

import datetime as dt
import hashlib
import json
import logging
import os
import re
from pathlib import Path

log = logging.getLogger("nekath")

APP = Path(__file__).resolve().parent
LANG = APP / "lang"
RULES = APP / "rules" / "meanings.json"
DATA = APP / "data"
APPROVALS = DATA / "approvals.json"
ENV_FILE = APP.parent / ".env"          # optional; real environment variables take precedence

DEFAULT_MODEL = "gemini-3.8-flash"
MODELS = ["gemini-3.8-flash", "gemini-3.6-flash", "gemini-3.5-flash-lite", "gemini-2.5-flash", "gemini-2.5-pro"]
MAX_OUTPUT_TOKENS = 8192                # room for thinking tokens plus a Sinhala section
TAG = re.compile(r"\{([psnhdy]):([^{}]+)\}")
# White-labeling: none of these may appear in client-facing text (draft prose, PDF text or metadata).
PROVIDER_WORDS = re.compile(r"\b(AI|A\.I\.|Gemini|Google|Claude|Anthropic|OpenAI|ChatGPT|GPT|LLM|"
                            r"language model|artificial intelligence)\b|කෘත්‍රිම\s*බුද්ධි", re.IGNORECASE)


def provider_words(text: str) -> list[str]:
    """Provider / AI wording found in text (case-insensitive; 'AI' only as a whole word)."""
    return sorted({m.group(0) for m in PROVIDER_WORDS.finditer(text or "")})


class PrivacyError(Exception):
    pass


class NarrativeError(Exception):
    pass


class ServiceError(NarrativeError):
    """The writing service failed. kind: config | auth | bad_request | rate_limited | server | timeout | network."""

    def __init__(self, message: str, kind: str, status: int | None = None):
        super().__init__(message)
        self.kind, self.status = kind, status


# ---------------------------------------------------------------- settings (environment / .env)
def _read_env_file() -> dict:
    out = {}
    if ENV_FILE.exists():
        for line in ENV_FILE.read_text(encoding="utf-8-sig").splitlines():
            line = line.strip()
            if not line or line.startswith("#") or "=" not in line:
                continue
            k, v = line.split("=", 1)
            k, v = k.strip().removeprefix("export ").strip(), v.strip()
            if len(v) >= 2 and v[0] == v[-1] and v[0] in "\"'":
                v = v[1:-1]
            out[k] = v
    return out


def _env(name: str, file_vals: dict) -> tuple[str, str]:
    """(value, source) with source 'environment' | '.env' | ''."""
    if os.environ.get(name):
        return os.environ[name].strip(), "environment"
    if file_vals.get(name):
        return file_vals[name].strip(), ".env"
    return "", ""


def _hint(key: str) -> str:
    return ("…" + key[-4:]) if len(key) > 8 else ""


def load_ai_settings() -> dict:
    """Read fresh on every call, so a key saved in Settings is used by the very next request."""
    f = _read_env_file()
    primary, key_src = _env("GEMINI_API_KEY", f)
    backup, backup_src = _env("GEMINI_API_KEY_BACKUP", f)
    # the active-key choice is a dashboard setting: the .env value wins over the environment
    active = (f.get("GEMINI_ACTIVE_KEY") or os.environ.get("GEMINI_ACTIVE_KEY") or "primary").strip().lower()
    if active != "backup" or not backup:
        active = "primary"
    key, src = (backup, backup_src) if active == "backup" else (primary, key_src)
    model, _ = _env("GEMINI_MODEL", f)
    try:
        max_tokens = int(_env("GEMINI_MAX_OUTPUT_TOKENS", f)[0] or MAX_OUTPUT_TOKENS)
    except ValueError:
        max_tokens = MAX_OUTPUT_TOKENS
    return {"api_key": key, "model": model or DEFAULT_MODEL, "key_source": src, "max_tokens": max_tokens,
            "active_key": active, "primary_hint": _hint(primary), "backup_hint": _hint(backup),
            "primary_set": bool(primary), "backup_set": bool(backup)}


def _write_env_values(values: dict) -> None:
    lines = ENV_FILE.read_text(encoding="utf-8-sig").splitlines() if ENV_FILE.exists() else []
    done = set()
    for i, line in enumerate(lines):
        k = line.split("=", 1)[0].strip().removeprefix("export ").strip() if "=" in line and not line.lstrip().startswith("#") else None
        if k in values:
            lines[i] = f"{k}={values[k]}"
            done.add(k)
    lines += [f"{k}={v}" for k, v in values.items() if k not in done]
    ENV_FILE.write_text("\n".join(lines) + "\n", encoding="utf-8")
    try:
        os.chmod(ENV_FILE, 0o600)          # readable by this user only (no effect on Windows)
    except OSError:
        pass


def _clean_key(key: str) -> str:
    key = key.strip()
    if any(c in key for c in "\r\n=\"' ") or len(key) < 10:
        raise ValueError("bad key")
    return key


def save_ai_settings(api_key: str | None, model: str | None, backup_key: str | None = None,
                     active: str | None = None) -> None:
    """Saves to the local .env file. Takes effect on the next request; no restart needed.
    Saving a backup key makes it the active key unless `active` says otherwise."""
    from .gemini import MODEL_PATTERN
    values = {}
    if api_key:
        values["GEMINI_API_KEY"] = _clean_key(api_key)
    if backup_key:
        values["GEMINI_API_KEY_BACKUP"] = _clean_key(backup_key)
        if active is None:
            active = "backup"
    if active is not None:
        if active not in ("primary", "backup"):
            raise ValueError("bad active key")
        values["GEMINI_ACTIVE_KEY"] = active
    if model:
        if not MODEL_PATTERN.match(model.strip()):
            raise ValueError("unknown model")
        values["GEMINI_MODEL"] = model.strip()
    if values:
        _write_env_values(values)
    log.info("writing-service settings saved: %s", ", ".join(sorted(k for k in values if "KEY" not in k or k == "GEMINI_ACTIVE_KEY")))


def public_ai_settings() -> dict:
    """What the dashboard may see: never a full key, only the last four characters."""
    s = load_ai_settings()
    return {"model": s.get("model", DEFAULT_MODEL), "models": MODELS,
            "key_set": bool(s["api_key"]), "key_hint": _hint(s["api_key"]), "key_source": s.get("key_source", ""),
            "active_key": s["active_key"], "primary_set": s["primary_set"], "primary_hint": s["primary_hint"],
            "backup_set": s["backup_set"], "backup_hint": s["backup_hint"]}


# ---------------------------------------------------------------- language and rules
def lang(code: str) -> dict:
    p = LANG / f"{code}.json"
    if not p.exists():
        raise NarrativeError(f"No language pack for '{code}'")
    return json.loads(p.read_text(encoding="utf-8"))


def _hash(text: str) -> str:
    return hashlib.sha256(text.encode("utf-8")).hexdigest()[:16]


def load_rules() -> dict:
    data = json.loads(RULES.read_text(encoding="utf-8"))
    approvals = json.loads(APPROVALS.read_text(encoding="utf-8")) if APPROVALS.exists() else {}
    out = {}
    for r in data["rules"]:
        a = approvals.get(r["id"])
        r = dict(r)
        # an approval only counts for the exact wording that was approved
        r["approved"] = bool(a and a.get("hash") == _hash(r["meaning"]))
        r["approved_on"] = a.get("on") if r["approved"] else None
        out[r["id"]] = r
    return out


def set_approval(rule_id: str, approved: bool) -> None:
    rules = load_rules()
    if rule_id not in rules:
        raise KeyError(rule_id)
    approvals = json.loads(APPROVALS.read_text(encoding="utf-8")) if APPROVALS.exists() else {}
    if approved:
        approvals[rule_id] = {"hash": _hash(rules[rule_id]["meaning"]), "on": dt.date.today().isoformat()}
    else:
        approvals.pop(rule_id, None)
    APPROVALS.write_text(json.dumps(approvals, indent=1), encoding="utf-8")


# ---------------------------------------------------------------- section fact lists
def lagna_section(facts: dict) -> dict:
    """Fact list for the Lagna section, plus the tags that are allowed and required."""
    lg = facts["lagna"]
    lord = next(p for p in facts["planets"] if p["planet"] == lg["lord"])
    items = [
        {"fact": "lagna_sign", "tag": f"{{s:{lg['sign']}}}", "rule": f"lagna.sign.{lg['sign']}"},
        {"fact": "lagna_lord", "tag": f"{{p:{lg['lord']}}}"},
        {"fact": "lagna_lord_house", "tag": f"{{h:{lord['house']}}}", "rule": f"lagna.lord_in_house.{lord['house']}"},
        {"fact": "lagna_lord_sign", "tag": f"{{s:{lord['sign']}}}"},
        {"fact": "lagna_lord_dignity", "value": lord["dignity"], "rule": f"dignity.{lord['dignity']}"},
    ]
    return {"section": "lagna", "age_band": facts["age_band"], "items": items,
            "required_tags": [i["tag"] for i in items if "tag" in i]}


SECTIONS = {"lagna": lagna_section}


def _chapter_section(ch):
    def build(bf: dict) -> dict:
        from . import chapters
        return {"book": True, "payload": chapters.chapter_request(ch, bf, bf.get("_language", "si"))}
    return build


for _ch in ("ch1", "ch2", "ch3", "ch4", "ch5"):
    SECTIONS[_ch] = _chapter_section(_ch)


def build_request(section_id: str, facts: dict, language: str) -> tuple[dict, list[str]]:
    """Returns (payload for the AI, list of unapproved rule ids). Unapproved -> nothing is sent."""
    if section_id.startswith("ch"):                    # book chapters: facts come straight from the engine
        facts = dict(facts, _language=language)
        return SECTIONS[section_id](facts)["payload"], []
    sec = SECTIONS[section_id](facts)
    rules = load_rules()
    missing = []
    for it in sec["items"]:
        rid = it.get("rule")
        if rid:
            r = rules.get(rid)
            if not r or not r["approved"]:
                missing.append(rid)
            else:
                it["meaning"] = r["meaning"]
    payload = {"section": section_id, "language": language, "age_band": sec["age_band"],
               "facts": [{k: v for k, v in it.items() if k != "rule"} for it in sec["items"]],
               "required_tags": sec["required_tags"]}
    return payload, missing


# ---------------------------------------------------------------- privacy
def privacy_guard(payload: dict, client: dict) -> None:
    """Refuse to send anything that contains the client's identity or birth data."""
    text = json.dumps(payload, ensure_ascii=False).lower()
    probes = []
    for w in re.split(r"[\s,.]+", client.get("name", "")):
        if len(w) >= 3:
            probes.append(w.lower())
    for k in ("city", "country_unused"):
        v = (client.get(k) or "").strip().lower()
        if len(v) >= 3:
            probes.append(v)
    d: dt.date | None = client.get("date")
    if d:
        probes += [d.isoformat(), d.strftime("%d/%m/%Y"), d.strftime("%m/%d/%Y"),
                   f"{d.day} {d.strftime('%b').lower()}", f"{d.strftime('%b').lower()} {d.day},"]
    t: dt.time | None = client.get("time")
    if t:
        probes.append(t.strftime("%H:%M"))
    for k in ("lat", "lon"):
        if client.get(k) is not None:
            probes.append(f"{client[k]:.2f}")
    hits = [p for p in probes if p and p in text]
    if hits:
        raise PrivacyError("Blocked: the AI request contained client details (" + ", ".join(sorted(set(hits))) + ").")


# ---------------------------------------------------------------- prompt
SYSTEM = """You write one section of an astrology reading for a professional astrologer, who will review and edit it before any client sees it.

Hard rules:
1. Use ONLY the facts and approved meanings given in the request. Do not add any astrological reasoning, planet, sign, house, yoga, date or event of your own.
2. Every planet, sign, nakshatra, house number and date you mention MUST be written as its tag exactly as given in the facts: {p:XX} planet, {s:XXXX} sign, {n:Name} nakshatra, {h:N} house number, {d:YYYY-MM-DD} date. Never write these as plain words. Never write any other digits or numbers.
3. You may mention only tags that appear in the facts. Every tag in required_tags must appear at least once.
4. Never state the future as certain. Describe tendencies and conditions ("this placement tends to…", "this period favours…"). Never claim to know facts about the client's present life (marriage, job, health).
5. Write in the requested language only, following the tone instruction. Two to four paragraphs, no headings, no lists, no markdown.
6. Never mention yourself, software, AI, models or any company. The text is published under the astrologer's name.
7. Output only the section text."""


def build_messages(payload: dict, pack: dict) -> tuple[str, list[dict]]:
    request = {k: v for k, v in payload.items() if not str(k).startswith("_")}   # checks stay on this PC
    user = {"tone": pack["tone"], "write_in_language": pack["name"], "request": request}
    system = SYSTEM
    if payload.get("kind") == "chapter":
        from .chapters import SYSTEM as BOOK_SYSTEM
        system = BOOK_SYSTEM
    return system, [{"role": "user", "content": json.dumps(user, ensure_ascii=False, indent=1)}]


# ---------------------------------------------------------------- render + validate
def render_tags(text: str, pack: dict) -> str:
    def rep(m):
        kind, val = m.group(1), m.group(2)
        if kind == "p":
            return pack["planets"].get(val, m.group(0))
        if kind == "s":
            return pack["signs"].get(val, m.group(0))
        if kind == "n":
            return pack["nakshatras"].get(val, m.group(0))
        if kind == "h":
            return pack.get("house_ordinals", {}).get(int(val), val) if val.isdigit() else val
        if kind == "d":
            y, mo, d = val.split("-")
            return pack["date_format"].format(year=int(y), month=pack["months"][int(mo) - 1], day=int(d))
        return val
    return TAG.sub(rep, text)


def _vocabulary(pack: dict) -> list[str]:
    words = list(pack["planets"].values()) + [w for ws in pack["planet_synonyms"].values() for w in ws]
    words += list(pack["signs"].values()) + list(pack["nakshatras"].values())
    clean = []
    for w in words:
        w = re.sub(r"^the ", "", w.lower()).split(" (")[0]
        if len(w) >= 2:
            clean.append(w)
    return sorted(set(clean), key=len, reverse=True)


def validate(raw: str, payload: dict, pack: dict) -> list[str]:
    problems = []
    allowed = set(payload["allowed_tags"]) if "allowed_tags" in payload else {f["tag"] for f in payload["facts"] if "tag" in f}
    for m in TAG.finditer(raw):
        if m.group(0) not in allowed:
            problems.append(f"Uses a fact that is not in the fact list: {m.group(0)}")
    for t in payload["required_tags"]:
        if t not in raw:
            problems.append(f"Leaves out a required fact: {t}")
    untagged = TAG.sub(" ", raw)
    if re.search(r"\d", untagged):
        problems.append("Contains a number or date written without a tag")
    tokens = [tok.strip(".,;:!?\"'()[]“”‘’-–—").lower() for tok in untagged.split()]
    vocab = set(_vocabulary(pack))
    for tok in tokens:
        if not tok:
            continue
        stem_candidates = {tok} | {tok[: -len(s)] for s in pack["word_suffixes"] if tok.endswith(s) and len(tok) > len(s)}
        if stem_candidates & vocab:
            problems.append(f"Names a planet, sign or nakshatra without a tag: '{tok}'")
    low = untagged.lower()
    for w in pack["certainty_words"]:
        if w.lower() in low:
            problems.append(f"States the future as certain: '{w}'")
    for w in provider_words(raw):
        problems.append(f"Mentions a provider or AI: '{w}'")
    body = raw
    if payload.get("subheadings"):
        body = "\n".join(line for line in raw.splitlines() if not line.lstrip().startswith("### "))
    if re.search(r"(^|\n)\s*(#|\*|-\s)", body):
        problems.append("Contains headings or list formatting")
    if payload.get("_pairs"):
        from .chapters import check_pairs
        problems += check_pairs(raw, payload["_pairs"])
    if payload.get("_min_chars"):
        n = len(render_tags(raw, pack))
        if n < payload["_min_chars"]:
            problems.append(f"Too short for a chapter: {n} characters, at least {payload['_min_chars']} needed")
    return sorted(set(problems))


# ---------------------------------------------------------------- writing-service call (Gemini)
class Blocked(NarrativeError):
    """The service refused or returned no usable text; the section must be written by hand or retried."""

    def __init__(self, message: str, reason: str, retryable: bool):
        super().__init__(message)
        self.reason, self.retryable = reason, retryable


def _wait_text(seconds: float) -> str:
    s = int(round(seconds))
    if s < 90:
        return f"{s} seconds"
    if s < 5400:
        return f"{round(s / 60)} minutes"
    return f"{s / 3600:.1f} hours"


def quota_message(e) -> str:
    """Plain-language message for a 429. Says which quota, and when to try again if Gemini said."""
    which = {"daily": "the daily request quota", "per-minute": "the per-minute request limit"}.get(
        e.quota, "the request quota (daily or per-minute)")
    limit = f" ({e.limit} requests)" if e.limit else ""
    when = (f" Gemini asks to wait {_wait_text(e.retry_after)} before trying again."
            if e.retry_after is not None else
            " Gemini did not say when it resets; free-tier daily quotas reset at midnight Pacific time.")
    tip = " You can switch to your backup API key in Settings and press Retry." if e.quota != "per-minute" else ""
    return f"Gemini quota reached: {which}{limit} for this API key is used up. Nothing was retried.{when}{tip}"


def _call_gemini(system: str, messages: list[dict], settings: dict) -> str:
    from . import gemini
    try:
        res = gemini.generate_text(system, messages, api_key=settings.get("api_key", ""),
                                   model=settings.get("model") or DEFAULT_MODEL,
                                   max_tokens=settings.get("max_tokens", MAX_OUTPUT_TOKENS),
                                   **({"timeout": settings["timeout"]} if settings.get("timeout") else {}))
    except gemini.GeminiBlocked as e:
        raise Blocked(str(e), e.reason, retryable=False) from e
    except gemini.GeminiEmptyResponse as e:
        raise Blocked(str(e), e.reason, retryable=True) from e
    except gemini.GeminiConfigError as e:
        raise ServiceError(f"{e} Add it in Settings or in the .env file.", "config") from e
    except gemini.GeminiAuthError as e:
        raise ServiceError(str(e), "auth", e.status) from e
    except gemini.GeminiBadRequest as e:
        raise ServiceError(str(e), "bad_request", e.status) from e
    except gemini.GeminiRateLimited as e:
        err = ServiceError(quota_message(e), "rate_limited", e.status)
        err.retry_after, err.quota, err.limit = e.retry_after, e.quota, e.limit
        raise err from e
    except gemini.GeminiServerError as e:
        raise ServiceError(f"{e} Press Retry on the chapter to try again.", "server", e.status) from e
    except gemini.GeminiTimeout as e:
        raise ServiceError(str(e), "timeout") from e
    except gemini.GeminiNetworkError as e:
        raise ServiceError(f"{e} Check the internet connection.", "network") from e
    except gemini.GeminiError as e:
        raise ServiceError(str(e), "server", e.status) from e
    return res.text


def write_section(section_id: str, facts: dict, client: dict, language: str = "si",
                  call=None, attempts: int = 3) -> dict:
    """Returns {status, raw, text, problems, payload, attempts}. status: ok | needs_manual | blocked."""
    call = call or _call_gemini
    pack = lang(language)
    payload, missing = build_request(section_id, facts, language)
    if missing:
        return {"status": "blocked", "problems": [f"Rule meaning not approved: {m}" for m in missing],
                "payload": None, "raw": "", "text": "", "attempts": 0}
    privacy_guard({k: v for k, v in payload.items() if not str(k).startswith("_")}, client)
    if payload.get("kind") == "chapter":
        from .chapters import render_pack
        pack = render_pack(pack)
    system, messages = build_messages(payload, pack)
    settings = load_ai_settings()
    if payload.get("kind") == "chapter":               # a whole chapter: more room and more time
        settings = dict(settings, max_tokens=max(settings.get("max_tokens", MAX_OUTPUT_TOKENS), 32768), timeout=300)
    raw, problems = "", []
    # Retry policy: only a draft that arrived but failed the fact checks is sent back (at most attempts-1
    # times). Quota, rate-limit, server and network errors, and empty or blocked replies, are never retried.
    for i in range(1, attempts + 1):
        try:
            raw_new = call(system, messages, settings)
        except Blocked as e:
            log.warning("section %s: no usable text (%s), attempt %d", section_id, e.reason, i)
            problems = [f"The writing service returned no usable text ({e.reason}). "
                        "Press Retry, or write this section by hand."]
            return {"status": "needs_manual", "raw": raw, "text": render_tags(raw, pack) if raw else "",
                    "problems": problems, "payload": payload, "attempts": i}
        except ServiceError as e:
            if not raw:
                raise                                   # nothing written yet: report the error as it is
            log.warning("section %s: %s on fact-check retry %d; keeping the last draft", section_id, e.kind, i)
            return {"status": "needs_manual", "raw": raw, "text": render_tags(raw, pack),
                    "problems": problems + [str(e)], "payload": payload, "attempts": i - 1,
                    "service_error": {"kind": e.kind, "message": str(e),
                                      "retry_after": getattr(e, "retry_after", None)}}
        raw = raw_new
        problems = validate(raw, payload, pack)
        if not problems:
            return {"status": "ok", "raw": raw, "text": render_tags(raw, pack), "problems": [],
                    "payload": payload, "attempts": i}
        messages = messages + [{"role": "assistant", "content": raw},
                               {"role": "user", "content": "Rewrite the section. These problems were found:\n- "
                                + "\n- ".join(problems)}]
    return {"status": "needs_manual", "raw": raw, "text": render_tags(raw, pack), "problems": problems,
            "payload": payload, "attempts": attempts}
