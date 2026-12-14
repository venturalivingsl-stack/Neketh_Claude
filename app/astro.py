"""Deterministic astrology engine for the Nekath workstation.

Conventions (validated against the reference chart sheet, see tests/test_sample.py):
  * Sidereal zodiac, Lahiri ayanamsa (Swiss Ephemeris SIDM_LAHIRI)
  * Rahu/Ketu = TRUE node
  * Whole-sign houses for rashi/lordship; Sripati bhava for the Bhava chart
  * Vimshottari dasha year = 365.2425 days, dates shown in the birth time zone
Every function here is pure: same input -> same output. No AI is involved.
"""
from __future__ import annotations

import datetime as dt
from dataclasses import dataclass, field
from zoneinfo import ZoneInfo

import swisseph as swe

SID = swe.FLG_SIDEREAL


def _lahiri() -> None:
    """Swiss Ephemeris keeps the ayanamsa per thread. Web servers run requests on worker
    threads, so set it before EVERY calculation (otherwise Fagan-Bradley is used silently)."""
    swe.set_sid_mode(swe.SIDM_LAHIRI)


_lahiri()
DASHA_YEAR_DAYS = 365.2425

# ---------------------------------------------------------------- constants
SIGN_EN = ["Mesh", "Vrsh", "Mith", "Katk", "Simh", "Kany",
           "Tula", "Vrsc", "Dhan", "Maka", "Kumb", "Meen"]
SIGN_SI = ["මේෂ", "වෘෂභ", "මිථුන", "කටක", "සිංහ", "කන්‍යා",
           "තුලා", "වෘශ්චික", "ධනු", "මකර", "කුම්භ", "මීන"]

# planet keys in table order
PLANETS = ["Sy", "Ch", "Ku", "Bu", "Gu", "Sk", "Sa", "Ra", "Ke"]
SWE_ID = {"Sy": swe.SUN, "Ch": swe.MOON, "Ku": swe.MARS, "Bu": swe.MERCURY,
          "Gu": swe.JUPITER, "Sk": swe.VENUS, "Sa": swe.SATURN, "Ra": swe.TRUE_NODE}
PLANET_SI_ABBR = {"Lg": "ල", "Sy": "ර", "Ch": "ච", "Ku": "කු", "Bu": "බු",
                  "Gu": "ගු", "Sk": "සි", "Sa": "ශ", "Ra": "රා", "Ke": "කේ"}
PLANET_SI = {"Sy": "රවි", "Ch": "චන්ද්‍ර", "Ku": "කුජ", "Bu": "බුධ", "Gu": "ගුරු",
             "Sk": "සිකුරු", "Sa": "ශනි", "Ra": "රාහු", "Ke": "කේතු", "Lg": "ලග්නය"}
PLANET_EN = {"Sy": "Surya", "Ch": "Chandra", "Ku": "Kuja", "Bu": "Budha", "Gu": "Guru",
             "Sk": "Sukra", "Sa": "Sani", "Ra": "Rahu", "Ke": "Ketu"}

NAK_EN = ["Aswida", "Berana", "Kethi", "Rehena", "Muwasirasa", "Ada", "Punarvasa",
          "Pusha", "Aslisa", "Maa", "Puwapal", "Uthrapal", "Hatha", "Sitha", "Saa",
          "Visa", "Anura", "Deta", "Moola", "Puwasala", "Uthurusala", "Suvana",
          "Denata", "Siyawasa", "Puwaputupa", "Uthrapututupa", "Revathi"]
NAK_SI = ["අස්විද", "බෙරණ", "කැති", "රෙහෙණ", "මුවසිරස", "අද", "පුනාවස", "පුෂ",
          "අස්ලිස", "මා", "පුවපල්", "උත්‍රපල්", "හත", "සිත", "සා", "විසා", "අනුර",
          "දෙට", "මුල", "පුවසල", "උත්‍රසල", "සුවණ", "දෙනට", "සියාවස", "පුවපුටුප",
          "උත්‍රපුටුප", "රේවතී"]

