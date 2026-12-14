"""Nekath workstation – localhost dashboard (single user)."""
from __future__ import annotations

import datetime as dt
import json
import logging
import os
import re
import sqlite3
import traceback
import uuid
from pathlib import Path
from zoneinfo import ZoneInfo, available_timezones

from fastapi import FastAPI, HTTPException, Request
from fastapi.responses import FileResponse, HTMLResponse, JSONResponse
from fastapi.staticfiles import StaticFiles
from pydantic import BaseModel, Field

from . import astro, book, chapters, facts, narrative, pdf, places, report

APP = Path(__file__).resolve().parent
DATA = APP / "data"
REPORTS = DATA / "reports"
LOGS = APP.parent / "logs"
for d in (DATA, REPORTS, LOGS):
    d.mkdir(parents=True, exist_ok=True)
DB = DATA / "nekath.db"
SETTINGS = DATA / "settings.json"

logging.basicConfig(filename=LOGS / "nekath.log", level=logging.INFO,
                    format="%(asctime)s %(levelname)s %(message)s")
log = logging.getLogger("nekath")
VERSION = "v10"

app = FastAPI(title="Nekath Workstation", docs_url=None, redoc_url=None)
TIMEZONES = available_timezones()
app.mount("/fonts", StaticFiles(directory=APP / "assets" / "fonts"), name="fonts")


def db():
    con = sqlite3.connect(DB)
    con.row_factory = sqlite3.Row
    con.execute("""CREATE TABLE IF NOT EXISTS clients(
        id TEXT PRIMARY KEY, name TEXT, dob TEXT, tob TEXT, city TEXT, country TEXT,
        lat REAL, lon REAL, tz TEXT, utc_offset REAL, created TEXT, updated TEXT)""")
    con.execute("""CREATE TABLE IF NOT EXISTS sections(
        client_id TEXT, section TEXT, language TEXT, status TEXT, ai_text TEXT, problems TEXT,
        text TEXT, approved INTEGER DEFAULT 0, model TEXT, payload TEXT, updated TEXT,
        PRIMARY KEY(client_id, section, language))""")
    con.execute("""CREATE TABLE IF NOT EXISTS reports(
        id TEXT PRIMARY KEY, client_id TEXT, file TEXT, created TEXT, report_date TEXT, preflight TEXT)""")
    if "title" not in [r[1] for r in con.execute("PRAGMA table_info(sections)")]:
        con.execute("ALTER TABLE sections ADD COLUMN title TEXT")     # chapter title as drafted
    return con


def load_settings() -> dict:
    if SETTINGS.exists():
        return json.loads(SETTINGS.read_text(encoding="utf-8"))
    return {"author": "", "credentials": "", "contact": ""}


# ---------------------------------------------------------------- models
class BirthIn(BaseModel):
    language: str = "si"
    name: str = Field(min_length=1, max_length=120)
    dob: str
    tob: str
    city: str = ""
    country: str = ""
    lat: float = Field(ge=-90, le=90)
    lon: float = Field(ge=-180, le=180)
    tz: str
    utc_offset: float | None = Field(default=None, ge=-14, le=14)
    report_date: str | None = None
    client_id: str | None = None


class SectionWriteIn(BirthIn):
    language: str = "si"


class SectionApproveIn(BaseModel):
    client_id: str
    language: str = "si"
    text: str = Field(min_length=1)
    approved: bool = True
    title: str | None = None


class AISettingsIn(BaseModel):
    api_key: str | None = None
    model: str | None = None
    backup_key: str | None = None
    active_key: str | None = None          # "primary" | "backup"


class RuleApproveIn(BaseModel):
    approved: bool


class SettingsIn(BaseModel):
    author: str = ""
    credentials: str = ""
    contact: str = ""


class PlaceIn(BaseModel):
    name: str = Field(min_length=1)
    country: str = ""
    lat: float = Field(ge=-90, le=90)
    lon: float = Field(ge=-180, le=180)
    tz: str


def fail(code: str, msg_si: str, msg_en: str, status: int = 422, **extra):
    raise HTTPException(status, {"code": code, "message_si": msg_si, "message_en": msg_en, **extra})


