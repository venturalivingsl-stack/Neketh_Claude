"""Chart label geometry, the page layout check, and the client book's fact checks."""
import asyncio
import copy
import datetime as dt
import json
import math
import random
import sys
from pathlib import Path

import pytest

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
from app import astro, book, pdf, report  # noqa: E402

CLIENT = Path(__file__).resolve().parents[1] / "clients" / "1981-11-05_kavinda.json"
RETRO = '<tspan class="sup" dy="-0.45em" font-size="55%">ව</tspan>'


# ---------------------------------------------------------------- chart labels
def _inside(poly, x, y, margin):
    for nx, ny, c in report._edges(poly):
        if nx * x + ny * y + c < margin - 1e-6:
            return False
    return True


@pytest.mark.parametrize("house", range(1, 13))
def test_labels_stay_inside_their_house_and_clear_of_the_sign_name(house):
    rnd = random.Random(house)
    S, fs0 = 180.0, 180 * 0.074
    poly = [(x * S, y * S) for x, y in report.HOUSE_POLY[house]]
    px, py, lay, sx, sy = report.ANCHORS[house]
    for n in (1, 2, 3, 4, 6):
        for _ in range(4):
            items = [(k + (RETRO if rnd.random() < 0.3 else ""), "") for k in rnd.sample(list(report.PLANET_INK), n)]
            sign = rnd.choice(list(report.SIGN_SI))
            fsg = S * 0.047
            avoid = report.sign_label_box(house, sign, sx * S, sy * S if house in (3, 5, 9, 11) else sy * S + fsg * 0.35, fsg)
            fs, placed, _ = report.plan_house(house, items, fs0, S, avoid)
            assert len(placed) == n
            boxes = [p[4] for p in placed]
            for x0, y0, x1, y1 in boxes:
                for cx, cy in ((x0, y0), (x1, y0), (x0, y1), (x1, y1)):
                    assert _inside(poly, cx, cy, S * 0.004), (house, n, fs)
                assert not (x0 < avoid[2] and x1 > avoid[0] and y0 < avoid[3] and y1 > avoid[1])
            for i in range(n):
                for j in range(i + 1, n):
                    a, b = boxes[i], boxes[j]
                    assert not (a[0] < b[2] and a[2] > b[0] and a[1] < b[3] and a[3] > b[1]), "labels overlap"
            if n <= 3 and house in (1, 4, 7, 10):
                assert fs == fs0, "the large houses keep full-size labels for up to three planets"


def test_kavinda_d9_ketu_no_longer_touches_the_sign_name():
    S, fs0 = 180.0, 180 * 0.074
    px, py, lay, sx, sy = report.ANCHORS[11]
    avoid = report.sign_label_box(11, "මකර", sx * S, sy * S, S * 0.047)
    _, placed, clear = report.plan_house(11, [("කේ", "")], fs0, S, avoid)
    x0, y0, x1, y1 = placed[0][4]
    assert x1 < avoid[0] and clear >= S * 0.016


# ---------------------------------------------------------------- page layout check
def test_layout_check_catches_collisions_and_clipping(tmp_path):
    b = astro.BirthData("Test", dt.date(1981, 11, 5), dt.time(11, 34), "Asia/Colombo", lat=6.0461, lon=80.2103,
                        city="Galle", country="Sri Lanka")
    rd = dt.datetime(2026, 12, 14, 12, tzinfo=dt.timezone(dt.timedelta(hours=5.5)))
    html, _ = report.render(b, rd, {})
    results = {}
    for name, css in {"clean": "", "header collides": ".card .ah{height:1mm;white-space:normal} .card .ah em{white-space:normal;width:6mm}",
                      "pushed off page": ".bot{margin-top:30mm}"}.items():
        lay = []
        asyncio.run(pdf._render(html.replace("</style>", css + "</style>", 1), tmp_path / "x.pdf", lay))
        results[name] = lay
    assert results["clean"] == []
    assert any("overlaps" in x for x in results["header collides"])
    assert any("footer" in x or "cut off" in x for x in results["pushed off page"])


