"""Builds the chart-sheet report (HTML) from the deterministic engine."""
from __future__ import annotations

import base64
import datetime as dt
import math
import re
from html import escape
from pathlib import Path

from jinja2 import Environment, FileSystemLoader, select_autoescape
from markupsafe import Markup, escape as _mescape

from . import astro
from .astro import PLANET_SI_ABBR, SIGN_SI

APP = Path(__file__).resolve().parent
ASSETS = APP / "assets"
env = Environment(loader=FileSystemLoader(APP / "templates"), autoescape=select_autoescape(["html", "j2"]))

_SI_MONTHS = "ජනවාරි|පෙබරවාරි|මාර්තු|අප්‍රේල්|මැයි|ජූනි|ජූලි|අගෝස්තු|සැප්තැම්බර්|ඔක්තෝබර්|නොවැම්බර්|දෙසැම්බර්"
_DATE_RE = re.compile(r"\d{4}-\d{2}-\d{2}|\d{4} (?:" + _SI_MONTHS + r")(?: \d{1,2})?")


def keep_dates(text: str) -> Markup:
    """Escapes text and wraps each date (2024-03-17, 2027 මාර්තු 21) so a line never breaks inside it.
    Only markup is added; the words are unchanged."""
    out, last = [], 0
    for m in _DATE_RE.finditer(text or ""):
        out.append(_mescape(text[last:m.start()]))
        out.append(Markup('<span class="nobr">') + _mescape(m.group(0)) + Markup("</span>"))
        last = m.end()
    out.append(_mescape((text or "")[last:]))
    return Markup("").join(out)


env.filters["keep_dates"] = keep_dates

COMBUST = {"Ch": 12, "Ku": 17, "Bu": 14, "Gu": 11, "Sk": 10, "Sa": 15}
COMBUST_RETRO = {"Bu": 12, "Sk": 8}
MIDNIGHT_HOURS = 3.0   # boundaries this close to midnight get a "±1 day" mark


# ---------------------------------------------------------------- formatting
def fmt_deg_coord(x: float, pos: str, neg: str, width: int) -> str:
    h = pos if x >= 0 else neg
    x = abs(x)
    d = int(x)
    m = int(round((x - d) * 60))
    if m == 60:
        d, m = d + 1, 0
    return f"{d:0{width}d}{h}{m:02d}'"


def fmt_offset(hours: float) -> str:
    sign = "+" if hours >= 0 else "-"
    t = int(round(abs(hours) * 3600))
    return f"UTC{sign}{t // 3600:02d}:{t % 3600 // 60:02d}"


def fmt_date(d: dt.datetime) -> str:
    return f"{d.strftime('%b')} {d.day}, {d.year}"


def near_midnight(d: dt.datetime) -> bool:
    h = d.hour + d.minute / 60
    return h < MIDNIGHT_HOURS or h > 24 - MIDNIGHT_HOURS


def is_combust(c: astro.Chart, p: str) -> bool:
    if p not in COMBUST:
        return False
    lim = COMBUST_RETRO.get(p, COMBUST[p]) if c.speed[p] < 0 else COMBUST[p]
    diff = abs((c.lon[p] - c.lon["Sy"] + 180) % 360 - 180)
    return diff < lim


# ---------------------------------------------------------------- SVG charts
# Anchors in unit-square coordinates: (planet x, y, layout, sign-label x, y)
ANCHORS = {
    1: (0.50, 0.215, "row", 0.50, 0.415), 2: (0.25, 0.105, "row", 0.25, 0.038),
    3: (0.115, 0.25, "col", 0.030, 0.25), 4: (0.215, 0.50, "row", 0.415, 0.50),
    5: (0.115, 0.75, "col", 0.030, 0.75), 6: (0.25, 0.895, "row", 0.25, 0.968),
    7: (0.50, 0.785, "row", 0.50, 0.585), 8: (0.75, 0.895, "row", 0.75, 0.968),
    9: (0.885, 0.75, "col", 0.970, 0.75), 10: (0.785, 0.50, "row", 0.585, 0.50),
    11: (0.885, 0.25, "col", 0.970, 0.25), 12: (0.75, 0.105, "row", 0.75, 0.038),
}