def to_birth(p: BirthIn) -> tuple[astro.BirthData, dt.datetime]:
    try:
        d = dt.date.fromisoformat(p.dob)
    except ValueError:
        fail("bad_date", "උපන් දිනය වලංගු දිනයක් නොවේ.", "The birth date is not a real calendar date.")
    if not (1800 <= d.year <= 2100):
        fail("bad_date", "වර්ෂය 1800–2100 අතර විය යුතුය.", "Year must be between 1800 and 2100.")
    m = re.fullmatch(r"(\d{1,2}):(\d{2})(?::(\d{2}))?", p.tob.strip())
    if not m or int(m[1]) > 23 or int(m[2]) > 59 or int(m[3] or 0) > 59:
        fail("bad_time", "උපන් වේලාව වලංගු නොවේ (පැය:මිනිත්තු).", "Birth time must be HH:MM or HH:MM:SS.")
    t = dt.time(int(m[1]), int(m[2]), int(m[3] or 0))
    if p.tz not in TIMEZONES:
        fail("bad_tz", "කාල කලාපය හඳුනාගත නොහැක.", "Unknown time zone.")
    b = astro.BirthData(p.name.strip(), d, t, p.tz, p.lat, p.lon, p.city.strip(), p.country.strip(), p.utc_offset)
    try:
        b.local_dt()
    except astro.AmbiguousTime as e:
        opts = [o.total_seconds() / 3600 for o in (e.off1, e.off2) if o is not None]
        fail("ambiguous_time", "මෙම වේලාව දිවා ආලෝක කාල වෙනස නිසා අපැහැදිලියි. UTC වෙනස තෝරන්න.",
             "This local time is ambiguous or skipped (daylight saving). Choose the UTC offset.", options=opts)
    if p.report_date:
        try:
            rd_date = dt.date.fromisoformat(p.report_date)
        except ValueError:
            fail("bad_report_date", "වාර්තා දිනය වලංගු නොවේ.", "The report date is not valid.")
        zone = ZoneInfo(p.tz)
        rd = dt.datetime.combine(rd_date, dt.time(12, 0), tzinfo=zone)
    else:
        rd = dt.datetime.now(dt.timezone.utc)
    return b, rd


# ---------------------------------------------------------------- errors
@app.exception_handler(Exception)
async def unhandled(request: Request, exc: Exception):
    eid = uuid.uuid4().hex[:8]
    log.error("error %s on %s\n%s", eid, request.url.path, traceback.format_exc())
    return JSONResponse(status_code=500, content={"detail": {
        "code": "internal", "error_id": eid,
        "message_si": f"අනපේක්ෂිත දෝෂයකි (අංකය {eid}). logs ෆෝල්ඩරය බලන්න.",
        "message_en": f"Unexpected error (id {eid}). Details are in the logs folder."}})


# ---------------------------------------------------------------- routes
@app.get("/", response_class=HTMLResponse)
def home():
    html = (APP / "templates" / "dashboard.html").read_text(encoding="utf-8").replace("{{VERSION}}", VERSION)
    return HTMLResponse(html, headers={"Cache-Control": "no-store"})   # never show a stale dashboard


@app.get("/api/places")
def api_places(q: str = ""):
    return places.search(q)


@app.post("/api/places")
def api_save_place(p: PlaceIn):
    if p.tz not in TIMEZONES:
        fail("bad_tz", "කාල කලාපය හඳුනාගත නොහැක.", "Unknown time zone.")
    places.save_user_place({"name": p.name, "label": p.name, "country": p.country,
                            "lat": p.lat, "lon": p.lon, "tz": p.tz, "src": "user"})
    return {"ok": True}


@app.get("/api/timezones")
def api_tz():
    return sorted(TIMEZONES)


@app.get("/api/settings")
def get_settings():
    return load_settings()


@app.post("/api/settings")
def set_settings(s: SettingsIn):
    SETTINGS.write_text(json.dumps(s.model_dump(), ensure_ascii=False, indent=1), encoding="utf-8")
    return {"ok": True}


@app.post("/api/preview")
def preview(p: BirthIn):
    b, rd = to_birth(p)
    c = astro.compute(b)
    rows = astro.planet_table(c)
    vim = astro.vimshottari(c)
    cur = astro.antars_from(vim, rd.astimezone(b.local_dt().tzinfo), 1)[0]
    return {"utc_offset": b.utc_offset_hours(), "rows": rows,
            "current_dasha": f"{astro.PLANET_EN[cur.maha]} / {astro.PLANET_EN[cur.antar]} "
                             f"({cur.start.date().isoformat()} – {cur.end.date().isoformat()})",
            "lagna": f'{astro.SIGN_SI[astro.sign_of(c.lon["Lg"])]} {astro.dms(c.lon["Lg"])}'}


