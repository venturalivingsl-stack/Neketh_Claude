"""The five book chapters, for any client.

For each chapter this module builds:
  * the title, from the client's own dashas (for Kavinda Wimarshana it gives exactly the titles of
    his approved book);
  * the facts the writing service may use, taken from the engine. Every planet, sign, nakshatra,
    house, date and number must be written as a tag, so nothing can be invented; the client's
    name, birth date, birth time and birthplace are never included;
  * the instructions for that chapter;
  * extra checks: a planet may only be paired with a sign or house it occupies, rules, aspects or
    transits, and a chapter must reach a minimum length.
The astrologer reviews, edits and approves each chapter before it is printed.
"""
from __future__ import annotations

import datetime as dt
import re
from zoneinfo import ZoneInfo

from . import astro

CHAPTER_IDS = ["ch1", "ch2", "ch3", "ch4", "ch5"]
PLANETS = astro.PLANETS                         # Sy Ch Ku Bu Gu Sk Sa Ra Ke
OWN = {p: [i for i, l in enumerate(astro.SIGN_LORD) if l == p] for p in PLANETS}
ASPECTS = {"Ku": [4, 7, 8], "Gu": [5, 7, 9], "Sa": [3, 7, 10], "Ra": [5, 7, 9], "Ke": [5, 7, 9]}
ORD_SI = {1: "පළමුවැනි", 2: "දෙවැනි", 3: "තුන්වැනි", 4: "සතරවැනි", 5: "පස්වැනි", 6: "හයවැනි",
          7: "සත්වැනි", 8: "අටවැනි", 9: "නවවැනි", 10: "දසවැනි", 11: "එකොළොස්වැනි", 12: "දොළොස්වැනි"}
ORD_EN = {n: f"{n}{'st' if n == 1 else 'nd' if n == 2 else 'rd' if n == 3 else 'th'}" for n in range(1, 13)}
MIN_CHARS = {"ch1": 3500, "ch2": 1800, "ch3": 2500, "ch4": 3500, "ch5": 2000}   # rendered Sinhala characters


# ---------------------------------------------------------------- facts from the engine
def _p(k):
    return f"{{p:{k}}}"


def _s(i):
    return f"{{s:{astro.SIGN_EN[i]}}}"


def _h(n):
    return f"{{h:{n}}}"


def _d(iso):
    return f"{{d:{iso}}}"


def _y(n):
    return f"{{y:{n}}}"


def book_facts(b: astro.BirthData, rd: dt.datetime) -> dict:
    """Everything the chapters may draw on, already in tag form. No personal data."""
    c = astro.compute(b)
    tz = ZoneInfo(b.tz)
    rows = {r["key"]: r for r in astro.planet_table(c)}
    lag = rows["Lg"]["sign"]
    house = lambda s: (s - lag) % 12 + 1  # noqa: E731
    lords = {x["key"]: x["lords"] for x in astro.lordships(c)}
    d9 = astro.varga_signs(c, "D9")
    av = astro.ashtakavarga(c)
    tr = astro.transit(c, rd.astimezone(dt.timezone.utc))
    birth_date = b.date

    def age_on(d: dt.date) -> int:
        return d.year - birth_date.year - ((d.month, d.day) < (birth_date.month, birth_date.day))

    planets = []
    for k in PLANETS:
        r = rows[k]
        h = house(r["sign"])
        asp = [((h - 1 + a - 1) % 12) + 1 for a in ASPECTS.get(k, [7])]
        planets.append({
            "planet": _p(k), "sign": _s(r["sign"]), "house": _h(h), "nakshatra": f"{{n:{r['nak_en']}}}",
            "pada": _y(r["pada"]), "dignity": r["dignity"] or None, "avastha": r["avastha"] or None,
            "retrograde": bool(r.get("retro")) if k not in ("Ra", "Ke") else None,
            "lord_of_houses": [_h(x) for x in lords.get(k, [])],
            "aspects_houses": [_h(x) for x in asp],
            "navamsa_sign": _s(d9[k]), "vargottama": d9[k] == r["sign"],
            "own_bav_points": _y(av["rows"][k][r["sign"]]) if k in av["rows"] else None,
        })
    lagna = {"sign": _s(lag), "nakshatra": f"{{n:{rows['Lg']['nak_en']}}}", "lord": _p(astro.SIGN_LORD[lag]),
             "navamsa_lagna": _s(d9["Lg"])}
    sav = [{"house": _h(n), "sign": _s((lag + n - 1) % 12), "points": _y(av["sav"][(lag + n - 1) % 12])}
           for n in range(1, 13)]
    transits = [{"planet": _p(k), "sign": _s(tr[k]), "house_from_lagna": _h(house(tr[k])),
                 "house_from_moon": _h((tr[k] - rows["Ch"]["sign"]) % 12 + 1)} for k in PLANETS]

    # dashas, birth to age 80
    def node(n):
        s = astro.jd_to_local(n.start_jd, tz).date()
        e = astro.jd_to_local(n.end_jd, tz).date()
        return {"lords": list(n.lords), "start": s, "end": e}

    chain = astro.dasha_chain(c, 80, 3)
    age80 = birth_date.replace(year=birth_date.year + 80) if not (birth_date.month == 2 and birth_date.day == 29) \
        else dt.date(birth_date.year + 80, 2, 28)
    today = rd.date()
    mahas = []
    for m in chain:
        mm = node(m)
        mm["antars"] = []
        for a in m.children:
            aa = node(a)
            aa["pratyantars"] = [node(p) for p in a.children]
            mm["antars"].append(aa)
        mahas.append(mm)

    def cur(nodes):
        return next((n for n in nodes if n["start"] <= today < n["end"]), None)
    cm = cur(mahas)
    ca = cur(cm["antars"]) if cm else None
    cp = cur(ca["pratyantars"]) if ca else None

    return {"c": c, "birth": birth_date, "today": today, "age": age_on(today), "age_on": age_on, "age80": age80,
            "lagna": lagna, "planets": planets, "sav": sav, "transits": transits, "rows": rows, "lag": lag,
            "lords": lords, "d9": d9, "tr": tr, "house": house, "mahas": mahas, "cur": (cm, ca, cp)}


