"""HTML -> PDF with a Chromium-based browser, plus preflight checks on the result."""
from __future__ import annotations

import asyncio
import os
import re
import sys
from pathlib import Path

from playwright.async_api import async_playwright

CHANNELS = ["msedge", "chrome", None] if sys.platform == "win32" else ["chrome", "msedge", None]


# Runs in the page before printing. Finds text lines that overlap each other, text that is cut off at the
# page edge, and text that runs into the page footer. Chart labels (inside <svg>) are placed by
# report.plan_house and checked there.
LAYOUT_JS = r"""() => {
  const issues = [];
  const pages = [...document.querySelectorAll('section.page')];
  pages.forEach((pg, pi) => {
    const pr = pg.getBoundingClientRect();
    const foot = pg.querySelector('.foot');
    const fr = foot ? foot.getBoundingClientRect() : null;
    const rects = [];
    const w = document.createTreeWalker(pg, NodeFilter.SHOW_TEXT);
    while (w.nextNode()) {
      const n = w.currentNode, t = n.textContent.trim();
      if (!t || n.parentElement.closest('svg, script, style')) continue;
      const cs = getComputedStyle(n.parentElement);
      if (cs.visibility === 'hidden' || cs.display === 'none') continue;
      const r = document.createRange(); r.selectNodeContents(n);
      for (const x of r.getClientRects()) {
        if (x.width < 0.5 || x.height < 0.5) continue;
        const pad = x.height * 0.2;      // content box is taller than the ink; compare the middle 60 %
        rects.push({x0: x.left, x1: x.right, y0: x.top + pad, y1: x.bottom - pad, yb: x.bottom,
                    t: t.slice(0, 50), foot: !!n.parentElement.closest('.foot')});
      }
    }
    for (const r of rects) {
      if (r.yb > pr.bottom + 0.5 || r.x1 > pr.right + 0.5 || r.x0 < pr.left - 0.5)
        issues.push(`page ${pi + 1}: text cut off at the page edge: "${r.t}"`);
      else if (fr && !r.foot && r.y1 > fr.top + 0.5)
        issues.push(`page ${pi + 1}: text runs into the footer: "${r.t}"`);
    }
    for (let i = 0; i < rects.length; i++) for (let j = i + 1; j < rects.length; j++) {
      const a = rects[i], b = rects[j];
      const ow = Math.min(a.x1, b.x1) - Math.max(a.x0, b.x0), oh = Math.min(a.y1, b.y1) - Math.max(a.y0, b.y0);
      if (ow > 1 && oh > 0.5) issues.push(`page ${pi + 1}: "${a.t}" overlaps "${b.t}"`);
    }
  });
  return [...new Set(issues)];
}"""


async def _render(html: str, out: Path, layout: list | None = None, outline: bool = False) -> str:
    async with async_playwright() as p:
        last = None
        for ch in CHANNELS:
            try:
                browser = await (p.chromium.launch(channel=ch) if ch else p.chromium.launch())
            except Exception as e:  # browser not installed: try the next one
                last = e
                continue
            try:
                page = await browser.new_page()
                await page.set_content(html, wait_until="load")
                await page.evaluate("document.fonts.ready")
                await page.emulate_media(media="print")
                await page.evaluate("window.fitNames && window.fitNames()")
                if layout is not None:
                    layout.extend(await page.evaluate(LAYOUT_JS))
                await page.pdf(path=str(out), format="A4", print_background=True, prefer_css_page_size=True,
                               margin={"top": "0", "right": "0", "bottom": "0", "left": "0"},
                               outline=outline, tagged=outline)
                return ch or "chromium"
            finally:
                await browser.close()
        raise RuntimeError("No Chromium browser found. Install Microsoft Edge or Google Chrome, "
                           "or run: python -m playwright install chromium") from last


def render_pdf(html: str, out: Path, title: str | None = None, author: str | None = None,
               layout: list | None = None) -> str:
    engine = asyncio.run(_render(html, out, layout))
    white_label(out, title=title, author=author)
    return engine


# White-labeling: client documents name only the astrologer. Chromium writes its own
# Creator ("HeadlessChrome/…") and Producer ("Skia/PDF …"); these are replaced.
PROVIDER_WORDS = re.compile(r"\b(AI|A\.I\.|Gemini|Google|Claude|Anthropic|OpenAI|ChatGPT|GPT|LLM|"
                            r"language model|artificial intelligence|Chrome|Chromium|HeadlessChrome|Skia)\b"
                            r"|කෘත්‍රිම\s*බුද්ධි", re.IGNORECASE)