@app.post("/api/facts")
def api_facts(p: BirthIn):
    """The language-neutral fact list the narrative step will receive (no name, birth date or place)."""
    b, rd = to_birth(p)
    return facts.build(b, rd)


def _save_client(con, p: BirthIn, b: astro.BirthData) -> str:
    now = dt.datetime.now().isoformat(timespec="seconds")
    cid = p.client_id or uuid.uuid4().hex
    exists = con.execute("SELECT 1 FROM clients WHERE id=?", (cid,)).fetchone()
    vals = (b.name, b.date.isoformat(), b.time.isoformat(), b.city, b.country, b.lat, b.lon, b.tz,
            p.utc_offset, now)
    if exists:
        con.execute("UPDATE clients SET name=?,dob=?,tob=?,city=?,country=?,lat=?,lon=?,tz=?,utc_offset=?,updated=? "
                    "WHERE id=?", vals + (cid,))
    else:
        con.execute("INSERT INTO clients VALUES(?,?,?,?,?,?,?,?,?,?,?,?)", (cid,) + vals[:-1] + (now, now))
    return cid


@app.post("/api/book")
async def make_book(p: BirthIn):
    """Merge All Chapters & Generate PDF: only when all five chapters are approved. Data pages first,
    then chapters 1–5 in their defined order."""
    approved = {s["id"] for s in approved_sections(p.client_id, p.language)}
    missing = [c for c in chapters.CHAPTER_IDS if c not in approved]
    if not p.client_id or missing:
        fail("book_incomplete", "සියලු පරිච්ඡේද පහ අනුමත කළ යුතුය.",
             "All five chapters must be approved first. Not approved: " + ", ".join(missing or chapters.CHAPTER_IDS),
             status=409, missing=missing or chapters.CHAPTER_IDS)
    return await make_report(p)


@app.post("/api/report")
async def make_report(p: BirthIn):
    b, rd = to_birth(p)
    settings = load_settings()
    titles = chapters.titles(chapters.book_facts(b, rd), p.language)
    sections = approved_sections(p.client_id, p.language, titles)
    is_book = any(sec["id"] in chapters.CHAPTER_IDS for sec in sections)
    html, meta = report.render(b, rd, settings, sections=sections)
    rid = uuid.uuid4().hex
    safe = re.sub(r"[^A-Za-z0-9 _.-]", "", b.name).strip().replace(" ", "_") or "client"
    out = REPORTS / f"{safe}_{b.date.isoformat()}_{rid[:6]}.pdf"
    layout: list[str] = []
    engine = await pdf._render(html, out, layout, outline=is_book)
    doc_title = f"{b.name} – ජන්ම පත්‍රය" + (" සහ ජීවිත පොත" if is_book else "")
    if is_book:
        book.clean_outline(out, meta["expected_pages"], [sec["title"] for sec in sections])
    pdf.white_label(out, title=doc_title, author=(settings.get("author") or "").strip())
    checks = pdf.preflight(out, [b.name, "ජන්ම පත්‍රය"], expect_pages=meta["expected_pages"], at_least=meta["flowing"],
                           layout=layout)
    if is_book:
        checks += book.chapter_checks(out, meta["expected_pages"], [sec["title"] for sec in sections])
        missing = [titles[c] for c in chapters.CHAPTER_IDS if c not in {sec["id"] for sec in sections}]
        if missing:
            checks.append({"check": "All five chapters approved", "ok": False,
                           "detail": "not approved yet: " + " · ".join(missing)})
    ok = all(c["ok"] for c in checks)
    con = db()
    with con:
        cid = _save_client(con, p, b)
        con.execute("INSERT INTO reports VALUES(?,?,?,?,?,?)",
                    (rid, cid, out.name, dt.datetime.now().isoformat(timespec="seconds"),
                     rd.date().isoformat(), json.dumps(checks, ensure_ascii=False)))
    log.info("report %s for %s via %s ok=%s", rid, b.name, engine, ok)
    return {"report_id": rid, "client_id": cid, "ok": ok, "preflight": checks, "engine": engine,
            "download": f"/api/reports/{rid}/download" if ok else None, "filename": out.name}