def _period(n: dict, bf: dict, with_ages=True) -> dict:
    birth, age80 = bf["birth"], bf["age80"]
    out = {"lord": _p(n["lords"][-1]),
           "start": "birth" if n["start"] <= birth else _d(n["start"].isoformat()),
           "end": "age 80" if n["end"] >= age80 else _d(n["end"].isoformat())}
    if with_ages:
        out["age_at_start"] = _y(max(0, bf["age_on"](max(n["start"], birth))))
        out["age_at_end"] = _y(min(80, bf["age_on"](min(n["end"], age80))))
        yrs = (min(n["end"], age80) - max(n["start"], birth)).days / 365.2425
        out["length_years"] = _y(max(1, round(yrs))) if yrs >= 0.75 else "less than a year"
    return out


# ---------------------------------------------------------------- titles
def titles(bf: dict, language: str = "si") -> dict[str, str]:
    from .narrative import lang
    pack = lang(language)
    cm, ca, _ = bf["cur"]
    pn = pack["planets"]
    past_end = cm["start"].year if cm and cm["start"] > bf["birth"] else (ca["start"].year if ca else bf["today"].year)
    if language == "si":
        return {
            "ch1": "පෞරුෂය, ජීවන පදනම සහ ග්‍රහ බල තුලනය",
            "ch2": f"අතීත ජීවන ගමන්මග සමාලෝචනය ({bf['birth'].year} – {past_end})",
            "ch3": (f"වර්තමාන කාලසීමාව – {pn[cm['lords'][0]]} මහදශාවේ {pn[ca['lords'][-1]]} අන්තර්දශාව "
                    f"({ca['start'].isoformat()} සිට {ca['end'].isoformat()} දක්වා)"),
            "ch4": f"අනාගත දැක්ම සහ දශා විග්‍රහය ({ca['end'].year} – අවුරුදු 80 දක්වා)",
            "ch5": "වර්තමාන කාලයට ගැළපෙන ශාන්තිකර්ම සහ ජීවන පිළිවෙත්",
        }
    return {
        "ch1": "Personality, life foundations and the balance of planetary strength",
        "ch2": f"A review of the path so far ({bf['birth'].year} – {past_end})",
        "ch3": (f"The present period – {pn[ca['lords'][-1]]} antardasha of the {pn[cm['lords'][0]]} mahadasha "
                f"({ca['start'].isoformat()} to {ca['end'].isoformat()})"),
        "ch4": f"The road ahead, period by period ({ca['end'].year} – age 80)",
        "ch5": "Remedies and practices suited to the present period",
    }