def diamond_chart(title: str, lagna_sign: int, placements: dict[int, list[tuple[str, str]]],
                  numbers: dict[int, str] | None = None, subtitle: str = "", size: float = 180) -> str:
    """placements: house -> list of (svg text, css class). numbers: house -> big number (SAV)."""
    S = size
    out = [f'<svg class="chart" viewBox="-1 -1 {S + 2} {S + 2}" xmlns="http://www.w3.org/2000/svg">',
           f'<rect x="0" y="0" width="{S}" height="{S}" class="frame"/>',
           f'<line x1="0" y1="0" x2="{S}" y2="{S}" class="ln"/>',
           f'<line x1="{S}" y1="0" x2="0" y2="{S}" class="ln"/>',
           f'<polygon points="{S/2},0 {S},{S/2} {S/2},{S} 0,{S/2}" class="ln" fill="none"/>']
    fs_sign = S * 0.047
    fs_pl = S * 0.074
    for house, (px, py, lay, sx, sy) in ANCHORS.items():
        sign = (lagna_sign + house - 1) % 12
        if house in (3, 5, 9, 11):   # side triangles: write the sign name along the outer edge
            rot = -90 if house in (3, 5) else 90
            out.append(f'<text x="{sx*S:.1f}" y="{sy*S:.1f}" class="sg" font-size="{fs_sign:.1f}" '
                       f'dominant-baseline="central" transform="rotate({rot} {sx*S:.1f} {sy*S:.1f})">'
                       f'{escape(SIGN_SI[sign])}</text>')
            avoid = sign_label_box(house, SIGN_SI[sign], sx * S, sy * S, fs_sign)
        else:
            out.append(f'<text x="{sx*S:.1f}" y="{sy*S + fs_sign*0.35:.1f}" class="sg" '
                       f'font-size="{fs_sign:.1f}">{escape(SIGN_SI[sign])}</text>')
            avoid = sign_label_box(house, SIGN_SI[sign], sx * S, sy * S + fs_sign * 0.35, fs_sign)
        if numbers is not None:
            out.append(f'<text x="{px*S:.1f}" y="{py*S + fs_pl*0.4:.1f}" class="num" '
                       f'font-size="{fs_pl*1.05:.1f}">{escape(numbers[house])}</text>')
            continue
        items = placements.get(house, [])
        if not items:
            continue
        _place_items(out, house, items, px * S, py * S, lay, fs_pl, S, avoid)
    out.append("</svg>")
    return (f'<figure class="cbox"><figcaption>{escape(title)}<span>{escape(subtitle)}</span>'
            f'</figcaption>{"".join(out)}</figure>')



# ---------------------------------------------------------------- label placement
# Each house is a convex polygon in the unit square (y down). Planet labels are placed so that
# their measured ink boxes stay inside the polygon with a margin and clear of the sign name.
HOUSE_POLY = {
    1: [(0.5, 0), (0.75, 0.25), (0.5, 0.5), (0.25, 0.25)],
    2: [(0, 0), (0.5, 0), (0.25, 0.25)],
    3: [(0, 0), (0.25, 0.25), (0, 0.5)],
    4: [(0, 0.5), (0.25, 0.25), (0.5, 0.5), (0.25, 0.75)],
    5: [(0, 0.5), (0.25, 0.75), (0, 1)],
    6: [(0, 1), (0.25, 0.75), (0.5, 1)],
    7: [(0.5, 1), (0.25, 0.75), (0.5, 0.5), (0.75, 0.75)],
    8: [(0.5, 1), (0.75, 0.75), (1, 1)],
    9: [(1, 1), (0.75, 0.75), (1, 0.5)],
    10: [(1, 0.5), (0.75, 0.75), (0.5, 0.5), (0.75, 0.25)],
    11: [(1, 0.5), (0.75, 0.25), (1, 0)],
    12: [(0.5, 0), (0.75, 0.25), (1, 0)],
}

# Ink extents in em, measured with HarfBuzz from the embedded Noto Sans Sinhala:
# label -> (advance, ink x-min, ink x-max, ink y-min, ink y-max); y measured up from the baseline.
PLANET_INK = {"ල": (0.900, 0.035, 0.872, -0.227, 0.612), "සි": (0.871, 0.028, 0.838, -0.011, 0.880),
              "කේ": (1.723, 0.033, 1.723, -0.011, 0.979), "ශ": (0.950, 0.033, 0.917, -0.014, 0.612),
              "ච": (0.862, 0.028, 0.829, -0.011, 0.836), "කු": (1.049, 0.022, 1.028, -0.236, 0.612),
              "ර": (0.724, 0.034, 0.712, -0.011, 0.810), "රා": (1.067, 0.034, 1.032, -0.011, 0.810),
              "ගු": (0.924, 0.033, 0.891, -0.236, 0.612), "බු": (0.910, 0.033, 0.872, -0.269, 0.836)}
SIGN_INK = {"මේෂ": (2.271, 0.957, -0.011), "වෘෂභ": (2.996, 0.836, -0.011), "මිථුන": (2.615, 0.957, -0.261),
            "කටක": (2.806, 0.836, -0.011), "සිංහ": (2.248, 0.876, -0.011), "කන්‍යා": (2.885, 0.612, -0.011),
            "තුලා": (2.143, 0.612, -0.225), "වෘශ්චික": (3.978, 0.973, -0.011), "ධනු": (1.815, 0.836, -0.261),
            "මකර": (2.559, 0.836, -0.011), "කුම්භ": (2.823, 0.957, -0.225), "මීන": (1.813, 0.957, -0.011)}
RETRO_SCALE, RETRO_RISE, RETRO_INK = 0.55, 0.45, (0.844, 0.836)   # small "ව": size, rise (em), advance/top
# kept for callers that measure label widths
GLYPH_EM = {k: v[0] for k, v in PLANET_INK.items()}
RETRO_EM = RETRO_INK[0] * RETRO_SCALE


def _w(txt: str) -> float:
    """Label advance width in em: the planet abbreviation plus, if retrograde, the small mark."""
    base = txt.split("<tspan")[0]
    return GLYPH_EM.get(base, 1.0) + (RETRO_EM if "<tspan" in txt else 0.0)