def test_long_names_fit(tmp_path):
    rd = dt.datetime(2026, 12, 14, 12, tzinfo=dt.timezone(dt.timedelta(hours=5.5)))
    for name in ("වීරසූරිය ආරච්චිගේ දොන් ගාමිණී ලක්ෂ්මන් ප්‍රියන්ත කුමාරසිංහ ජයවර්ධන මහතා",
                 "Mudiyanselage Dissanayake Wickramasinghe Rajapaksha Abeykoon Senanayake Herath Bandara Tennakoon"):
        b = astro.BirthData(name, dt.date(1992, 9, 28), dt.time(14, 28), "Asia/Colombo", lat=6.0461, lon=80.2103,
                            city="Galle", country="Sri Lanka")
        html, _ = report.render(b, rd, {})
        lay = []
        asyncio.run(pdf._render(html, tmp_path / "n.pdf", lay))
        assert lay == [], lay


# ---------------------------------------------------------------- book checks
@pytest.fixture
def bk():
    return book.load(CLIENT)


def test_client_book_facts_all_match_engine(bk):
    problems, allowed = book.verify_facts(book.birth(bk), book.report_datetime(bk), bk["facts_cited"])
    assert problems == []
    assert book.check_text(bk, allowed) == []
    assert "2027-03-21" in allowed and "2061-11-05" in allowed


@pytest.mark.parametrize("fact,needle", [
    ({"kind": "planet", "key": "Ku", "house": 7}, "house is 8"),
    ({"kind": "planet", "key": "Sy", "dignity": "Exalt"}, "dignity is Debil"),
    ({"kind": "sav", "house": 9, "points": 34}, "SAV is 24"),
    ({"kind": "dasha", "lords": ["Sa", "Sa"], "end": "2027-03-20"}, "end is 2027-03-21"),
    ({"kind": "vargottama", "keys": ["Ku"]}, "vargottama planets are"),
    ({"kind": "transit", "key": "Sa", "house": 2}, "transit house"),
])
def test_wrong_fact_is_caught(bk, fact, needle):
    problems, _ = book.verify_facts(book.birth(bk), book.report_datetime(bk), [fact])
    assert problems and needle in problems[0]


def test_unchecked_date_provider_word_and_title_order_are_caught(bk):
    _, allowed = book.verify_facts(book.birth(bk), book.report_datetime(bk), bk["facts_cited"])
    b2 = copy.deepcopy(bk)
    b2["chapters"][2]["blocks"].append({"p": "2027 මාර්තු 22 වනදා Gemini මෙය ලිවීය; එය නිසැකවම සිදුවේ. 2031"})
    problems = book.check_text(b2, allowed)
    assert any("2027 මාර්තු 22" in p for p in problems)
    assert any("Gemini" in p for p in problems)
    assert any("certainty" in p for p in problems)
    b3 = copy.deepcopy(bk)
    b3["chapters"][0], b3["chapters"][1] = b3["chapters"][1], b3["chapters"][0]
    assert any("order" in p for p in book.check_text(b3, allowed))


def test_font_coverage(bk):
    text = "\n".join(book.chapter_text(c) for c in bk["chapters"])
    assert book.font_coverage(text) == []
    assert book.font_coverage("☃") != []


def test_book_builds_end_to_end(tmp_path):
    res = book.build(CLIENT, tmp_path / "book.pdf", settings={})
    bad = [c for c in res["checks"] if not c["ok"]]
    assert res["ok"], bad
    import pymupdf
    doc = pymupdf.open(res["path"])
    toc = [t[1] for t in doc.get_toc()]
    assert toc[3:] == book.CHAPTER_TITLES
    assert doc.metadata["title"].endswith("ජන්ම පත්‍රය සහ ජීවිත පොත")
    assert doc.metadata["creator"] == "" and doc.metadata["producer"] == ""


# ---------------------------------------------------------------- circular chart
def _wheel_boxes(L):
    """Independent geometry: glyph boxes (axis-aligned) and degree-label quads for every planet."""
    out = []
    for p in L["planets"]:
        lab = report.PLANET_SI_ABBR[p["key"]]
        out.append(("g", p, report._glyph_box(lab, p["fs_pl"], p["disp"], p["r_glyph"], L["asc"])))
    return out


