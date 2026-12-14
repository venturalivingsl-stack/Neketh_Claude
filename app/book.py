"""One command, one book: the six data pages followed by the client's narrative chapters.

    python -m app.book clients/1981-11-05_kavinda.json            (writes to app/data/reports/)
    python -m app.book clients/1981-11-05_kavinda.json --out D:/x.pdf

The client file holds the birth details, the report date, the chapters and a list of the chart
facts the chapters rely on. Before anything is rendered, every listed fact and every date in the
text is checked against the engine, so a chapter can never contradict the data pages.
"""
from __future__ import annotations

import argparse
import asyncio
import datetime as dt
import json
import re
import sys
import unicodedata
from pathlib import Path
from zoneinfo import ZoneInfo

from . import astro, narrative, pdf, report

APP = Path(__file__).resolve().parent
REPORTS = APP / "data" / "reports"
FONTS = APP / "assets" / "fonts"

CHAPTER_TITLES = [
    "පෞරුෂය, ජීවන පදනම සහ ග්‍රහ බල තුලනය",
    "අතීත ජීවන ගමන්මග සමාලෝචනය (1981 – 2024)",
    "වර්තමාන කාලසීමාව – ශනි මහදශාවේ ශනි අන්තර්දශාව (2024-03-17 සිට 2027-03-21 දක්වා)",
    "අනාගත දැක්ම සහ දශා විග්‍රහය (2027 – අවුරුදු 80 දක්වා)",
    "වර්තමාන කාලයට ගැළපෙන ශාන්තිකර්ම සහ ජීවන පිළිවෙත්",
]
MONTHS_SI = narrative.lang("si")["months"]
DATE_SI = re.compile(r"(\d{4})\s+(" + "|".join(map(re.escape, MONTHS_SI)) + r")\s+(\d{1,2})(?!\d)")
DATE_ISO = re.compile(r"(\d{4})-(\d{2})-(\d{2})")


class BookError(Exception):
    pass


# ---------------------------------------------------------------- loading
def load(path: Path) -> dict:
    book = json.loads(Path(path).read_text(encoding="utf-8"))
    if book.get("schema") != "book/1":
        raise BookError(f"{path}: not a book/1 file")
    return book


def birth(book: dict) -> astro.BirthData:
    c = book["client"]
    h, m = map(int, c["time"].split(":"))
    return astro.BirthData(c["name"], dt.date.fromisoformat(c["date"]), dt.time(h, m), c["tz"],
                           lat=float(c["lat"]), lon=float(c["lon"]), city=c.get("city", ""),
                           country=c.get("country", ""))


def report_datetime(book: dict) -> dt.datetime:
    d = dt.date.fromisoformat(book["report_date"])
    return dt.datetime(d.year, d.month, d.day, 12, tzinfo=ZoneInfo(book["client"]["tz"]))


# ---------------------------------------------------------------- fact checks
def _dasha_index(c: astro.Chart, tz) -> dict[tuple, tuple[str, str]]:
    out = {}

    def walk(nodes):
        for n in nodes:
            out[tuple(n.lords)] = (astro.jd_to_local(n.start_jd, tz).date().isoformat(),
                                   astro.jd_to_local(n.end_jd, tz).date().isoformat())
            walk(n.children)
    walk(astro.dasha_chain(c, 80, 3))
    return out