# ---------------------------------------------------------------- AI narrative
@app.get("/api/ai-settings")
def get_ai_settings():
    return narrative.public_ai_settings()


@app.post("/api/ai-settings")
def set_ai_settings(s: AISettingsIn):
    try:
        narrative.save_ai_settings(s.api_key, s.model, s.backup_key, s.active_key)
    except ValueError:
        fail("bad_settings", "යතුර හෝ මාදිලියේ නම වලංගු නැත.", "The API key or model name is not valid.")
    return narrative.public_ai_settings()


@app.get("/api/rules")
def get_rules():
    return list(narrative.load_rules().values())


@app.post("/api/rules/{rule_id}/approve")
def approve_rule(rule_id: str, body: RuleApproveIn):
    try:
        narrative.set_approval(rule_id, body.approved)
    except KeyError:
        raise HTTPException(404, {"code": "not_found", "message_si": "නීතිය හමු නොවීය.", "message_en": "Rule not found."})
    return {"ok": True}


def _client_dict(b: astro.BirthData) -> dict:
    return {"name": b.name, "city": b.city, "date": b.date, "time": b.time, "lat": b.lat, "lon": b.lon}


# kind -> (code, HTTP status, Sinhala message)
SERVICE_ERRORS = {
    "config": ("ai_not_configured", 503, "ලිවීමේ සේවාවේ API යතුර සකසා නැත. Settings වෙත යන්න."),
    "auth": ("ai_auth", 502, "API යතුර වලංගු නැත හෝ අවසර නැත. Settings පරීක්ෂා කරන්න."),
    "bad_request": ("ai_bad_request", 502, "ලිවීමේ සේවාව ඉල්ලීම ප්‍රතික්ෂේප කළේය. මාදිලියේ නම පරීක්ෂා කරන්න."),
    "rate_limited": ("ai_rate_limited", 429, "ඉල්ලීම් සීමාව ඉක්මවා ඇත. මිනිත්තු කිහිපයකින් නැවත උත්සාහ කරන්න."),
    "server": ("ai_unavailable", 503, "ලිවීමේ සේවාව තාවකාලිකව ලබා ගත නොහැක. පසුව නැවත උත්සාහ කරන්න."),
    "timeout": ("ai_timeout", 504, "ලිවීමේ සේවාව නියමිත කාලය තුළ පිළිතුරු දුන්නේ නැත."),
    "network": ("ai_network", 503, "අන්තර්ජාල සම්බන්ධතාවය පරීක්ෂා කරන්න."),
}