def _ink(txt: str) -> tuple[float, float, float, float]:
    """(advance, half-width of ink about the anchor, ink top above baseline, ink bottom below baseline) in em."""
    base = txt.split("<tspan")[0]
    adv, x0, x1, y0, y1 = PLANET_INK.get(base, (1.0, 0.03, 0.97, -0.27, 0.98))
    top, bot = y1, -y0
    if "<tspan" in txt:
        x1 = adv + RETRO_INK[0] * RETRO_SCALE - 0.02
        adv = adv + RETRO_INK[0] * RETRO_SCALE
        top = max(top, RETRO_RISE + RETRO_INK[1] * RETRO_SCALE)
    half = max(adv / 2 - x0, x1 - adv / 2)
    return adv, half, top, bot


def sign_label_box(house: int, sign_name: str, sx: float, sy: float, fs: float) -> tuple:
    """Ink box (x0, y0, x1, y1) of a house's sign name, in the same units as sx/sy/fs."""
    adv, top, bot = SIGN_INK.get(sign_name, (3.0, 0.97, -0.27))
    if house in (3, 5, 9, 11):      # rotated ±90° with dominant-baseline central: em box centred on (sx, sy)
        return (sx - 0.55 * fs, sy - adv * fs / 2, sx + 0.55 * fs, sy + adv * fs / 2)
    base = sy
    return (sx - adv * fs / 2, base - top * fs, sx + adv * fs / 2, base - bot * fs)


def _edges(poly):
    """Inward edge normals for a convex polygon: list of (nx, ny, c) with n·p + c >= 0 inside."""
    n = len(poly)
    cx, cy = sum(x for x, _ in poly) / n, sum(y for _, y in poly) / n
    out = []
    for i in range(n):
        (x1, y1), (x2, y2) = poly[i], poly[(i + 1) % n]
        nx, ny = y1 - y2, x2 - x1
        L = (nx * nx + ny * ny) ** 0.5
        nx, ny = nx / L, ny / L
        c = -(nx * x1 + ny * y1)
        if nx * cx + ny * cy + c < 0:
            nx, ny, c = -nx, -ny, -c
        out.append((nx, ny, c))
    return out


def _layouts(n: int):
    """Ways to split n labels into rows (row sizes), fewest rows first."""
    seen = []
    for rows in range(1, n + 1):
        base, extra = divmod(n, rows)
        sizes = tuple(base + (1 if i < extra else 0) for i in range(rows))
        if sizes not in seen:
            seen.append(sizes)
    return seen


def plan_house(house: int, items, fs0: float, S: float, avoid: tuple | None, margin: float | None = None,
               min_scale: float = 0.36):
    """Finds the largest font size and arrangement whose ink boxes fit the house.
    Returns (fs, [(txt, cls, x, baseline_y, (x0, y0, x1, y1))], clearance)."""
    poly = [(x * S, y * S) for x, y in HOUSE_POLY[house]]
    edges = _edges(poly)
    margin = S * 0.016 if margin is None else margin
    xs, ys = [p[0] for p in poly], [p[1] for p in poly]
    ax, ay = ANCHORS[house][0] * S, ANCHORS[house][1] * S
    inks = [_ink(t) for t, _ in items]
    fs = fs0
    while fs >= fs0 * min_scale:
        gap = 0.24 * fs
        best = None
        for sizes in _layouts(len(items)):
            # relative boxes for this arrangement, block centred on (0, 0)
            rows, k = [], 0
            for sz in sizes:
                rows.append(list(range(k, k + sz)))
                k += sz
            row_h = [max(inks[i][2] for i in r) * fs + max(inks[i][3] for i in r) * fs for r in rows]
            lead = 0.10 * fs
            total_h = sum(row_h) + lead * (len(rows) - 1)
            rel, y = [], -total_h / 2
            for r, h in zip(rows, row_h):
                top = max(inks[i][2] for i in r) * fs
                base_y = y + top
                widths = [inks[i][0] * fs for i in r]
                tw = sum(widths) + gap * (len(r) - 1)
                x = -tw / 2
                for i, w in zip(r, widths):
                    cx = x + w / 2
                    half = inks[i][1] * fs
                    rel.append((i, cx, base_y, (cx - half, base_y - inks[i][2] * fs,
                                                cx + half, base_y + inks[i][3] * fs)))
                    x += w + gap
                y += h + lead
            bx0, by0 = min(b[0] for *_, b in rel), min(b[1] for *_, b in rel)
            bx1, by1 = max(b[2] for *_, b in rel), max(b[3] for *_, b in rel)
            if bx1 - bx0 > max(xs) - min(xs) or by1 - by0 > max(ys) - min(ys):
                continue
            steps = 24
            for gi in range(steps + 1):
                px = min(xs) + (max(xs) - min(xs)) * gi / steps
                for gj in range(steps + 1):
                    py = min(ys) + (max(ys) - min(ys)) * gj / steps
                    clear = 1e9
                    ok = True
                    for _, _, _, (x0, y0, x1, y1) in rel:
                        for cx_, cy_ in ((px + x0, py + y0), (px + x1, py + y0), (px + x0, py + y1), (px + x1, py + y1)):
                            for nx, ny, c in edges:
                                d = nx * cx_ + ny * cy_ + c
                                if d < margin:
                                    ok = False
                                    break
                                clear = min(clear, d)
                            if not ok:
                                break
                        if not ok:
                            break
                        if avoid is not None:
                            a0, a1, a2, a3 = avoid
                            g = margin * 0.8
                            if px + x0 < a2 + g and px + x1 > a0 - g and py + y0 < a3 + g and py + y1 > a1 - g:
                                ok = False
                                break
                    if not ok:
                        continue
                    dist = ((px - ax) ** 2 + (py - ay) ** 2) ** 0.5
                    score = min(clear, S * 0.06) - 0.25 * dist - 0.02 * S * (len(sizes) - 1)
                    if best is None or score > best[0]:
                        best = (score, px, py, rel, clear)
        if best is not None:
            _, px, py, rel, clear = best
            placed = [(items[i][0], items[i][1], px + cx, py + by, (px + b0, py + b1, px + b2, py + b3))
                      for i, cx, by, (b0, b1, b2, b3) in rel]
            return fs, placed, clear
        fs *= 0.95
    if margin > S * 0.004:          # very crowded house: accept a thinner margin before giving up
        return plan_house(house, items, fs0, S, avoid, margin * 0.5, min_scale)
    raise ValueError(f"house {house}: {len(items)} labels do not fit")