def verify_facts(b: astro.BirthData, rd: dt.datetime, facts: list[dict]) -> tuple[list[str], set[str]]:
    """Checks each cited fact against the engine. Returns (problems, dates the text may use)."""
    c = astro.compute(b)
    tz = ZoneInfo(b.tz) if hasattr(b, "tz") and isinstance(b.tz, str) else b.local_dt().tzinfo
    rows = {r["key"]: r for r in astro.planet_table(c)}
    lag = rows["Lg"]["sign"]
    house = lambda s: (s - lag) % 12 + 1  # noqa: E731
    lords = {x["key"]: x["lords"] for x in astro.lordships(c)}
    d9 = astro.varga_signs(c, "D9")
    av = astro.ashtakavarga(c)
    tr = astro.transit(c, rd.astimezone(dt.timezone.utc))
    dashas = _dasha_index(c, tz)
    age80 = dt.date(b.date.year + 80, b.date.month, b.date.day).isoformat()
    allowed = {b.date.isoformat(), age80, rd.date().isoformat()}
    problems = []

    def bad(f, msg):
        problems.append(f"{json.dumps(f, ensure_ascii=False)}: {msg}")

    for f in facts:
        k = f["kind"]
        if k == "lagna":
            if astro.SIGN_EN[lag] != f["sign"]:
                bad(f, f"lagna is {astro.SIGN_EN[lag]}")
        elif k == "planet":
            r = rows[f["key"]]
            checks = {"sign": astro.SIGN_EN[r["sign"]], "house": house(r["sign"]), "nak": r["nak_en"],
                      "pada": r["pada"], "dignity": r["dignity"]}
            for field, actual in checks.items():
                if field in f and f[field] != actual:
                    bad(f, f"{field} is {actual}")
        elif k == "lords":
            if sorted(lords.get(f["key"], [])) != sorted(f["houses"]):
                bad(f, f"lords {lords.get(f['key'])}")
        elif k == "varga":
            if f["chart"] != "D9":
                bad(f, "only D9 is checked")
            elif astro.SIGN_EN[d9[f["key"]]] != f["sign"]:
                bad(f, f"D9 sign is {astro.SIGN_EN[d9[f['key']]]}")
        elif k == "vargottama":
            actual = sorted(p for p in astro.PLANETS if p in d9 and d9[p] == rows[p]["sign"])
            if sorted(f["keys"]) != actual:
                bad(f, f"vargottama planets are {actual}")
        elif k == "sav":
            pts = av["sav"][(lag + f["house"] - 1) % 12]
            if pts != f["points"]:
                bad(f, f"SAV is {pts}")
        elif k == "bav":
            pts = av["rows"][f["key"]][(lag + f["house"] - 1) % 12]
            if pts != f["points"]:
                bad(f, f"BAV is {pts}")
        elif k == "transit":
            h = house(tr[f["key"]])
            if h != f["house"]:
                bad(f, f"transit house on {rd.date()} is {h}")
        elif k == "dasha":
            got = dashas.get(tuple(f["lords"]))
            if got is None:
                bad(f, "no such period")
                continue
            for i, field in enumerate(("start", "end")):
                if field in f:
                    if f[field] != got[i]:
                        bad(f, f"{field} is {got[i]}")
                    allowed.add(f[field])
        elif k == "age80":
            if f["date"] != age80:
                bad(f, f"80th birthday is {age80}")
        else:
            bad(f, "unknown kind")
    return problems, allowed


def chapter_text(ch: dict) -> str:
    parts = [ch["title"]] + [blk.get("h") or blk.get("p") or "" for blk in ch["blocks"]]
    return "\n".join(parts)


def check_text(book: dict, allowed_dates: set[str], expected_titles: list[str] | None = None) -> list[str]:
    """Dates, years, titles, provider wording and certainty wording in the chapters."""
    problems = []
    titles = [ch["title"] for ch in book["chapters"]]
    if titles != (expected_titles or CHAPTER_TITLES):
        problems.append("Chapter titles or order differ from the specification")
    allowed_years = {d[:4] for d in allowed_dates}
    certainty = narrative.lang("si")["certainty_words"]
    for n, ch in enumerate(book["chapters"], 1):
        text = chapter_text(ch)
        for y, mo, d in DATE_SI.findall(text):
            iso = f"{y}-{MONTHS_SI.index(mo) + 1:02d}-{int(d):02d}"
            if iso not in allowed_dates:
                problems.append(f"Chapter {n}: date {y} {mo} {d} is not a checked date")
        for y, mo, d in DATE_ISO.findall(text):
            if f"{y}-{mo}-{d}" not in allowed_dates:
                problems.append(f"Chapter {n}: date {y}-{mo}-{d} is not a checked date")
        for y in re.findall(r"(?<!\d)(19\d\d|20\d\d)(?!\d)", text):
            if y not in allowed_years:
                problems.append(f"Chapter {n}: year {y} is not a checked year")
        for w in narrative.provider_words(text):
            problems.append(f"Chapter {n}: mentions '{w}'")
        for w in certainty:
            if w in text:
                problems.append(f"Chapter {n}: certainty wording '{w}'")
    for w in narrative.provider_words(book.get("title", "")):
        problems.append(f"Title mentions '{w}'")
    return problems