@app.post("/api/sections/{section}/write")
def write_section(section: str, p: SectionWriteIn):
    if section not in narrative.SECTIONS:
        raise HTTPException(404, {"code": "not_found", "message_si": "කොටස හමු නොවීය.", "message_en": "Unknown section."})
    b, rd = to_birth(p)
    title = None
    if section in chapters.CHAPTER_IDS:
        f = chapters.book_facts(b, rd)
        title = chapters.titles(f, p.language)[section]
    else:
        f = facts.build(b, rd)
    try:
        r = narrative.write_section(section, f, _client_dict(b), p.language)
    except narrative.PrivacyError as e:
        log.error("privacy block: %s", e)
        fail("privacy_block", "පෞද්ගලික තොරතුරු ලිවීමේ සේවාවට යැවීම නැවැත්විණි.", str(e), status=409)
    except narrative.ServiceError as e:
        log.error("writing service %s (HTTP %s): %s", e.kind, e.status, e)
        code, status, si = SERVICE_ERRORS.get(e.kind, SERVICE_ERRORS["server"])
        extra = {"kind": e.kind, "section": section}
        if e.kind == "rate_limited":
            ra = getattr(e, "retry_after", None)
            extra.update(retry_after=ra, quota=getattr(e, "quota", None))
            si = ("ලිවීමේ සේවාවේ ඉල්ලීම් සීමාව (" + {"daily": "දිනපතා", "per-minute": "මිනිත්තුවකට"}.get(getattr(e, "quota", None), "දිනපතා හෝ මිනිත්තුවකට")
                  + ") අවසන්. නැවත උත්සාහ කළේ නැත." + (f" තත්පර {int(ra)}කින් පසු නැවත උත්සාහ කරන්න." if ra else "")
                  + " Settings හි උපස්ථ යතුර භාවිත කළ හැක.")
        fail(code, si, str(e), status=status, **extra)
    except narrative.NarrativeError as e:
        fail("ai_unavailable", "ලිවීමේ සේවාව භාවිත කළ නොහැක.", str(e), status=503)
    except Exception as e:  # anything unexpected in the integration layer
        log.error("writing service unexpected error: %r\n%s", e, traceback.format_exc())
        fail("ai_unavailable", "ලිවීමේ සේවාවට සම්බන්ධ විය නොහැක. පසුව නැවත උත්සාහ කරන්න.",
             f"Could not reach the writing service ({type(e).__name__}). See logs/nekath.log.", status=503)
    con = db()
    with con:
        cid = _save_client(con, p, b)
        con.execute("INSERT OR REPLACE INTO sections(client_id,section,language,status,ai_text,problems,text,approved,"
                    "model,payload,updated,title) VALUES(?,?,?,?,?,?,?,?,?,?,?,?)",
                    (cid, section, p.language, r["status"], r["raw"], json.dumps(r["problems"], ensure_ascii=False),
                     r["text"], 0, narrative.load_ai_settings().get("model"),
                     json.dumps(r["payload"], ensure_ascii=False), dt.datetime.now().isoformat(timespec="seconds"), title))
    sent = {k: v for k, v in (r["payload"] or {}).items() if not str(k).startswith("_")} if r["payload"] else None
    return {"client_id": cid, **{k: r[k] for k in ("status", "text", "problems", "attempts")},
            "facts_sent": sent, "title": title, "service_error": r.get("service_error")}


@app.post("/api/sections/{section}/approve")
def approve_section(section: str, body: SectionApproveIn):
    con = db()
    with con:
        cur = con.execute("UPDATE sections SET text=?, approved=?, updated=? WHERE client_id=? AND section=? AND language=?",
                          (body.text, 1 if body.approved else 0, dt.datetime.now().isoformat(timespec="seconds"),
                           body.client_id, section, body.language))
        if cur.rowcount == 0:
            con.execute("INSERT INTO sections(client_id,section,language,status,ai_text,problems,text,approved,"
                        "model,payload,updated,title) VALUES(?,?,?,?,?,?,?,?,?,?,?,?)",
                        (body.client_id, section, body.language, "manual", "", "[]", body.text,
                         1 if body.approved else 0, "", "null", dt.datetime.now().isoformat(timespec="seconds"),
                         body.title))
    return {"ok": True}


@app.get("/api/version")
def version():
    return {"version": VERSION}


@app.get("/api/sections")
def list_sections(client_id: str, language: str = "si"):
    con = db()
    rows = con.execute("SELECT section,status,text,problems,approved,model,updated FROM sections WHERE client_id=? AND language=?",
                       (client_id, language)).fetchall()
    return [{**dict(r), "problems": json.loads(r["problems"] or "[]")} for r in rows]


def approved_sections(client_id: str | None, language: str, titles: dict | None = None) -> list[dict]:
    """Approved text for the PDF. When any book chapter is approved, the book is printed: chapters 1–5 in
    order (each with the title it was drafted under), after the data pages."""
    if not client_id:
        return []
    con = db()
    rows = con.execute("SELECT section,text,title FROM sections WHERE client_id=? AND language=? AND approved=1",
                       (client_id, language)).fetchall()
    by = {r["section"]: r for r in rows}
    if any(c in by for c in chapters.CHAPTER_IDS):
        return [{"id": c, "title": by[c]["title"] or (titles or {}).get(c, c), "blocks": chapters.to_blocks(by[c]["text"])}
                for c in chapters.CHAPTER_IDS if c in by]
    pack = narrative.lang(language)
    return [{"id": r["section"], "title": pack["sections"].get(r["section"], r["section"]), "text": r["text"]}
            for r in rows if r["section"] in narrative.SECTIONS]


@app.post("/api/chapters/titles")
def chapter_titles(p: BirthIn):
    b, rd = to_birth(p)
    t = chapters.titles(chapters.book_facts(b, rd), p.language)
    return [{"id": c, "title": t[c]} for c in chapters.CHAPTER_IDS]