def _place_items(out, house, items, ax, ay, lay, fs0, S, avoid=None):
    fs, placed, _ = plan_house(house, items, fs0, S, avoid)
    for txt, cls, x, y, _ in placed:
        out.append(f'<text x="{x:.1f}" y="{y:.1f}" class="pl {cls}" font-size="{fs:.1f}">{txt}</text>')


def _label(c: astro.Chart, key: str, marks: bool = True) -> tuple[str, str]:
    txt = escape(PLANET_SI_ABBR[key])
    cls = "lg" if key == "Lg" else ""
    if marks and key not in ("Lg", "Ra", "Ke") and c.speed[key] < 0:
        txt += '<tspan class="sup" dy="-0.45em" font-size="55%">ව</tspan>'
    return txt, cls


ORDER = ["Lg", "Sy", "Ch", "Ku", "Bu", "Gu", "Sk", "Sa", "Ra", "Ke"]


def placements_from_signs(c: astro.Chart, signs: dict, lagna_sign: int, include_lagna=True, marks=True):
    res: dict[int, list] = {}
    for k in ORDER:
        if k == "Lg" and not include_lagna:
            continue
        if k not in signs:
            continue
        house = (signs[k] - lagna_sign) % 12 + 1
        res.setdefault(house, []).append(_label(c, k, marks))
    return res


def _spread(lons: list[float], sep: float) -> list[float]:
    """Push apart display angles so labels never overlap; keeps order, minimal shifts."""
    disp = list(lons)
    for _ in range(200):
        moved = False
        order = sorted(range(len(disp)), key=lambda i: disp[i] % 360)
        for a, b in zip(order, order[1:] + order[:1]):
            gap = (disp[b] - disp[a]) % 360
            if gap < sep and len(disp) > 1:
                push = (sep - gap) / 2 + 0.01
                disp[a] -= push
                disp[b] += push
                moved = True
        if not moved:
            break
    return disp


WHEEL = {"R0": 0.485, "R1": 0.400, "Rp": 0.345, "Rd": 0.262, "R2": 0.150,
         "fs_sign": 0.037, "fs_pl": 0.052, "fs_deg": 0.030}
DEG_INK_EM = (2.95, 0.80)       # "00°00′" in Noto Sans: advance 2.95 em, ink 0.735 em high (+ margin)


def _pack_angles(pref: list[float], dist: dict[tuple[int, int], float], half: list[float],
                 lo: float, hi: float) -> list[float] | None:
    """Centres (degrees) close to pref, in order, with c[j] - c[i] >= dist[(i, j)] for every listed pair
    and each item's extent [c-half, c+half] inside [lo, hi]. None if impossible."""
    n = len(pref)
    # tightest packing from the left: if even that overruns, it cannot fit
    c = [0.0] * n
    for j in range(n):
        c[j] = max([lo + half[j]] + [c[i] + d for (i, jj), d in dist.items() if jj == j])
    if any(c[j] + half[j] > hi + 1e-9 for j in range(n)):
        return None
    c = [min(max(p_, lo + h), hi - h) for p_, h in zip(pref, half)]
    for _ in range(80):
        for j in range(n):                                   # forward
            for (i, jj), d in dist.items():
                if jj == j and c[j] < c[i] + d:
                    c[j] = c[i] + d
        for j in range(n):
            c[j] = min(c[j], hi - half[j])
        for i in range(n - 1, -1, -1):                       # backward
            for (ii, j), d in dist.items():
                if ii == i and c[i] > c[j] - d:
                    c[i] = c[j] - d
        for i in range(n):
            c[i] = max(c[i], lo + half[i])
        if all(c[j] - c[i] >= d - 1e-6 for (i, j), d in dist.items()):
            return c
    return None


CENTRAL_EM = 0.359    # dominant-baseline "central" sits (ascent + descent) / 2 = (1.011 - 0.293) / 2 em above the baseline


def _glyph_vert(label: str) -> tuple[float, float]:
    """Ink above and below the central line, in em, for a planet glyph (measured, see PLANET_INK)."""
    _, _, _, ymin, ymax = PLANET_INK[label]
    return ymax - CENTRAL_EM, CENTRAL_EM - ymin


def _glyph_halves(label: str, fs: float, lon: float, asc: float) -> tuple[float, float]:
    """(tangential, radial) half-extent of an upright glyph box at chart longitude lon."""
    w = PLANET_INK[label][0] * fs / 2
    h = max(_glyph_vert(label)) * fs
    a = math.radians(180 + (lon - asc))
    return w * abs(math.sin(a)) + h * abs(math.cos(a)), w * abs(math.cos(a)) + h * abs(math.sin(a))