# ---------------------------------------------------------------- font coverage
def _cmap(filename: str) -> set[int]:
    """Code points the embedded font can draw (from coverage.json, generated from the woff2 cmaps)."""
    ranges = json.loads((FONTS / "coverage.json").read_text(encoding="utf-8"))[filename]
    return {c for a, z in ranges for c in range(a, z + 1)}


def font_coverage(text: str) -> list[str]:
    """Characters that neither embedded Sinhala font nor the Latin font can draw."""
    covered = (_cmap("noto-sans-sinhala-sinhala-400-normal.woff2") | _cmap("noto-sans-latin-400-normal.woff2"))
    serif = _cmap("noto-serif-sinhala-sinhala-700-normal.woff2") | _cmap("noto-sans-latin-700-normal.woff2")
    missing = sorted({ch for ch in text if not ch.isspace() and ord(ch) not in covered})
    missing += sorted({ch for ch in text if not ch.isspace() and ord(ch) not in serif and ch in "".join(CHAPTER_TITLES)})
    return [f"U+{ord(ch):04X} {unicodedata.name(ch, '?')}" for ch in sorted(set(missing))]


# ---------------------------------------------------------------- build
def build(path: Path, out: Path | None = None, settings: dict | None = None) -> dict:
    book = load(path)
    b = birth(book)
    rd = report_datetime(book)
    from . import chapters
    expected = [chapters.titles(chapters.book_facts(b, rd), "si")[c] for c in chapters.CHAPTER_IDS]
    problems, allowed = verify_facts(b, rd, book["facts_cited"])
    problems += check_text(book, allowed, expected)
    all_text = "\n".join(chapter_text(ch) for ch in book["chapters"]) + "\n" + book["title"]
    missing = font_coverage(all_text)
    if missing:
        problems.append("Characters not in the embedded fonts: " + ", ".join(missing))
    if problems:
        raise BookError("The book was not built:\n- " + "\n- ".join(problems))

    if settings is None:
        from .main import load_settings
        settings = load_settings()
    sections = [{"title": ch["title"], "blocks": ch["blocks"]} for ch in book["chapters"]]
    html, meta = report.render(b, rd, settings, sections=sections)
    html = html.replace(f"<title>{b.name} – ජන්ම පත්‍රය</title>", f"<title>{b.name} – {book['title']}</title>")
    if out is None:
        REPORTS.mkdir(parents=True, exist_ok=True)
        out = REPORTS / f"{b.date.isoformat()}_{Path(path).stem}_book.pdf"
    layout: list[str] = []
    engine = asyncio.run(pdf._render(html, Path(out), layout, outline=True))
    title = f"{b.name} – {book['title']}"
    clean_outline(Path(out), meta["expected_pages"], expected)
    pdf.white_label(Path(out), title=title, author=(settings.get("author") or "").strip())

    checks = pdf.preflight(Path(out), [b.name], expect_pages=meta["expected_pages"] + len(sections),
                           at_least=True, layout=layout)
    checks += chapter_checks(Path(out), meta["expected_pages"], expected)
    checks.append({"check": "Chart facts and dates in the chapters match the engine", "ok": True,
                   "detail": f"{len(book['facts_cited'])} facts and every date checked"})
    checks.append({"check": "All chapter characters covered by the embedded Noto fonts", "ok": True,
                   "detail": f"{len(set(all_text))} distinct characters"})
    ok = all(c["ok"] for c in checks)
    return {"ok": ok, "path": str(out), "engine": engine, "title": title, "checks": checks}