# ---------------------------------------------------------------- per-chapter requests
BRIEFS = {
    "ch1": ("Core personality from the lagna and the Moon; how the rashi chart (D-1) and the navamsa (D-9) work "
            "together (use the vargottama planets and the navamsa signs); the main strengths and the main "
            "challenges among the placements, with practical ways to manage the weakest one; close with the "
            "overall balance, using the Ashtakavarga points where they matter. Use subheadings."),
    "ch2": ("A brief, insightful review of each maha dasha listed in past_periods, in order, one subheading per "
            "maha dasha with its date range. Link each period to the placement of its lord and describe what "
            "the person may have lived through, always as possibilities ('may have', 'could have')."),
    "ch3": ("Actionable guidance for the current antar dasha: what it means given the lords' placements; the "
            "pratyantar dashas inside it, giving most space to the current one; the current transits; the "
            "practical trade-offs; and clear subsections on what to embrace and what to avoid."),
    "ch4": ("A conversational walkthrough of the periods in future_periods, in order, one subheading per period "
            "with its date range written as {d:start} – {d:end}: emotional climate, career and money shifts, and "
            "practical advice for each. Vary the sentence structure from period to period. End at age 80."),
    "ch5": ("Traditional Sri Lankan remedies fitted to the current maha dasha and antar dasha lords (and the "
            "current pratyantar): Buddhist and devale practices, dana, pirith, sil, lamps, Bodhi puja, flowers, "
            "days of the week, and daily conduct. For any gemstone, say it should be worn only after "
            "discussing it again with the astrologer. For anything about health, advise seeing a doctor. "
            "Use subheadings."),
}


def chapter_request(ch: str, bf: dict, language: str = "si") -> dict:
    cm, ca, cp = bf["cur"]
    chart = {"lagna": bf["lagna"], "planets": bf["planets"], "ashtakavarga_by_house": bf["sav"],
             "age_now": _y(bf["age"])}
    req = {"kind": "chapter", "chapter": ch, "language": language, "title": titles(bf, language)[ch],
           "brief": BRIEFS[ch], "chart": chart,
           "current": {"maha": _period(cm, bf), "antar": _period(ca, bf), "pratyantar": _period(cp, bf, False)}}
    required = [bf["lagna"]["sign"]]
    if ch == "ch1":
        required += [_p("Ch"), bf["lagna"]["lord"]]
    elif ch == "ch2":
        past = [m for m in bf["mahas"] if m["end"] <= cm["start"]]
        if past:
            req["past_periods"] = [_period(m, bf) for m in past]
        else:                                     # young client: the antar dashas so far
            req["past_periods"] = [_period(a, bf) for a in cm["antars"] if a["end"] <= ca["start"]]
        required = sorted({p["lord"] for p in req["past_periods"]})
    elif ch == "ch3":
        req["pratyantars_in_current_antar"] = [dict(_period(p, bf, False), current=(p is cp)) for p in ca["pratyantars"]]
        req["transits_now"] = bf["transits"]
        nxt = cm["antars"][cm["antars"].index(ca) + 1] if ca is not cm["antars"][-1] else None
        if nxt:
            req["next_antar"] = _period(nxt, bf, False)
        required = [_p(cm["lords"][0]), _p(ca["lords"][-1]), _p(cp["lords"][-1]),
                    _d(ca["start"].isoformat()), _d(ca["end"].isoformat())]
    elif ch == "ch4":
        fut = []
        for a in cm["antars"][cm["antars"].index(ca) + 1:]:
            fut.append(dict(_period(a, bf), level=f"antar dasha of the {cm['lords'][0]} maha dasha"))
        for m in bf["mahas"][bf["mahas"].index(cm) + 1:]:
            if m["start"] >= bf["age80"]:
                break
            fut.append(dict(_period(m, bf), level="maha dasha",
                            antars=[_period(a, bf, False) for a in m["antars"] if a["start"] < bf["age80"]]))
        req["future_periods"] = fut
        required = sorted({f["lord"] for f in fut})
    elif ch == "ch5":
        req["transits_now"] = bf["transits"]
        required = [_p(cm["lords"][0]), _p(ca["lords"][-1])]
    req["required_tags"] = required
    req["allowed_tags"] = sorted(_all_tags(req))
    req["subheadings"] = True
    req["_pairs"] = pair_rules(bf)
    req["_min_chars"] = MIN_CHARS[ch] if language == "si" else int(MIN_CHARS[ch] * 1.3)
    return req


TAG_RE = re.compile(r"\{[psnhdy]:[^{}]+\}")


def _all_tags(obj) -> set[str]:
    found = set()
    if isinstance(obj, str):
        found |= set(TAG_RE.findall(obj))
    elif isinstance(obj, dict):
        for k, v in obj.items():
            if not str(k).startswith("_"):
                found |= _all_tags(v)
    elif isinstance(obj, list):
        for v in obj:
            found |= _all_tags(v)
    # house numbers 1–12 are always allowed (a chapter may name a house without a planet in it);
    # the pairing check stops a planet being put in the wrong one
    found |= {_h(n) for n in range(1, 13)}
    return found