@app.get("/api/reports/{rid}/download")
def download(rid: str):
    con = db()
    r = con.execute("SELECT file, preflight FROM reports WHERE id=?", (rid,)).fetchone()
    if not r:
        raise HTTPException(404, {"code": "not_found", "message_si": "වාර්තාව හමු නොවීය.", "message_en": "Report not found."})
    if not all(c["ok"] for c in json.loads(r["preflight"])):
        raise HTTPException(409, {"code": "preflight_failed", "message_si": "පූර්ව පරීක්ෂාව අසාර්ථකයි; බාගත කළ නොහැක.",
                                  "message_en": "This report failed its checks and cannot be downloaded."})
    return FileResponse(REPORTS / r["file"], media_type="application/pdf", filename=r["file"])


@app.get("/api/clients")
def clients():
    con = db()
    rows = con.execute("""SELECT c.*, (SELECT MAX(created) FROM reports r WHERE r.client_id=c.id) AS last_report
                          FROM clients c ORDER BY updated DESC""").fetchall()
    return [dict(r) for r in rows]


@app.delete("/api/clients/{cid}")
def delete_client(cid: str):
    con = db()
    with con:
        files = [r["file"] for r in con.execute("SELECT file FROM reports WHERE client_id=?", (cid,))]
        con.execute("DELETE FROM reports WHERE client_id=?", (cid,))
        con.execute("DELETE FROM clients WHERE id=?", (cid,))
    for f in files:
        (REPORTS / f).unlink(missing_ok=True)
    return {"ok": True}


# ---------------------------------------------------------------- step-by-step book builder (background job)
# The browser never waits on a long request: it starts a job and polls its progress. The job runs the
# steps one at a time on the server, so only one call to the writing service is ever in flight.
import threading  # noqa: E402
import time as _time  # noqa: E402

PIPE_PAUSE_S = float(os.environ.get("NEKATH_PAUSE_S", "15"))    # between writing-service calls
_jobs: dict[str, dict] = {}
_job_lock = threading.Lock()          # one book job at a time


class BuildIn(BirthIn):
    auto_approve: bool = False        # approve chapters that pass every check (otherwise stop for review)


def _step(job, i, status, msg="", ms=None):
    s = job["steps"][i]
    s["status"], s["message"] = status, msg
    if ms is not None:
        s["ms"] = ms
    job["updated"] = _time.time()


def _detail(e) -> dict:
    d = getattr(e, "detail", None)
    return d if isinstance(d, dict) else {"message_en": str(e), "message_si": ""}