def chapter_pages(doc, after: int = 0) -> list[int]:
    """Pages (1-based) where a chapter title is printed: chapter titles are the only text set in
    Noto Serif Sinhala at 15 pt. Read from the drawn text, not from the browser's bookmarks, whose
    page numbers can point at the page before."""
    pages = []
    for i, page in enumerate(doc):
        if i + 1 <= after:
            continue
        for blk in page.get_text("dict")["blocks"]:
            for line in blk.get("lines", []):
                for span in line["spans"]:
                    if "Serif" in span["font"] and span["size"] >= 14 and span["text"].strip():
                        if i + 1 not in pages:
                            pages.append(i + 1)
    return pages


def clean_outline(path: Path, data_pages: int, titles: list[str] | None = None) -> None:
    """One clean bookmark per part of the book: the data pages, then each chapter on the page where
    its title is printed. (The browser's own bookmarks repeat each heading's text.)"""
    import pymupdf
    doc = pymupdf.open(str(path))
    starts = chapter_pages(doc, after=data_pages)
    toc = [[1, "ජන්ම පත්‍රය", 1], [1, "ග්‍රහ සටහන", 2], [1, "විංශෝත්තරී දශා වගුව", 3]]
    toc += [[1, t, p] for t, p in zip(titles or CHAPTER_TITLES, starts)]
    doc.set_toc(toc)
    tmp = path.with_suffix(".toc.pdf")
    doc.save(str(tmp), garbage=3, deflate=True)
    doc.close()
    tmp.replace(path)


def chapter_checks(path: Path, data_pages: int, titles: list[str] | None = None) -> list[dict]:
    """Chapter order and placement, read from the printed titles and the bookmarks."""
    import pymupdf
    doc = pymupdf.open(str(path))
    titles = titles or CHAPTER_TITLES
    starts = chapter_pages(doc, after=data_pages)
    toc = [(t[1], t[2]) for t in doc.get_toc() if t[1] in titles]
    meta = doc.metadata or {}
    n = doc.page_count
    doc.close()
    order_ok = [t for t, _ in toc] == titles and [p for _, p in toc] == starts
    pages_ok = len(starts) == len(titles) and all(p > data_pages for p in starts) and starts == sorted(starts)
    return [
        {"check": f"{len(titles)} chapter(s) present, in order", "ok": order_ok,
         "detail": " → ".join(f"p{p}" for p in starts) if starts else "no chapter titles found"},
        {"check": f"Chapters follow the {data_pages} data pages", "ok": pages_ok,
         "detail": f"chapters start on page {starts[0]} of {n}" if starts else "–"},
        {"check": "Book title in PDF metadata", "ok": bool(meta.get("title")) and "ජීවිත පොත" in meta.get("title", ""),
         "detail": meta.get("title", "")},
    ]


def main(argv=None) -> int:
    ap = argparse.ArgumentParser(description="Build the client book: data pages followed by the chapters.")
    ap.add_argument("client", type=Path, help="client book file (JSON)")
    ap.add_argument("--out", type=Path, help="output PDF path")
    a = ap.parse_args(argv)
    try:
        res = build(a.client, a.out)
    except BookError as e:
        print(e, file=sys.stderr)
        return 2
    for c in res["checks"]:
        print(("PASS " if c["ok"] else "FAIL ") + c["check"] + " – " + str(c["detail"]))
    print(("Book ready: " if res["ok"] else "Book has problems: ") + res["path"])
    return 0 if res["ok"] else 1


if __name__ == "__main__":
    sys.exit(main())