@pytest.mark.parametrize("seed", range(6))
def test_wheel_glyphs_stay_in_their_sign_and_apart(seed):
    rnd = random.Random(seed)
    for _ in range(40):
        b = astro.BirthData("x", dt.date(rnd.randint(1930, 2025), rnd.randint(1, 12), rnd.randint(1, 28)),
                            dt.time(rnd.randint(0, 23), rnd.randint(0, 59)), "Asia/Colombo", lat=6.9, lon=79.9)
        c = astro.compute(b)
        L = report.wheel_layout(c)
        boxes = _wheel_boxes(L)
        for kind, p, box in boxes:
            e0, e1 = report._box_angle_extent(box, L["asc"], p["disp"])
            assert p["sign"] * 30 <= e0 and e1 <= p["sign"] * 30 + 30, (p["key"], e0, e1)   # inside its own sign
            assert int(p["lon"] // 30) == p["sign"]
            r_out = max(math.hypot(x, y) for x in (box[0], box[2]) for y in (box[1], box[3]))
            assert r_out <= L["W"]["R1"] - L["tick"]                                          # clear of the tick and ring
            assert p["r_deg"] - report.DEG_INK_EM[0] * p["fs_deg"] / 2 >= L["W"]["R2"]       # degree inside the band
        for i in range(len(boxes)):
            for j in range(i + 1, len(boxes)):
                assert report._boxes_apart(boxes[i][2], boxes[j][2], 0), (boxes[i][1]["key"], boxes[j][1]["key"])


def test_wheel_handles_ten_bodies_in_one_sign():
    c = astro.compute(astro.BirthData("x", dt.date(1962, 2, 4), dt.time(19, 10), "Asia/Colombo", lat=6.9, lon=79.9))
    for s_ in range(12):
        cc = copy.copy(c)
        cc.lon = dict(c.lon)
        for i, k in enumerate(report.ORDER):
            cc.lon[k] = s_ * 30 + 1 + i * 2.8
        L = report.wheel_layout(cc)
        assert len(L["planets"]) == 10


def test_wheel_kavinda_full_size_outside_crowded_signs():
    c = astro.compute(astro.BirthData("K", dt.date(1981, 11, 5), dt.time(11, 34), "Asia/Colombo", lat=6.0461, lon=80.2103))
    L = report.wheel_layout(c)
    by = {p["key"]: p for p in L["planets"]}
    assert all(by[k]["sign"] == 6 for k in ("Sy", "Bu", "Gu"))          # Jupiter drawn inside Tula, not Kanya
    for k in ("Ku", "Sk", "Sa", "Ra"):
        assert by[k]["fs_pl"] == pytest.approx(0.052 * 260)


# ---------------------------------------------------------------- headings and text layer
def test_keep_dates_wraps_dates_without_changing_words():
    t = "වර්තමාන කාලසීමාව – ශනි (2024-03-17 සිට 2027-03-21 දක්වා) & 2027 මාර්තු 21"
    html = str(report.keep_dates(t))
    assert html.count('class="nobr"') == 3
    import re as _re
    assert _re.sub(r"<[^>]+>", "", html).replace("&amp;", "&") == t


def test_book_has_no_hidden_text_and_bookmarks_point_at_titles(tmp_path):
    res = book.build(CLIENT, tmp_path / "b.pdf", settings={})
    import pymupdf
    doc = pymupdf.open(res["path"])
    assert pdf.invisible_text(doc) == []
    starts = book.chapter_pages(doc, after=6)
    assert starts == [t[2] for t in doc.get_toc()[3:]]
    assert len(starts) == 5


def test_hidden_text_detector_finds_clipped_heading_fragments(tmp_path):
    """Without the heading padding, the browser writes clipped parts of each chapter title on the page before."""
    import pymupdf
    bk = book.load(CLIENT)
    b = book.birth(bk)
    html, _ = report.render(b, book.report_datetime(bk), {}, sections=[{"title": c["title"], "blocks": c["blocks"]}
                                                                       for c in bk["chapters"]])
    html = html.replace(".nsec h2{padding-top:0.15em;", ".nsec h2{padding-top:0;")
    asyncio.run(pdf._render(html, tmp_path / "x.pdf"))
    assert len(pdf.invisible_text(pymupdf.open(str(tmp_path / "x.pdf")))) > 0