# Vimshottari order and years
DASHA_ORDER = ["Ke", "Sk", "Sy", "Ch", "Ku", "Ra", "Gu", "Sa", "Bu"]
DASHA_YEARS = {"Ke": 7, "Sk": 20, "Sy": 6, "Ch": 10, "Ku": 7, "Ra": 18, "Gu": 16, "Sa": 19, "Bu": 17}

SIGN_LORD = ["Ku", "Sk", "Bu", "Ch", "Sy", "Bu", "Sk", "Ku", "Gu", "Sa", "Sa", "Gu"]

# Natural relationships (BPHS). 1 friend, 0 neutral, -1 enemy
_NAT = {
    "Sy": {"Ch": 1, "Ku": 1, "Gu": 1, "Bu": 0, "Sk": -1, "Sa": -1},
    "Ch": {"Sy": 1, "Bu": 1, "Ku": 0, "Gu": 0, "Sk": 0, "Sa": 0},
    "Ku": {"Sy": 1, "Ch": 1, "Gu": 1, "Sk": 0, "Sa": 0, "Bu": -1},
    "Bu": {"Sy": 1, "Sk": 1, "Ku": 0, "Gu": 0, "Sa": 0, "Ch": -1},
    "Gu": {"Sy": 1, "Ch": 1, "Ku": 1, "Sa": 0, "Bu": -1, "Sk": -1},
    "Sk": {"Bu": 1, "Sa": 1, "Ku": 0, "Gu": 0, "Sy": -1, "Ch": -1},
    "Sa": {"Bu": 1, "Sk": 1, "Gu": 0, "Sy": -1, "Ch": -1, "Ku": -1},
}
EXALT = {"Sy": 0, "Ch": 1, "Ku": 9, "Bu": 5, "Gu": 3, "Sk": 11, "Sa": 6}
# Moolatrikona sign and degree range [start, end)
MOOLA = {"Sy": (4, 0, 20), "Ch": (1, 3, 30), "Ku": (0, 0, 12), "Bu": (5, 15, 20),
         "Gu": (8, 0, 10), "Sk": (6, 0, 15), "Sa": (10, 0, 20)}
# Exaltation that ends inside the sign (later part becomes MT/own)
EXALT_END = {"Ch": 3, "Bu": 15}

AVASTHA = ["Inf", "Yth", "Ado", "Old", "Dd"]  # Bala, Kumara, Yuva, Vriddha, Mrita

