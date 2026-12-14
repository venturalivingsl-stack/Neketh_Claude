"""Five book chapters for any client: titles, requests, privacy, validation and the full dashboard flow."""
import datetime as dt
import json
import re
import sys
from pathlib import Path

import pytest

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
from app import astro, book, chapters, narrative  # noqa: E402

RD = dt.datetime(2026, 12, 14, 12, tzinfo=dt.timezone(dt.timedelta(hours=5.5)))
RONALD = astro.BirthData("රොනල්ඩ් රුක්ෂාන් ජේකබ්", dt.date(1985, 8, 30), dt.time(6, 55), "Asia/Colombo",
                         lat=6.9319, lon=79.8478, city="Colombo", country="Sri Lanka")
KAVINDA = book.birth(book.load(Path(__file__).resolve().parents[1] / "clients" / "1981-11-05_kavinda.json"))
PACK = chapters.render_pack(narrative.lang("si"))


def client_of(b):
    return {"name": b.name, "city": b.city, "date": b.date, "time": b.time, "lat": b.lat, "lon": b.lon}


def fake_chapter(system: str, messages: list[dict], settings: dict) -> str:
    """A stand-in writer that only uses the request's own facts, the way the real one must."""
    req = json.loads(messages[0]["content"])["request"]
    planets = {p["planet"]: p for p in req["chart"]["planets"]}
    out = []
    for t in req["required_tags"]:
        if t.startswith("{p:") and t in planets:
            pl = planets[t]
            out.append(f"### {t} ගැන")
            out.append(f"{t} {pl['sign']} රාශියේ {pl['house']} භාවයේ සිටීම ඔබේ රැකියාවට හා පවුලේ සාමයට "
                       f"සහනයක් ගෙන එන්නට ඉඩ ඇත.")
        elif t.startswith("{s:"):
            out.append(f"ඔබේ ලග්නය {t} වීම ඔබේ මනසට ස්ථාවර බවක් ලබා දෙන්නට ඉඩ ඇත.")
        elif t.startswith("{d:"):
            out.append(f"{t} යන දිනය ඔබේ මූල්‍ය සැලසුම්වලට වැදගත් සන්ධිස්ථානයක් වන්නට ඉඩ ඇත.")
    filler = ("ඉවසීම, කැපවීම හා කරුණාව ඔබේ රැකියාවේ ස්ථාවරත්වයටත් පවුලේ සමගියටත් ශක්තියක් වන්නට ඉඩ ඇති "
              "අතර, සෑම තීරණයකටම පෙර සන්සුන්ව සිතා බැලීම ඔබේ සිතේ සාමය රැක දෙයි.")
    body = "\n\n".join(out)
    while len(narrative.render_tags(body, PACK)) < 4000:
        body += "\n\n" + filler
    return body


# ---------------------------------------------------------------- titles and requests
def test_kavinda_titles_are_his_approved_titles():
    bf = chapters.book_facts(KAVINDA, RD)
    assert [chapters.titles(bf)[c] for c in chapters.CHAPTER_IDS] == book.CHAPTER_TITLES


def test_ronald_titles():
    t = chapters.titles(chapters.book_facts(RONALD, RD))
    assert t["ch2"] == "අතීත ජීවන ගමන්මග සමාලෝචනය (1985 – 2016)"
    assert t["ch3"] == "වර්තමාන කාලසීමාව – ශනි මහදශාවේ රවි අන්තර්දශාව (2026-06-16 සිට 2027-05-29 දක්වා)"
    assert t["ch4"] == "අනාගත දැක්ම සහ දශා විග්‍රහය (2027 – අවුරුදු 80 දක්වා)"


@pytest.mark.parametrize("who", [KAVINDA, RONALD])
@pytest.mark.parametrize("ch", chapters.CHAPTER_IDS)
def test_requests_hold_no_personal_data(who, ch):
    payload, _ = narrative.build_request(ch, chapters.book_facts(who, RD), "si")
    sent = {k: v for k, v in payload.items() if not k.startswith("_")}
    narrative.privacy_guard(sent, client_of(who))
    text = json.dumps(sent, ensure_ascii=False)
    assert who.date.isoformat() not in text and "age 80" in text or ch in ("ch1", "ch2", "ch3", "ch5")
    assert "{d:" + who.date.isoformat() + "}" not in text
    system, messages = narrative.build_messages(payload, PACK)
    assert system == chapters.SYSTEM and "_pairs" not in messages[0]["content"]


def test_chapter_periods_cover_the_right_spans():
    bf = chapters.book_facts(RONALD, RD)
    ch2, _ = narrative.build_request("ch2", bf, "si")
    assert [p["lord"] for p in ch2["past_periods"]] == ["{p:Ra}", "{p:Gu}"] and ch2["past_periods"][0]["start"] == "birth"
    ch3, _ = narrative.build_request("ch3", bf, "si")
    assert ch3["current"]["antar"]["lord"] == "{p:Sy}" and len(ch3["pratyantars_in_current_antar"]) == 9
    assert sum(p["current"] for p in ch3["pratyantars_in_current_antar"]) == 1
    ch4, _ = narrative.build_request("ch4", bf, "si")
    lords = [p["lord"] for p in ch4["future_periods"]]
    assert lords[:4] == ["{p:Ch}", "{p:Ku}", "{p:Ra}", "{p:Gu}"] and "{p:Bu}" in lords and lords[-1] == "{p:Sk}"
    assert ch4["future_periods"][-1]["end"] == "age 80"


