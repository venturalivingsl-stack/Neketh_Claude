"""Place search: user-saved places first, then an optional Sri Lanka dataset, then GeoNames cities."""
from __future__ import annotations

import json
import unicodedata
from functools import lru_cache
from pathlib import Path

DATA = Path(__file__).resolve().parent / "data"
USER_FILE = DATA / "places_user.json"
SL_FILE = DATA / "sri_lanka_locations.json"   # optional: drop the Antigravity dataset here


def _norm(s: str) -> str:
    s = unicodedata.normalize("NFKD", s or "").lower()
    return "".join(ch for ch in s if not unicodedata.combining(ch))


def load_user() -> list[dict]:
    if USER_FILE.exists():
        return json.loads(USER_FILE.read_text(encoding="utf-8"))
    return []


def save_user_place(p: dict) -> None:
    items = [x for x in load_user() if _norm(x["name"]) != _norm(p["name"])]
    items.append(p)
    USER_FILE.write_text(json.dumps(items, ensure_ascii=False, indent=1), encoding="utf-8")


@lru_cache(maxsize=1)
def builtin() -> list[dict]:
    out: list[dict] = []
    if SL_FILE.exists():
        for r in json.loads(SL_FILE.read_text(encoding="utf-8")):
            name = r.get("name_en") or r.get("name_si")
            label = f'{r.get("name_en", "")} {r.get("name_si", "")}'.strip()
            out.append({"name": name, "label": label, "country": r.get("country", "Sri Lanka"),
                        "lat": r["lat"], "lon": r["lon"], "tz": r["timezone"], "src": "dataset"})
    import geonamescache
    gc = geonamescache.GeonamesCache(min_city_population=500)
    countries = {k: v["name"] for k, v in gc.get_countries().items()}
    for c in gc.get_cities().values():
        if c["countrycode"] != "LK" and c["population"] < 100000:
            continue
        out.append({"name": c["name"], "label": c["name"], "country": countries.get(c["countrycode"], c["countrycode"]),
                    "lat": round(c["latitude"], 4), "lon": round(c["longitude"], 4), "tz": c["timezone"],
                    "src": "geonames", "pop": c["population"], "lk": c["countrycode"] == "LK"})
    return out


def search(q: str, limit: int = 12) -> list[dict]:
    nq = _norm(q).strip()
    if not nq:
        return []
    scored = []
    for src_rank, pool in ((0, load_user()), (1, builtin())):
        for p in pool:
            n = _norm(p.get("label") or p["name"])
            if n == nq:
                s = 100
            elif n.startswith(nq):
                s = 90
            elif any(w.startswith(nq) for w in n.split()):
                s = 80
            elif nq in n:
                s = 70
            else:
                continue
            s -= src_rank * 5
            if p.get("lk"):
                s += 3
            scored.append((s, p.get("pop", 0), p))
    scored.sort(key=lambda t: (-t[0], -t[1]))
    seen, res = set(), []
    for _, _, p in scored:
        key = (_norm(p["name"]), p["country"])
        if key in seen:
            continue
        seen.add(key)
        res.append(p)
        if len(res) >= limit:
            break
    return res