def _wpt(lon, r, asc):
    a = math.radians(180 + (lon - asc))
    return r * math.cos(a), -r * math.sin(a)


def _glyph_box(label, fs, lon, r, asc):
    """Axis-aligned ink box (x0, y0, x1, y1) of an upright planet glyph centred at (lon, r)."""
    x, y = _wpt(lon, r, asc)
    w = PLANET_INK[label][0] * fs / 2
    up, down = _glyph_vert(label)
    return x - w, y - up * fs, x + w, y + down * fs


def _box_angle_extent(box, asc, ref):
    """Angular extent (min, max) in chart longitude of a box, measured from the centre, unwrapped
    around the longitude ref."""
    angs = []
    for cx_, cy_ in ((box[0], box[1]), (box[2], box[1]), (box[0], box[3]), (box[2], box[3])):
        angs.append(math.degrees(math.atan2(-cy_, cx_)) - 180 + asc)
    angs = [ref + ((x - ref + 180) % 360 - 180) for x in angs]
    return min(angs), max(angs)


def _boxes_apart(b1, b2, gap):
    return b1[2] + gap <= b2[0] or b2[2] + gap <= b1[0] or b1[3] + gap <= b2[1] or b2[3] + gap <= b1[1]


def _need_sep(l1, r1, l2, r2, fs, centre, asc, gap):
    """Smallest angular separation (degrees) at which two upright glyph boxes no longer overlap."""
    if _boxes_apart(_glyph_box(l1, fs, centre, r1, asc), _glyph_box(l2, fs, centre, r2, asc), gap):
        return 0.0
    lo_, hi_ = 0.0, 30.0
    for _ in range(30):
        mid = (lo_ + hi_) / 2
        if _boxes_apart(_glyph_box(l1, fs, centre - mid / 2, r1, asc), _glyph_box(l2, fs, centre + mid / 2, r2, asc), gap):
            hi_ = mid
        else:
            lo_ = mid
    return hi_


def _wheel_plan(mode, labels, angles, fs_pl, fs_deg, sgn, asc, W, tick, m, size):
    """Radii and spacing constraints for one sign's labels, with glyph footprints at `angles`."""
    n = len(labels)
    deg_len = DEG_INK_EM[0] * fs_deg
    halves = [_glyph_halves(l_, fs_pl, a_, asc) for l_, a_ in zip(labels, angles)]
    rows = {"one": 1, "two": 2, "three": 3, "four": 4}[mode]
    r_glyph = [0.0] * n
    edge = W["R1"] - tick - m                      # each row sits just inside the previous one
    for row in range(rows):
        idx = list(range(row, n, rows))
        if not idx:
            continue
        for i in idx:
            r_glyph[i] = edge - halves[i][1]
        edge = min(r_glyph[i] - halves[i][1] for i in idx) - m
    inner_end = min(r - hr for r, (_, hr) in zip(r_glyph, halves))
    dtiers = 1 if rows <= 2 else 2                  # very crowded signs: degree labels on two rings
    tier_r = [inner_end - m - deg_len / 2 - t * (deg_len + m) for t in range(dtiers)]
    if tier_r[-1] - deg_len / 2 < W["R2"] + m:
        return None
    r_deg = [tier_r[i % dtiers] for i in range(n)]
    gap_px = size * (0.012 if rows == 1 else 0.006)   # about 0.75 mm in print; tighter only in crowded signs
    gap = math.degrees(gap_px / tier_r[-1])
    pad_px = size * 0.008
    # exact angular extent of each glyph box about its own centre angle, plus the line clearance
    half = []
    for l_, a_, r in zip(labels, angles, r_glyph):
        e0, e1 = _box_angle_extent(_glyph_box(l_, fs_pl, a_, r, asc), asc, a_)
        half.append(max(a_ - e0, e1 - a_) + math.degrees(pad_px / max(r - halves[0][1], 1)))
    hd = [math.degrees(DEG_INK_EM[1] * fs_deg / 2 / (rd - deg_len / 2)) for rd in r_deg]
    half = [max(h, d + math.degrees(pad_px / (rd - deg_len / 2))) for h, d, rd in zip(half, hd, r_deg)]
    lo, hi = sgn * 30.0, sgn * 30.0 + 30.0
    dist = {}
    for i in range(n):
        for j in range(i + 1, n):
            centre = (angles[i] + angles[j]) / 2
            d = _need_sep(labels[i], r_glyph[i], labels[j], r_glyph[j], fs_pl, centre, asc, gap_px)
            if j == i + dtiers:
                d = max(d, hd[i] + hd[j] + gap)
            if d > 0:
                dist[(i, j)] = d
    return r_glyph, r_deg, dist, half, lo, hi