def pair_rules(bf: dict) -> dict:
    """For each planet: the signs and houses it may be mentioned together with in one sentence."""
    out = {}
    lag = bf["lag"]
    for k in PLANETS:
        r = bf["rows"][k]
        h = bf["house"](r["sign"])
        signs = {r["sign"], bf["d9"][k], bf["tr"][k], lag, *OWN.get(k, [])}
        if k in astro.EXALT:
            signs |= {astro.EXALT[k], (astro.EXALT[k] + 6) % 12}
        houses = {h, bf["house"](bf["tr"][k]), (bf["tr"][k] - bf["rows"]["Ch"]["sign"]) % 12 + 1,
                  *bf["lords"].get(k, []), *[((h - 1 + a - 1) % 12) + 1 for a in ASPECTS.get(k, [7])]}
        out[k] = {"signs": sorted(astro.SIGN_EN[s] for s in signs), "houses": sorted(houses)}
    return out


def check_pairs(raw: str, rules: dict) -> list[str]:
    """Sentences that put one planet with a sign or house it has nothing to do with."""
    problems = []
    for sent in re.split(r"[.;!?\n]", raw):
        ps = re.findall(r"\{p:(\w+)\}", sent)
        if len(set(ps)) != 1:
            continue
        k = ps[0]
        if k not in rules:
            continue
        for s in set(re.findall(r"\{s:(\w+)\}", sent)):
            if s not in rules[k]["signs"]:
                problems.append(f"Puts {{p:{k}}} with {{s:{s}}}, which does not match the chart: '{sent.strip()[:80]}'")
        for h in set(re.findall(r"\{h:(\d+)\}", sent)):
            if int(h) not in rules[k]["houses"]:
                problems.append(f"Puts {{p:{k}}} with house {{h:{h}}}, which does not match the chart: '{sent.strip()[:80]}'")
    return problems


def render_pack(pack: dict) -> dict:
    """Language pack for chapters: house tags become ordinal words (දසවැනි / 10th)."""
    p = dict(pack)
    p["house_ordinals"] = ORD_SI if pack.get("language") == "si" else ORD_EN
    return p


def to_blocks(text: str) -> list[dict]:
    """Approved chapter text -> blocks for the PDF: '### ' lines are subheadings, other lines paragraphs."""
    blocks = []
    for line in (text or "").splitlines():
        line = line.strip()
        if not line:
            continue
        if line.startswith("###"):
            blocks.append({"h": line.lstrip("#").strip()})
        else:
            blocks.append({"p": line})
    return blocks


SYSTEM = """You write one chapter of a personal astrology book for a professional Sri Lankan astrologer, who will review and edit it before the client sees it. You write as that astrologer: a compassionate, senior Sri Lankan Vedic astrologer speaking directly to the client, in respectful, natural Sinhala (or the language requested), using second-person address (ඔබ).

Hard rules:
1. Use ONLY the facts in the request. Never add a planet position, sign, house, nakshatra, yoga, date, age or number of your own.
2. Every planet, sign, nakshatra, house, date and number you mention MUST be written as its tag exactly as it appears in the request: {p:XX} planet, {s:XXXX} sign, {n:Name} nakshatra, {h:N} house (it is printed as an ordinal word, so write "{h:10} භාවය", never "{h:10} වැනි"), {d:YYYY-MM-DD} date, {y:N} number. Never write planet, sign or nakshatra names, digits or dates as plain text. Sinhala suffixes may follow a tag directly, e.g. {p:Ch}යා, {p:Sa}ගේ.
3. Use only tags listed in allowed_tags. Every tag in required_tags must appear at least once.
4. When you name a planet together with a sign or house in one sentence, it must be the sign or house where that planet is (in the rashi chart, the navamsa or the current transit), a house it rules, or a house it aspects, exactly as given.
5. Each time you mention a placement, yoga, or dasha, the same sentence must say its practical effect on career, finances, family or peace of mind.
6. Never state the future as certain. Sensitive matters (health, marriage, loss, conflict) are written as conditional possibilities inside the relevant dasha window. Never claim to know facts about the client's present life.
7. Vary sentence structure; do not repeat the same sentence pattern across planets or periods; avoid stock phrases.
8. Never mention yourself, software, AI, models or any company. Never mention the client's name, birth date, birth time or birthplace.
9. Format: subheadings on their own line starting with "### "; paragraphs separated by a blank line; no lists, no bold, no other markdown. Do not repeat the chapter title.
10. Length: aim for the length of a full book chapter (roughly 900–1600 words), covering everything in the brief.
11. Output only the chapter text."""