# Ashtakavarga (BPHS). AV[receiver][contributor] = houses counted from contributor
AV = {
    "Sy": {"Sy": [1, 2, 4, 7, 8, 9, 10, 11], "Ch": [3, 6, 10, 11], "Ku": [1, 2, 4, 7, 8, 9, 10, 11],
           "Bu": [3, 5, 6, 9, 10, 11, 12], "Gu": [5, 6, 9, 11], "Sk": [6, 7, 12],
           "Sa": [1, 2, 4, 7, 8, 9, 10, 11], "Lg": [3, 4, 6, 10, 11, 12]},
    "Ch": {"Sy": [3, 6, 7, 8, 10, 11], "Ch": [1, 3, 6, 7, 10, 11], "Ku": [2, 3, 5, 6, 9, 10, 11],
           "Bu": [1, 3, 4, 5, 7, 8, 10, 11], "Gu": [1, 4, 7, 8, 10, 11, 12], "Sk": [3, 4, 5, 7, 9, 10, 11],
           "Sa": [3, 5, 6, 11], "Lg": [3, 6, 10, 11]},
    "Ku": {"Sy": [3, 5, 6, 10, 11], "Ch": [3, 6, 11], "Ku": [1, 2, 4, 7, 8, 10, 11],
           "Bu": [3, 5, 6, 11], "Gu": [6, 10, 11, 12], "Sk": [6, 8, 11, 12],
           "Sa": [1, 4, 7, 8, 9, 10, 11], "Lg": [1, 3, 6, 10, 11]},
    "Bu": {"Sy": [5, 6, 9, 11, 12], "Ch": [2, 4, 6, 8, 10, 11], "Ku": [1, 2, 4, 7, 8, 9, 10, 11],
           "Bu": [1, 3, 5, 6, 9, 10, 11, 12], "Gu": [6, 8, 11, 12], "Sk": [1, 2, 3, 4, 5, 8, 9, 11],
           "Sa": [1, 2, 4, 7, 8, 9, 10, 11], "Lg": [1, 2, 4, 6, 8, 10, 11]},
    "Gu": {"Sy": [1, 2, 3, 4, 7, 8, 9, 10, 11], "Ch": [2, 5, 7, 9, 11], "Ku": [1, 2, 4, 7, 8, 10, 11],
           "Bu": [1, 2, 4, 5, 6, 9, 10, 11], "Gu": [1, 2, 3, 4, 7, 8, 10, 11], "Sk": [2, 5, 6, 9, 10, 11],
           "Sa": [3, 5, 6, 12], "Lg": [1, 2, 4, 5, 6, 7, 9, 10, 11]},
    "Sk": {"Sy": [8, 11, 12], "Ch": [1, 2, 3, 4, 5, 8, 9, 11, 12], "Ku": [3, 5, 6, 9, 11, 12],
           "Bu": [3, 5, 6, 9, 11], "Gu": [5, 8, 9, 10, 11], "Sk": [1, 2, 3, 4, 5, 8, 9, 10, 11],
           "Sa": [3, 4, 5, 8, 9, 10, 11], "Lg": [1, 2, 3, 4, 5, 8, 9, 11]},
    "Sa": {"Sy": [1, 2, 4, 7, 8, 10, 11], "Ch": [3, 6, 11], "Ku": [3, 5, 6, 10, 11, 12],
           "Bu": [6, 8, 9, 10, 11, 12], "Gu": [5, 6, 11, 12], "Sk": [6, 11, 12],
           "Sa": [3, 5, 6, 11], "Lg": [1, 3, 4, 6, 10, 11]},
    "Lg": {"Sy": [3, 4, 6, 10, 11, 12], "Ch": [3, 6, 10, 11, 12], "Ku": [1, 3, 6, 10, 11],
           "Bu": [1, 2, 4, 6, 8, 10, 11], "Gu": [1, 2, 4, 5, 6, 7, 9, 10, 11], "Sk": [1, 2, 3, 4, 5, 8, 9],
           "Sa": [1, 3, 4, 6, 10, 11], "Lg": [3, 6, 10, 11]},
}


# ---------------------------------------------------------------- helpers
def norm(x: float) -> float:
    return x % 360.0