def _run_job(job: dict, p: BuildIn) -> None:
    import asyncio
    steps = job["steps"]
    try:
        # 1. data pages: chart, dashas and client record
        t0 = _time.time()
        b, rd = to_birth(p)
        con = db()
        with con:
            cid = _save_client(con, p, b)
        p.client_id = job["client_id"] = cid
        titles = chapters.titles(chapters.book_facts(b, rd), p.language)
        for n, c in enumerate(chapters.CHAPTER_IDS):
            steps[1 + n]["title"] = titles[c]
        _step(job, 0, "done", "chart, dashas and data pages ready", int((_time.time() - t0) * 1000))

        # 2–6. chapters, one call at a time; already written chapters are kept
        have = {r["section"]: r for r in list_sections(cid, p.language)}
        called = False
        for n, c in enumerate(chapters.CHAPTER_IDS):
            i = 1 + n
            if job.get("cancel"):
                _step(job, i, "stopped", "stopped by you")
                job["state"] = "stopped"
                return
            if have.get(c, {}).get("text"):
                _step(job, i, "skipped", "already written – kept as it is", 0)
                continue
            if called and PIPE_PAUSE_S > 0:
                for left in range(int(PIPE_PAUSE_S), 0, -1):
                    _step(job, i, "waiting", f"waiting {left} s (per-minute limit)")
                    _time.sleep(1)
            _step(job, i, "running", "writing…")
            t0 = _time.time()
            called = True
            try:
                r = write_section(c, SectionWriteIn(**p.model_dump()))
            except HTTPException as e:
                d = _detail(e)
                _step(job, i, "failed", d.get("message_en") or "failed", int((_time.time() - t0) * 1000))
                job.update(state="failed", error=d, failed_step=i)
                return
            ms = int((_time.time() - t0) * 1000)
            if r.get("service_error"):
                _step(job, i, "failed", r["service_error"]["message"], ms)
                job.update(state="failed", error=r["service_error"], failed_step=i)
                return
            if r["status"] == "ok":
                _step(job, i, "done", "written – passed every check", ms)
            else:
                _step(job, i, "done", "written – failed some checks: edit it on its card", ms)
            have[c] = {"text": r["text"], "status": r["status"], "approved": 0}

        # 7. review / approval
        have = {r["section"]: r for r in list_sections(cid, p.language)}
        pending = [c for c in chapters.CHAPTER_IDS if not have.get(c, {}).get("approved")]
        if pending and p.auto_approve:
            for c in list(pending):
                if have[c]["status"] in ("ok", "manual"):
                    approve_section(c, SectionApproveIn(client_id=cid, language=p.language, text=have[c]["text"],
                                                        title=have[c].get("title")))
                    pending.remove(c)
        if pending:
            names = ", ".join(c[2:] for c in pending)
            _step(job, 6, "waiting", f"approve chapter {names} on the cards, then press Build again")
            job["state"] = "needs_review"
            return
        _step(job, 6, "done", "all five chapters approved", 0)

        # 8. merge the data pages and chapters 1–5, then preflight
        _step(job, 7, "running", "merging and checking the PDF…")
        t0 = _time.time()
        try:
            rep = asyncio.run(make_book(p))
        except HTTPException as e:
            d = _detail(e)
            _step(job, 7, "failed", d.get("message_en") or "failed", int((_time.time() - t0) * 1000))
            job.update(state="failed", error=d, failed_step=7)
            return
        job["report"] = rep
        bad = [c["check"] for c in rep["preflight"] if not c["ok"]]
        _step(job, 7, "done" if rep["ok"] else "failed",
              "PDF ready" if rep["ok"] else "PDF failed checks: " + "; ".join(bad), int((_time.time() - t0) * 1000))
        job["state"] = "done" if rep["ok"] else "failed"
    except Exception as e:                     # never leave a job hanging
        log.error("book job failed: %r\n%s", e, traceback.format_exc())
        running = next((i for i, s in enumerate(steps) if s["status"] in ("running", "waiting", "pending")), 7)
        _step(job, running, "failed", f"unexpected error ({type(e).__name__}); see logs/nekath.log")
        job.update(state="failed", error={"message_en": str(e)})
    finally:
        job["finished"] = _time.time()
        if _job_lock.locked():
            _job_lock.release()


STEP_NAMES_SI = ["දත්ත පිටු: ජන්ම පත්‍රය, සටහන් සහ දශා වගු"] + [""] * 5 + [
    "ජ්‍යෝතිෂවේදියාගේ සමාලෝචනය සහ අනුමැතිය", "ඒකාබද්ධ කර PDF පොත සෑදීම"]


@app.post("/api/book/build")
def start_build(p: BuildIn):
    if not _job_lock.acquire(blocking=False):
        running = next((j for j in _jobs.values() if not j.get("finished")), None)
        fail("job_running", "පොතක් දැනටමත් සැකසෙමින් පවතී.", "A book is already being built; wait for it to finish.",
             status=409, job_id=running["id"] if running else None)
    jid = uuid.uuid4().hex[:12]
    steps = [{"n": i + 1, "title": STEP_NAMES_SI[i] or f"පරිච්ඡේදය {i}", "status": "pending", "message": "", "ms": None}
             for i in range(8)]
    job = {"id": jid, "state": "running", "steps": steps, "client_id": p.client_id, "started": _time.time(),
           "auto_approve": p.auto_approve}
    _jobs[jid] = job
    threading.Thread(target=_run_job, args=(job, p), daemon=True).start()
    return job


@app.get("/api/book/jobs/{jid}")
def job_status(jid: str):
    if jid not in _jobs:
        raise HTTPException(404, {"code": "not_found", "message_si": "කාර්යය හමු නොවීය.", "message_en": "No such job."})
    j = _jobs[jid]
    done = sum(1 for s in j["steps"] if s["status"] in ("done", "skipped"))
    return dict(j, progress=done, total=len(j["steps"]))


@app.post("/api/book/jobs/{jid}/stop")
def job_stop(jid: str):
    if jid in _jobs:
        _jobs[jid]["cancel"] = True
    return {"ok": True}