def wheel_layout(c: astro.Chart, size: float = 260) -> dict:
    """Positions for the circular chart. Every planet glyph and its degree label stay inside the
    planet's own sign segment, clear of the segment lines, the ticks and each other. Glyphs are
    upright, so their footprint is worked out for the angle they sit at. Crowded signs use two rows
    of glyphs (outer and inner) so that labels never overlap."""
    W = {k: (v * size if k.startswith("R") or k.startswith("fs") else v) for k, v in WHEEL.items()}
    asc = c.lon["Lg"]
    tick = size * 0.018
    m = size * 0.006                                              # radial breathing room
    by_sign: dict[int, list[str]] = {}
    for k in ORDER:
        by_sign.setdefault(int(c.lon[k] % 360 // 30), []).append(k)
    attempts = ([("one", 1.0 - 0.05 * i) for i in range(7)] + [("two", 0.95 - 0.05 * i) for i in range(11)]
                + [("three", 0.8 - 0.05 * i) for i in range(9)] + [("four", 0.7 - 0.05 * i) for i in range(8)])
    planets = []
    for sgn, keys in by_sign.items():
        keys.sort(key=lambda k: c.lon[k] % 360)
        n = len(keys)
        mid_lon = sgn * 30.0 + 15.0
        for mode, scale in attempts:
            if (mode == "two" and n < 3) or (mode == "three" and n < 5) or (mode == "four" and n < 7):
                continue
            fs_pl, fs_deg = W["fs_pl"] * scale, W["fs_deg"] * scale
            labels = [PLANET_SI_ABBR[k] for k in keys]
            angles = [min(max(c.lon[k] % 360, sgn * 30.0 + 3), sgn * 30.0 + 27) for k in keys]
            pos = None
            for it in range(8):      # footprints depend on where the glyphs end up: repack, then check
                plan = _wheel_plan(mode, labels, angles, fs_pl, fs_deg, sgn, asc, W, tick, m, size)
                if plan is None:
                    break
                cand = _pack_angles([c.lon[k] % 360 for k in keys], plan[2], plan[3], plan[4], plan[5])
                if cand is None:
                    break
                chk = _wheel_plan(mode, labels, cand, fs_pl, fs_deg, sgn, asc, W, tick, m, size)
                if chk is not None:
                    r_glyph, r_deg, dist, half, lo, hi = chk
                    if all(cand[j] - cand[i] >= d - 1e-6 for (i, j), d in dist.items()) and \
                            all(lo - 1e-6 <= x - h and x + h <= hi + 1e-6 for x, h in zip(cand, half)):
                        pos = cand
                        break
                angles = cand
            if pos is not None:
                break
        else:
            raise ValueError(f"sign {sgn}: {n} planets do not fit")
        for k, d_, r, rd in zip(keys, pos, r_glyph, r_deg):
            planets.append({"key": k, "lon": c.lon[k] % 360, "disp": d_, "r_glyph": r, "r_deg": rd,
                            "fs_pl": fs_pl, "fs_deg": fs_deg, "sign": sgn, "mode": mode})
    signs = []
    for sgn in range(12):
        name = SIGN_SI[sgn]
        adv = SIGN_INK[name][0] * W["fs_sign"]
        r = (W["R0"] + W["R1"]) / 2
        half = math.degrees(adv / 2 / (W["R1"] + size * 0.004))
        lo, hi = sgn * 30.0 + 1.5, sgn * 30.0 + 28.5
        mid = sgn * 30.0 + 15.0
        a_off = (asc - mid + 180) % 360 - 180                       # keep clear of the ascendant line
        if abs(a_off) < half + 1.5:
            mid = (lo + half) if a_off > 0 else (hi - half)
            if abs((asc - mid + 180) % 360 - 180) < half + 1.0:
                mid = (hi - half) if a_off > 0 else (lo + half)
        signs.append({"sign": sgn, "name": name, "mid": mid, "half": half, "r": r})
    return {"W": W, "asc": asc, "planets": planets, "signs": signs, "tick": tick}


def wheel_chart(c: astro.Chart, size: float = 260) -> str:
    """Circular rashi chart: ascendant degree at 9 o'clock, zodiac counter-clockwise."""
    L = wheel_layout(c, size)
    W, asc = L["W"], L["asc"]
    R0, R1, Rp, Rd, R2 = W["R0"], W["R1"], W["Rp"], W["Rd"], W["R2"]
    cx = cy = size / 2

    def pt(lon, r):
        a = math.radians(180 + (lon - asc))
        return cx + r * math.cos(a), cy - r * math.sin(a)

    def tangent_rot(lon):
        a = (180 + (lon - asc)) % 360                    # maths angle of the radius
        rot = 90 - a                                      # SVG rotation for text along the ring
        rot = (rot + 180) % 360 - 180
        if rot > 90 or rot < -90:                         # keep it upright
            rot = (rot + 360) % 360 - 180
        return rot

    out = [f'<svg class="wheel" viewBox="0 0 {size} {size}" xmlns="http://www.w3.org/2000/svg">',
           f'<circle cx="{cx}" cy="{cy}" r="{R0}" class="frame"/>',
           f'<circle cx="{cx}" cy="{cy}" r="{R1}" class="ln" fill="none"/>',
           f'<circle cx="{cx}" cy="{cy}" r="{R2}" class="inner"/>']
    for s in range(12):
        x1, y1 = pt(s * 30, R2)
        x2, y2 = pt(s * 30, R0)
        out.append(f'<line x1="{x1:.1f}" y1="{y1:.1f}" x2="{x2:.1f}" y2="{y2:.1f}" class="ln"/>')
    for sg in L["signs"]:
        tx, ty = pt(sg["mid"], sg["r"])
        out.append(f'<text x="{tx:.2f}" y="{ty:.2f}" class="sg" font-size="{W["fs_sign"]:.2f}" dominant-baseline="central" '
                   f'transform="rotate({tangent_rot(sg["mid"]):.1f} {tx:.2f} {ty:.2f})">{escape(sg["name"])}</text>')
    # ascendant: marked across the sign ring only, so it never runs through planet glyphs or degrees
    ax1, ay1 = pt(asc, R1)
    ax2, ay2 = pt(asc, R0)
    out.append(f'<line x1="{ax1:.1f}" y1="{ay1:.1f}" x2="{ax2:.1f}" y2="{ay2:.1f}" class="asc"/>')
    for p in L["planets"]:
        k, lon, d_ = p["key"], p["lon"], p["disp"]
        t1x, t1y = pt(lon, R1)                            # tick at the true longitude
        t2x, t2y = pt(lon, R1 - size * 0.018)
        out.append(f'<line x1="{t1x:.1f}" y1="{t1y:.1f}" x2="{t2x:.1f}" y2="{t2y:.1f}" class="tick"/>')
        px, py = pt(d_, p["r_glyph"])
        dx, dy = pt(d_, p["r_deg"])
        cls = "pl lg" if k == "Lg" else "pl"
        deg = int(lon % 30)
        mi = int(round((lon % 30 - deg) * 60))
        if mi == 60:
            deg, mi = deg + 1, 0
        out.append(f'<text x="{px:.2f}" y="{py:.2f}" class="{cls}" font-size="{p["fs_pl"]:.2f}" dominant-baseline="central">'
                   f'{escape(PLANET_SI_ABBR[k])}</text>')
        ang = -(180 + (d_ - asc))          # degree text runs along the radius
        ang = ((ang + 180) % 360) - 180
        if ang > 90 or ang < -90:          # keep text upright
            ang += 180
        out.append(f'<text x="{dx:.2f}" y="{dy:.2f}" class="dg" font-size="{p["fs_deg"]:.2f}" '
                   f'dominant-baseline="central" transform="rotate({ang:.1f} {dx:.2f} {dy:.2f})">{deg:02d}°{mi:02d}′</text>')
    out.append("</svg>")
    return "".join(out)


# ---------------------------------------------------------------- context
def font_b64(name: str) -> str:
    return base64.b64encode((ASSETS / "fonts" / name).read_bytes()).decode()


def build_context(b: astro.BirthData, report_date: dt.datetime, settings: dict) -> dict:
    c = astro.compute(b)
    lag = astro.sign_of(c.lon["Lg"])
    rows = astro.planet_table(c)
    for r in rows:
        if r["key"] != "Lg":
            r["rc"] = ("R" if r["retro"] else "") + ("C" if is_combust(c, r["key"]) else "")
        else:
            r["rc"] = ""
    lords = astro.lordships(c)
    d9 = astro.varga_signs(c, "D9")
    d3 = astro.varga_signs(c, "D3")
    d1 = astro.varga_signs(c, "D1")
    bh = astro.sripati_bhava(c)
    w9 = astro.varga_lagna_window(c, "D9")
    w3 = astro.varga_lagna_window(c, "D3")
    av = astro.ashtakavarga(c)
    vim = astro.vimshottari(c)
    tz = b.local_dt().tzinfo
    rd_local = report_date.astimezone(tz)
    antars = astro.antars_from(vim, rd_local, 12)
    mahas = vim["mahas"][:11]
    tr = astro.transit(c, report_date.astimezone(dt.timezone.utc))
    moon_sign = d1["Ch"]

    # bhava placements by house number
    bh_place: dict[int, list] = {}
    for k in ORDER:
        bh_place.setdefault(bh[k], []).append(_label(c, k))

    charts = {
        "rashi": diamond_chart("Rashi (D1)", lag, placements_from_signs(c, d1, lag)),
        "navamsa": diamond_chart("Navamsa (D9)", d9["Lg"], placements_from_signs(c, d9, d9["Lg"], marks=False),
                                 subtitle=f'{w9[0].strftime("%H:%M:%S")} – {w9[1].strftime("%H:%M:%S")}'),
        "bhava": diamond_chart("Bhava · Sripati", lag, bh_place, size=150),
        "dreshkana": diamond_chart("Dreshkana D3", d3["Lg"], placements_from_signs(c, d3, d3["Lg"], marks=False),
                                   subtitle=f'{w3[0].strftime("%H:%M:%S")} – {w3[1].strftime("%H:%M:%S")}', size=150),
        "chandra": diamond_chart("Chandra", moon_sign, placements_from_signs(c, d1, moon_sign), size=150),
        "gochara": diamond_chart("Gochara", lag, placements_from_signs(c, tr, lag, include_lagna=False, marks=False),
                                 subtitle=rd_local.strftime("%d %b %Y"), size=150),
        "sav": diamond_chart("Ashtakavarga – totals", lag, {},
                             numbers={h: str(av["sav"][(lag + h - 1) % 12]) for h in range(1, 13)}, size=150),
        "wheel": wheel_chart(c),
    }

    lordship_rows = []
    for L in lords:
        txt = ""
        if L["lords"]:
            txt = " & ".join(f"L{n}" for n in L["lords"]) + f" in {L['in']}"
        else:
            txt = f"in {L['in']}"
        lordship_rows.append({"key": L["key"], "text": txt})

    off = b.utc_offset_hours()
    ctx = {
        "b": b, "c": c, "rows": rows, "lordships": lordship_rows, "charts": charts,
        "av": av, "sign_si": SIGN_SI,
        "av_order": [("Lg", "ලග්නය"), ("Sy", "රවි"), ("Ch", "චන්ද්‍ර"), ("Ku", "කුජ"),
                     ("Bu", "බුධ"), ("Gu", "ගුරු"), ("Sk", "සිකුරු"), ("Sa", "ශනි")],
        "antars": [{"label": f"{p.maha}/{p.antar}", "date": fmt_date(p.start), "flag": near_midnight(p.start),
                    "current": p.start <= rd_local < p.end} for p in antars],
        "mahas": [{"label": astro.PLANET_EN[p.maha], "si": astro.PLANET_SI[p.maha], "date": fmt_date(p.start),
                   "flag": near_midnight(p.start), "current": p.start <= rd_local < p.end} for p in mahas],
        "balance": vim["balance_years"], "birth_lord": astro.PLANET_EN[vim["birth_lord"]],
        "lon_txt": fmt_deg_coord(b.lon, "E", "W", 3), "lat_txt": fmt_deg_coord(b.lat, "N", "S", 2),
        "offset_txt": fmt_offset(off), "tz": b.tz if b.utc_offset_override is None else "manual offset",
        "birth_txt": b.local_dt().strftime("%a %b ") + f"{b.date.day}, {b.date.year}  " + b.time.strftime("%H:%M:%S"),
        "report_date": rd_local.strftime("%d %b %Y"),
        "settings": settings,
        "ayanamsa": swe_ayanamsa(c.jd),
        "fonts": {n: font_b64(n) for n in [
            "noto-sans-sinhala-sinhala-400-normal.woff2", "noto-sans-sinhala-sinhala-700-normal.woff2",
            "noto-sans-latin-400-normal.woff2", "noto-sans-latin-600-normal.woff2",
            "noto-sans-latin-700-normal.woff2", "noto-serif-sinhala-sinhala-700-normal.woff2"]},
        "generated": dt.datetime.now().strftime("%d %b %Y %H:%M"),
    }
    cover = next((p for p in [ASSETS / "cover.jpg", ASSETS / "cover.png"] if p.exists()), None)
    ctx["cover_b64"] = base64.b64encode(cover.read_bytes()).decode() if cover else None
    ctx["cover_mime"] = "image/png" if cover and cover.suffix == ".png" else "image/jpeg"
    return ctx


def swe_ayanamsa(jd: float) -> str:
    a = astro.ayanamsa(jd)
    d = int(a)
    m = int((a - d) * 60)
    s = round(((a - d) * 60 - m) * 60)
    return f"{d}°{m:02d}′{s:02d}″"


def _d(jd: float, tz) -> str:
    x = astro.jd_to_local(jd, tz)
    return f"{x.day} {x.strftime('%b')} {x.year}"


def dasha_appendix(c: astro.Chart, b: astro.BirthData, rd_local: dt.datetime) -> dict:
    """Pages of the birth-to-80 dasha chain, two Maha dashas per page."""
    tz = b.local_dt().tzinfo
    chain = astro.dasha_chain(c, years=80, depth=3)
    end80 = astro.eightieth_birthday_jd(b)
    rd_jd = c.jd + (rd_local - b.local_dt()).total_seconds() / 86400

    def fmt_start(n):
        return "birth" if n.start_jd < c.jd else _d(n.start_jd, tz)

    def fmt_end(n):
        return "age 80" if n.end_jd > end80 else _d(n.end_jd, tz)

    mahas = []
    for m in chain:
        antars = []
        for a in m.children:
            antars.append({
                "lord": astro.PLANET_EN[a.lords[1]], "start": fmt_start(a), "end": fmt_end(a),
                "current": a.start_jd <= rd_jd < a.end_jd,
                "pr": [{"lord": astro.PLANET_EN[p.lords[2]], "start": fmt_start(p),
                        "current": p.start_jd <= rd_jd < p.end_jd} for p in a.children],
            })
        mahas.append({"lord": astro.PLANET_EN[m.lords[0]], "si": astro.PLANET_SI[m.lords[0]],
                      "start": fmt_start(m), "end": fmt_end(m),
                      "current": m.start_jd <= rd_jd < m.end_jd, "antars": antars})
    # pack: a page holds up to 18 antar cards (two full Maha dashas)
    pages, cur, used = [], [], 0
    for m in mahas:
        n = len(m["antars"])
        if cur and used + n > 18:
            pages.append(cur)
            cur, used = [], 0
        cur.append(m)
        used += n
    if cur:
        pages.append(cur)
    sens = astro.birth_time_sensitivity(b, 5)
    n_pr = len(astro.flatten(chain, 3))
    return {"pages": pages, "sensitivity_days": round(sens), "count": n_pr}


def render(b: astro.BirthData, report_date: dt.datetime, settings: dict,
           sections: list[dict] | None = None) -> tuple[str, dict]:
    ctx = build_context(b, report_date, settings)
    ctx["sections"] = sections or []
    rd_local = report_date.astimezone(b.local_dt().tzinfo)
    ctx["appendix"] = dasha_appendix(ctx["c"], b, rd_local)
    html = env.get_template("chartsheet.html.j2").render(**ctx)
    meta = {"expected_pages": 2 + len(ctx["appendix"]["pages"]), "flowing": bool(ctx["sections"])}
    return html, meta


def render_html(b: astro.BirthData, report_date: dt.datetime, settings: dict) -> str:
    return render(b, report_date, settings)[0]