def sign_of(lon: float) -> int:
    return int(norm(lon) // 30)


def dms(x: float) -> str:
    """Degrees within sign as DD:MM:SS, rounded to the second (no 60s)."""
    total = int(round((x % 30) * 3600))
    if total >= 30 * 3600:
        total = 30 * 3600 - 1
    d, rem = divmod(total, 3600)
    m, s = divmod(rem, 60)
    return f"{d:02d}:{m:02d}:{s:02d}"


def nakshatra(lon: float):
    span = 360 / 27
    idx = int(norm(lon) // span)
    within = norm(lon) - idx * span
    pada = int(within // (span / 4)) + 1
    return idx, pada, within


def star_sub_lord(lon: float):
    """KP star lord and sub lord."""
    idx, _, within = nakshatra(lon)
    span = 360 / 27
    star = DASHA_ORDER[idx % 9]
    start = DASHA_ORDER.index(star)
    acc = 0.0
    for k in range(9):
        lord = DASHA_ORDER[(start + k) % 9]
        acc += span * DASHA_YEARS[lord] / 120
        if within < acc - 1e-12:
            return star, lord
    return star, DASHA_ORDER[(start + 8) % 9]


def dignity(p: str, lon: float, positions: dict) -> str:
    if p in ("Ra", "Ke"):
        return "Neutr"
    s = sign_of(lon)
    deg = norm(lon) % 30
    ex = EXALT[p]
    if s == ex and deg < EXALT_END.get(p, 30):
        return "Exalt"
    if s == (ex + 6) % 12:
        return "Debil"
    ms, a, b = MOOLA[p]
    if s == ms and a <= deg < b:
        return "MlTri"
    lord = SIGN_LORD[s]
    if lord == p:
        return "Own"
    nat = _NAT[p][lord]
    dist = (sign_of(positions[lord]) - s) % 12 + 1
    temp = 1 if dist in (2, 3, 4, 10, 11, 12) else -1
    score = nat + temp
    return {2: "GrtFr", 1: "Frnd", 0: "Neutr", -1: "Enemy", -2: "GrtEn"}[score]


def avastha(lon: float) -> str:
    s = sign_of(lon)
    idx = min(int((norm(lon) % 30) // 6), 4)
    if s % 2 == 1:          # even signs (Vrsh, Katk ...) reverse the order
        idx = 4 - idx
    return AVASTHA[idx]


def navamsa_sign(lon: float) -> int:
    s = sign_of(lon)
    part = int((norm(lon) % 30) // (10 / 3))
    start = {0: s, 1: (s + 8) % 12, 2: (s + 4) % 12}[s % 3]  # movable/fixed/dual
    return (start + part) % 12


def drekkana_sign(lon: float) -> int:
    s = sign_of(lon)
    part = int((norm(lon) % 30) // 10)
    return (s + 4 * part) % 12


# ---------------------------------------------------------------- data classes
@dataclass
class BirthData:
    name: str
    date: dt.date
    time: dt.time
    tz: str                     # IANA zone, e.g. "Asia/Colombo"
    lat: float
    lon: float
    city: str = ""
    country: str = ""
    utc_offset_override: float | None = None   # hours, if the user fixes it manually

    def local_dt(self) -> dt.datetime:
        naive = dt.datetime.combine(self.date, self.time)
        if self.utc_offset_override is not None:
            return naive.replace(tzinfo=dt.timezone(dt.timedelta(hours=self.utc_offset_override)))
        zone = ZoneInfo(self.tz)
        aware = naive.replace(tzinfo=zone, fold=0)
        alt = naive.replace(tzinfo=zone, fold=1)
        if aware.utcoffset() != alt.utcoffset():
            raise AmbiguousTime(naive, aware.utcoffset(), alt.utcoffset())
        # non-existent local time (spring-forward gap): round-trip changes the wall clock
        back = aware.astimezone(dt.timezone.utc).astimezone(zone)
        if back.replace(tzinfo=None) != naive:
            raise AmbiguousTime(naive, aware.utcoffset(), None)
        return aware

    def utc_offset_hours(self) -> float:
        return self.local_dt().utcoffset().total_seconds() / 3600

    def jd(self) -> float:
        u = self.local_dt().astimezone(dt.timezone.utc)
        return swe.julday(u.year, u.month, u.day, u.hour + u.minute / 60 + u.second / 3600)


class AmbiguousTime(Exception):
    """Local time is ambiguous or does not exist (daylight-saving change)."""

    def __init__(self, naive, off1, off2):
        self.naive, self.off1, self.off2 = naive, off1, off2
        super().__init__(f"Local time {naive} is ambiguous or does not exist in this time zone; "
                         f"choose the UTC offset manually.")


@dataclass
class Chart:
    birth: BirthData
    jd: float
    lon: dict = field(default_factory=dict)     # key -> sidereal longitude (incl. "Lg")
    speed: dict = field(default_factory=dict)


# ---------------------------------------------------------------- core calc
def positions_at(jd: float, lat: float, lon: float) -> tuple[dict, dict]:
    _lahiri()
    out, spd = {}, {}
    for p, pid in SWE_ID.items():
        r = swe.calc_ut(jd, pid, SID | swe.FLG_SPEED)[0]
        out[p], spd[p] = norm(r[0]), r[3]
    out["Ke"] = norm(out["Ra"] + 180)
    spd["Ke"] = spd["Ra"]
    _, ascmc = swe.houses_ex(jd, lat, lon, b"W", SID)
    out["Lg"] = norm(ascmc[0])
    return out, spd


def compute(b: BirthData) -> Chart:
    jd = b.jd()
    lons, spd = positions_at(jd, b.lat, b.lon)
    return Chart(birth=b, jd=jd, lon=lons, speed=spd)


def ascendant(jd: float, lat: float, lon: float) -> float:
    _lahiri()
    _, ascmc = swe.houses_ex(jd, lat, lon, b"W", SID)
    return norm(ascmc[0])


def planet_table(c: Chart) -> list[dict]:
    rows = []
    for key in ["Lg"] + PLANETS:
        L = c.lon[key]
        idx, pada, _ = nakshatra(L)
        star, sub = star_sub_lord(L)
        row = {
            "key": key, "deg": dms(L), "sign": sign_of(L),
            "sign_en": SIGN_EN[sign_of(L)], "sign_si": SIGN_SI[sign_of(L)],
            "nak": idx, "nak_en": NAK_EN[idx], "nak_si": NAK_SI[idx], "pada": pada,
            "star": star, "sub": sub, "dignity": "", "avastha": "",
            "retro": False,
        }
        if key != "Lg":
            row["dignity"] = dignity(key, L, c.lon)
            row["avastha"] = avastha(L)
            row["retro"] = key not in ("Ra", "Ke") and c.speed[key] < 0
        rows.append(row)
    return rows


def house_of(c: Chart, key: str) -> int:
    return (sign_of(c.lon[key]) - sign_of(c.lon["Lg"])) % 12 + 1


def lordships(c: Chart) -> list[dict]:
    lag = sign_of(c.lon["Lg"])
    res = []
    for p in PLANETS:
        if p in ("Ra", "Ke"):
            res.append({"key": p, "lords": [], "in": house_of(c, p)})
            continue
        owned = sorted(((s - lag) % 12 + 1) for s in range(12) if SIGN_LORD[s] == p)
        res.append({"key": p, "lords": owned, "in": house_of(c, p)})
    return res


# ---------------------------------------------------------------- vargas
def varga_signs(c: Chart, kind: str) -> dict:
    """Return key -> sign index for D1/D9/D3/Chandra."""
    f = {"D1": sign_of, "D9": navamsa_sign, "D3": drekkana_sign}.get(kind, sign_of)
    return {k: f(v) for k, v in c.lon.items()}


def sripati_bhava(c: Chart) -> dict:
    """Bhava placement (house number 1..12) using Sripati (Porphyry-style) cusps."""
    _lahiri()
    _, ascmc = swe.houses_ex(c.jd, c.birth.lat, c.birth.lon, b"O", SID)
    cusps, _ = swe.houses_ex(c.jd, c.birth.lat, c.birth.lon, b"O", SID)
    mids = [norm(x) for x in cusps[:12]]  # Porphyry cusps = Sripati bhava madhyas
    # sandhi = midpoint between consecutive madhyas
    sandhi = []
    for i in range(12):
        a, b = mids[i], mids[(i + 1) % 12]
        span = (b - a) % 360
        sandhi.append(norm(a + span / 2))
    out = {}
    for k, L in c.lon.items():
        for i in range(12):
            start = sandhi[(i - 1) % 12]
            end = sandhi[i]
            if (norm(L - start)) < ((end - start) % 360):
                out[k] = i + 1
                break
    return out


def varga_lagna_window(c: Chart, kind: str) -> tuple[dt.datetime, dt.datetime]:
    """Local times between which the varga lagna stays in the same sign."""
    f = {"D9": navamsa_sign, "D3": drekkana_sign}[kind]
    b = c.birth
    target = f(c.lon["Lg"])

    def same(jd):
        return f(ascendant(jd, b.lat, b.lon)) == target

    def edge(direction):
        step = direction * (1 / 1440)  # one minute
        j = c.jd
        while same(j + step):
            j += step
        lo, hi = j, j + step
        for _ in range(40):
            mid = (lo + hi) / 2
            if same(mid):
                lo = mid
            else:
                hi = mid
        return lo

    tz = b.local_dt().tzinfo
    return (jd_to_local(edge(-1), tz), jd_to_local(edge(1), tz))


def jd_to_local(jd: float, tz) -> dt.datetime:
    y, m, d, h = swe.revjul(jd)
    base = dt.datetime(y, m, d, tzinfo=dt.timezone.utc) + dt.timedelta(hours=h)
    return base.astimezone(tz)


# ---------------------------------------------------------------- ashtakavarga
def ashtakavarga(c: Chart) -> dict:
    signs = {k: sign_of(v) for k, v in c.lon.items()}
    table = {}
    for recv in ["Lg", "Sy", "Ch", "Ku", "Bu", "Gu", "Sk", "Sa"]:
        row = [0] * 12
        for contrib, houses in AV[recv].items():
            for h in houses:
                row[(signs[contrib] + h - 1) % 12] += 1
        table[recv] = row
    totals = [sum(table[p][i] for p in ["Sy", "Ch", "Ku", "Bu", "Gu", "Sk", "Sa"]) for i in range(12)]
    return {"rows": table, "sav": totals, "sav_total": sum(totals)}


# ---------------------------------------------------------------- vimshottari
@dataclass
class Period:
    maha: str
    antar: str | None
    start: dt.datetime
    end: dt.datetime


def vimshottari(c: Chart, cycles: int = 1) -> dict:
    moon = c.lon["Ch"]
    idx, _, within = nakshatra(moon)
    # (pure arithmetic on stored longitudes; no ephemeris state needed)
    frac = within / (360 / 27)
    first = DASHA_ORDER[idx % 9]
    tz = c.birth.local_dt().tzinfo
    start_jd = c.jd - frac * DASHA_YEARS[first] * DASHA_YEAR_DAYS
    mahas, antars = [], []
    j = start_jd
    k0 = DASHA_ORDER.index(first)
    for k in range(9 * cycles + 2):
        m = DASHA_ORDER[(k0 + k) % 9]
        length = DASHA_YEARS[m] * DASHA_YEAR_DAYS
        mahas.append(Period(m, None, jd_to_local(j, tz), jd_to_local(j + length, tz)))
        a0 = DASHA_ORDER.index(m)
        ja = j
        for i in range(9):
            a = DASHA_ORDER[(a0 + i) % 9]
            la = DASHA_YEARS[m] * DASHA_YEARS[a] / 120 * DASHA_YEAR_DAYS
            antars.append(Period(m, a, jd_to_local(ja, tz), jd_to_local(ja + la, tz)))
            ja += la
        j += length
    return {"birth_lord": first, "balance_years": (1 - frac) * DASHA_YEARS[first],
            "mahas": mahas, "antars": antars}


def antars_from(vim: dict, when: dt.datetime, count: int = 12) -> list[Period]:
    lst = vim["antars"]
    for i, p in enumerate(lst):
        if p.start <= when < p.end:
            return lst[i:i + count]
    return lst[:count]


# ---------------------------------------------------------------- transits
def transit(c: Chart, when_utc: dt.datetime) -> dict:
    jd = swe.julday(when_utc.year, when_utc.month, when_utc.day,
                    when_utc.hour + when_utc.minute / 60 + when_utc.second / 3600)
    lons, spd = positions_at(jd, c.birth.lat, c.birth.lon)
    lons.pop("Lg")
    return {k: sign_of(v) for k, v in lons.items()}


def ayanamsa(jd: float) -> float:
    _lahiri()
    return swe.get_ayanamsa_ut(jd)


# ---------------------------------------------------------------- full dasha chain
@dataclass
class DashaNode:
    lords: tuple          # (maha,) / (maha, antar) / (maha, antar, pratyantar)
    start_jd: float
    end_jd: float
    children: list = field(default_factory=list)

    @property
    def level(self) -> int:
        return len(self.lords)


def eightieth_birthday_jd(b: BirthData, years: int = 80) -> float:
    d = b.date
    try:
        target = d.replace(year=d.year + years)
    except ValueError:                      # 29 Feb birth -> 28 Feb
        target = d.replace(year=d.year + years, day=28)
    later = BirthData(b.name, target, b.time, b.tz, b.lat, b.lon, utc_offset_override=b.utc_offset_override)
    return later.jd()


def dasha_chain(c: Chart, years: int = 80, depth: int = 3) -> list[DashaNode]:
    """Vimshottari Maha -> Antar -> Pratyantar from birth to the given birthday.

    Built by exact accumulation, so every child starts at the instant its predecessor
    ends and the children of a period add up to that period. Periods entirely before
    birth or entirely after the end date are left out; the first and last are kept
    whole (their true start/end) and clipped only for display."""
    moon = c.lon["Ch"]
    idx, _, within = nakshatra(moon)
    frac = within / (360 / 27)
    first = DASHA_ORDER[idx % 9]
    Y = DASHA_YEAR_DAYS
    start = c.jd - frac * DASHA_YEARS[first] * Y
    end_limit = eightieth_birthday_jd(c.birth, years)

    def split(parent: DashaNode):
        lord = parent.lords[-1]
        k0 = DASHA_ORDER.index(lord)
        total = parent.end_jd - parent.start_jd
        j = parent.start_jd
        for i in range(9):
            sub = DASHA_ORDER[(k0 + i) % 9]
            length = total * DASHA_YEARS[sub] / 120
            e = parent.end_jd if i == 8 else j + length   # last child closes exactly on parent end
            node = DashaNode(parent.lords + (sub,), j, e)
            if node.end_jd > c.jd and node.start_jd < end_limit:
                if node.level < depth:
                    split(node)
                parent.children.append(node)
            j = e

    out = []
    j = start
    k0 = DASHA_ORDER.index(first)
    k = 0
    while j < end_limit:
        lord = DASHA_ORDER[(k0 + k) % 9]
        e = j + DASHA_YEARS[lord] * Y
        node = DashaNode((lord,), j, e)
        if depth > 1:
            split(node)
        out.append(node)
        j = e
        k += 1
    return out


def flatten(chain: list[DashaNode], level: int) -> list[DashaNode]:
    res = []

    def walk(n):
        if n.level == level:
            res.append(n)
        for ch in n.children:
            walk(ch)
    for n in chain:
        walk(n)
    return res


def birth_time_sensitivity(b: BirthData, minutes: float = 5.0) -> float:
    """Days by which dasha boundaries move if the birth time is off by `minutes`."""
    c0 = compute(b)
    later_dt = b.local_dt() + dt.timedelta(minutes=minutes)
    b2 = BirthData(b.name, later_dt.date(), later_dt.time(), b.tz, b.lat, b.lon,
                   utc_offset_override=b.utc_offset_override)
    c1 = compute(b2)
    def first_start(cc):
        idx, _, within = nakshatra(cc.lon["Ch"])
        frac = within / (360 / 27)
        return cc.jd - frac * DASHA_YEARS[DASHA_ORDER[idx % 9]] * DASHA_YEAR_DAYS
    # same first lord assumed; if the nakshatra changes, the whole chain changes
    return abs(first_start(c1) - first_start(c0))
