"""Language-neutral fact list: the only thing the narrative step is allowed to see.

Contains codes and numbers, never words of any language, and never the client's
name, birth date or birth place."""
from __future__ import annotations

import datetime as dt

from . import astro, report

SCHEMA = "facts/1"


def _relation(a_sign: int, b_sign: int) -> str:
    """House relationship between two planets, counted both ways (e.g. '6/8', '5/9', '1/1')."""
    d = (b_sign - a_sign) % 12 + 1
    back = (a_sign - b_sign) % 12 + 1
    lo, hi = sorted((d, back))
    return f"{lo}/{hi}"


def _age_band(years: float) -> str:
    if years < 18:
        return "child"
    if years < 23:
        return "student"
    if years < 60:
        return "adult"
    return "senior"


def build(b: astro.BirthData, report_date: dt.datetime) -> dict:
    c = astro.compute(b)
    tz = b.local_dt().tzinfo
    rd_local = report_date.astimezone(tz)
    rd_jd = c.jd + (rd_local - b.local_dt()).total_seconds() / 86400
    lag = astro.sign_of(c.lon["Lg"])
    signs = {k: astro.sign_of(v) for k, v in c.lon.items()}

    planets = []
    lords = {L["key"]: L["lords"] for L in astro.lordships(c)}
    for r in astro.planet_table(c):
        k = r["key"]
        item = {"planet": k, "sign": r["sign_en"], "degree": r["deg"], "nakshatra": r["nak_en"], "pada": r["pada"]}
        if k != "Lg":
            item.update({"house": astro.house_of(c, k), "dignity": r["dignity"], "avastha": r["avastha"],
                         "retrograde": r["retro"], "combust": report.is_combust(c, k),
                         "rules_houses": lords.get(k, [])})
        planets.append(item)

    chain = astro.dasha_chain(c, years=80, depth=3)

    def iso(jd):
        return astro.jd_to_local(jd, tz).date().isoformat()

    timeline = []
    for a in astro.flatten(chain, 2):
        m, s = a.lords
        timeline.append({
            "maha": m, "antar": s, "start": "birth" if a.start_jd < c.jd else iso(a.start_jd), "end": iso(a.end_jd),
            "maha_house": (signs[m] - lag) % 12 + 1, "antar_house": (signs[s] - lag) % 12 + 1,
            "relation": _relation(signs[m], signs[s]),
            "tense": "past" if a.end_jd <= rd_jd else ("current" if a.start_jd <= rd_jd else "future"),
        })

    current = {}
    for level, name in ((1, "maha"), (2, "antar"), (3, "pratyantar")):
        for n in astro.flatten(chain, level):
            if n.start_jd <= rd_jd < n.end_jd:
                current[name] = {"lords": list(n.lords), "start": "birth" if n.start_jd < c.jd else iso(n.start_jd),
                                 "end": iso(n.end_jd)}

    age = (rd_jd - c.jd) / 365.2425
    return {
        "schema": SCHEMA,
        "report_date": rd_local.date().isoformat(),
        "age_years": int(age),
        "age_band": _age_band(age),
        "conventions": {"ayanamsa": "Lahiri", "nodes": "true", "houses": "whole_sign",
                        "dasha_year_days": astro.DASHA_YEAR_DAYS},
        "lagna": {"sign": astro.SIGN_EN[lag], "lord": astro.SIGN_LORD[lag],
                  "lord_house": astro.house_of(c, astro.SIGN_LORD[lag])},
        "planets": planets,
        "dasha": {"current": current, "antardasha_timeline": timeline,
                  "birth_time_sensitivity_days_per_5_min": round(astro.birth_time_sensitivity(b, 5), 1)},
    }