# ---------------------------------------------------------------- validation
@pytest.fixture
def req():
    payload, _ = narrative.build_request("ch1", chapters.book_facts(KAVINDA, RD), "si")
    return payload


def _good(req):
    return fake_chapter("", [{"content": json.dumps({"request": req})}], {})


def test_good_chapter_passes(req):
    assert narrative.validate(_good(req), req, PACK) == []


@pytest.mark.parametrize("bad,needle", [
    ("{p:Ku} {s:Tula} රාශියේ සිටීම ඔබේ රැකියාවට බලපායි.", "does not match the chart"),
    ("{p:Ku} {h:6} භාවයේ සිටීම ඔබේ මුදලට බලපායි.", "does not match the chart"),
    ("ඔබේ ලකුණු 34ක් වේ.", "without a tag"),
    ("කුජ ඔබේ රැකියාවට බලපායි.", "without a tag"),
    ("- ලැයිස්තුවක්", "list formatting"),
    ("{d:2030-01-01} ඔබට වැදගත්ය.", "not in the fact list"),
    ("Gemini මෙය ලිවීය.", "provider"),
])
def test_bad_chapters_are_caught(req, bad, needle):
    problems = narrative.validate(_good(req) + "\n\n" + bad, req, PACK)
    assert any(needle in p for p in problems), problems


def test_correct_pairings_are_not_flagged(req):
    ok = ("{p:Ku} {s:Simh} රාශියේ {h:8} භාවයේ සිටීම ඔබට ශක්තියකි. {p:Ku} {h:4} හා {h:11} භාවයන්ට අධිපති වීම ඔබේ "
          "ලාභයට බලපායි. {p:Sa} {s:Maka} ලග්නයේ අධිපති වීම ඔබට ස්ථාවරත්වයකි.")
    assert not [p for p in narrative.validate(_good(req) + "\n\n" + ok, req, PACK) if "match the chart" in p]


def test_short_chapter_is_caught(req):
    assert any("Too short" in p for p in narrative.validate("{s:Maka} {p:Ch} {p:Sa}", req, PACK))


def test_houses_render_as_ordinal_words():
    assert narrative.render_tags("{p:Ku} {h:8} භාවයේ, {d:2027-03-21}", PACK) == "කුජ අටවැනි භාවයේ, 2027 මාර්තු 21"


def test_to_blocks():
    assert chapters.to_blocks("### අ\nපළමු\n\nදෙවැනි") == [{"h": "අ"}, {"p": "පළමු"}, {"p": "දෙවැනි"}]


# ---------------------------------------------------------------- the dashboard flow, end to end
def test_full_book_for_a_new_client(monkeypatch, tmp_path):
    from fastapi.testclient import TestClient
    from app import main
    monkeypatch.setattr(narrative, "_call_gemini", fake_chapter)
    monkeypatch.setattr(main, "REPORTS", tmp_path)
    c = TestClient(main.app)
    body = {"name": RONALD.name, "dob": "1985-08-30", "tob": "06:55", "city": "Colombo", "country": "Sri Lanka",
            "lat": RONALD.lat, "lon": RONALD.lon, "tz": "Asia/Colombo", "report_date": "2026-12-14", "language": "si"}
    titles = [t["title"] for t in c.post("/api/chapters/titles", json=body).json()]
    assert len(titles) == 5
    cid = None
    for ch in chapters.CHAPTER_IDS:
        r = c.post(f"/api/sections/{ch}/write", json=dict(body, client_id=cid) if cid else body)
        assert r.status_code == 200, r.text
        j = r.json()
        assert j["status"] == "ok", j["problems"]
        assert "_pairs" not in json.dumps(j["facts_sent"]) and j["title"] in titles
        cid = j["client_id"]
        # a partly approved book is reported as incomplete
        if ch == "ch1":
            c.post(f"/api/sections/{ch}/approve", json={"client_id": cid, "language": "si", "text": j["text"]})
            part = c.post("/api/report", json=dict(body, client_id=cid)).json()
            assert not part["ok"] and any(x["check"] == "All five chapters approved" and not x["ok"] for x in part["preflight"])
        else:
            c.post(f"/api/sections/{ch}/approve", json={"client_id": cid, "language": "si", "text": j["text"]})
    rep = c.post("/api/report", json=dict(body, client_id=cid)).json()
    bad = [x for x in rep["preflight"] if not x["ok"]]
    assert rep["ok"], bad
    import pymupdf
    doc = pymupdf.open(str(tmp_path / rep["filename"]))
    toc = [t[1] for t in doc.get_toc()]
    assert toc[3:] == titles
    assert doc.metadata["title"].endswith("ජන්ම පත්‍රය සහ ජීවිත පොත")
    starts = book.chapter_pages(doc, after=5)
    assert len(starts) == 5 and starts[0] == 6           # Ronald's data pages: 5 (his dasha tables fit on 3)