def white_label(pdf_path: Path, title: str | None = None, author: str | None = None) -> None:
    """Rewrites the PDF's document info and drops XMP metadata. Full rewrite (not incremental),
    so the browser's original metadata strings do not survive in the file."""
    import pymupdf

    doc = pymupdf.open(str(pdf_path))
    old = doc.metadata or {}
    doc.set_metadata({"title": title if title is not None else (old.get("title") or ""),
                      "author": author or "", "subject": "", "keywords": "",
                      "creator": author or "", "producer": author or "",
                      "creationDate": old.get("creationDate") or "", "modDate": old.get("modDate") or ""})
    doc.del_xml_metadata()
    tmp = pdf_path.with_suffix(".tmp.pdf")
    doc.save(str(tmp), garbage=3, deflate=True)
    doc.close()
    os.replace(tmp, pdf_path)


def invisible_text(doc, dpi: int = 110) -> list[tuple[int, str]]:
    """Text runs that are in the PDF's text layer but have no ink where they sit: for example parts of
    a heading that the browser wrote, clipped, onto the previous page. Copy/paste and text extraction
    would pick these up as stray characters."""
    import pymupdf
    found = []
    k = dpi / 72
    for i, page in enumerate(doc):
        pix = page.get_pixmap(dpi=dpi, colorspace=pymupdf.csGRAY)
        data, stride = pix.samples, pix.stride
        for blk in page.get_text("dict")["blocks"]:
            for line in blk.get("lines", []):
                for span in line["spans"]:
                    text = span["text"].strip()
                    if not any(ch.isalnum() or "\u0d80" <= ch <= "\u0dff" for ch in text):
                        continue                      # punctuation-only runs (a lone dash) are legitimately thin
                    x0, y0, x1, y1 = (int(v * k) for v in span["bbox"])
                    x0, x1 = max(x0, 0), min(x1 + 1, pix.w)
                    rows = range(max(y0, 0), min(y1 + 1, pix.h))
                    inked = sum(1 for r in rows if x1 > x0 and min(data[r * stride + x0:r * stride + x1]) < 200)
                    if not rows or inked < 0.25 * len(rows):   # mostly clipped away: stray text in the text layer
                        found.append((i + 1, text[:30]))
    return found


def preflight(pdf_path: Path, expect_texts: list[str], expect_pages: int, at_least: bool = False,
              layout: list | None = None) -> list[dict]:
    """Checks run on the finished PDF. Each result: {check, ok, detail}."""
    import pymupdf

    doc = pymupdf.open(str(pdf_path))
    res = []
    ok = doc.page_count >= expect_pages if at_least else doc.page_count == expect_pages
    res.append({"check": "Page count", "ok": ok,
                "detail": f"{doc.page_count} pages (expected {'at least ' if at_least else ''}{expect_pages})"})
    fonts, unembedded = set(), set()
    for page in doc:
        for f in page.get_fonts(full=True):
            name, ext = f[3], f[1]
            fonts.add(name)
            if ext in ("", "n/a"):
                unembedded.add(name)
    res.append({"check": "All fonts embedded", "ok": not unembedded,
                "detail": ", ".join(sorted(unembedded)) or f"{len(fonts)} font subsets embedded"})
    allowed = ("NSinhala", "NSerifSi", "NLatin", "Noto")
    other = [f for f in fonts if not any(a.lower() in f.lower() for a in allowed)]
    res.append({"check": "Only Noto fonts used", "ok": not other, "detail": ", ".join(other) or "OK"})
    text = "".join(p.get_text() for p in doc)
    res.append({"check": "No missing-glyph characters", "ok": "�" not in text,
                "detail": "none found" if "�" not in text else "replacement character found"})
    hidden = invisible_text(doc)
    res.append({"check": "No hidden text in the text layer", "ok": not hidden,
                "detail": "; ".join(f"p{p} '{t}'" for p, t in hidden[:6]) or "every text run has ink on the page"})
    meta = {k: v for k, v in (doc.metadata or {}).items() if isinstance(v, str)}
    found = sorted({m.group(0) for m in PROVIDER_WORDS.finditer(text)})
    res.append({"check": "No provider names in text", "ok": not found, "detail": ", ".join(found) or "none found"})
    found_meta = sorted({f"{k}: {m.group(0)}" for k, v in meta.items() for m in PROVIDER_WORDS.finditer(v)})
    xmp = doc.get_xml_metadata() or ""
    found_meta += sorted({f"XMP: {m.group(0)}" for m in PROVIDER_WORDS.finditer(xmp)})
    res.append({"check": "No provider names in PDF metadata", "ok": not found_meta,
                "detail": ", ".join(found_meta) or "none found"})
    if layout is not None:
        res.append({"check": "No overlapping or cut-off text", "ok": not layout,
                    "detail": "; ".join(layout[:6]) + (f" (+{len(layout) - 6} more)" if len(layout) > 6 else "")
                    if layout else "every text line measured on every page"})
    for t in expect_texts:
        res.append({"check": f"Contains “{t}”", "ok": t in text, "detail": "found" if t in text else "missing"})
    doc.close()
    return res
