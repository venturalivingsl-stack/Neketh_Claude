"""Regression test: the engine must reproduce the reference chart sheet
(Kavinda Wimarshana, Thu 5 Nov 1981 11:34, Galle 80E13 05N58, UTC+05:30)."""
import datetime as dt
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
from app import astro  # noqa: E402

B = astro.BirthData("Kavinda Wimarshana", dt.date(1981, 11, 5), dt.time(11, 34), "Asia/Colombo",
                    lat=5 + 58 / 60, lon=80 + 13 / 60, city="Galle", country="Sri Lanka")
C = astro.compute(B)


def arcsec(a: str, b: str) -> int:
    f = lambda s: sum(int(x) * m for x, m in zip(s.split(":"), (3600, 60, 1)))
    return abs(f(a) - f(b))


# key, degree, sign, nakshatra, pada, star/sub, dignity, avastha  (from the sample sheet)
SAMPLE = [
    ("Lg", "07:36:23", "Maka", "Uthurusala", 4, "Sy/Ke", "", ""),
    ("Sy", "19:08:27", "Tula", "Saa", 4, "Ra/Ch", "Debil", "Old"),
    ("Ch", "21:30:48", "Maka", "Suvana", 4, "Ch/Sk", "Enemy", "Yth"),
    ("Ku", "15:07:02", "Simh", "Puwapal", 1, "Sk/Sk", "GrtFr", "Ado"),
    ("Bu", "00:43:16", "Tula", "Sitha", 3, "Ku/Bu", "GrtFr", "Inf"),
    ("Gu", "01:54:39", "Tula", "Sitha", 3, "Ku/Ke", "Neutr", "Inf"),
    ("Sk", "06:06:58", "Dhan", "Moola", 2, "Ke/Ra", "Frnd", "Yth"),
    ("Sa", "22:50:46", "Kany", "Hatha", 4, "Ch/Sy", "GrtFr", "Yth"),
    ("Ra", "01:49:54", "Katk", "Punarvasa", 4, "Gu/Ra", "Neutr", "Dd"),
    ("Ke", "01:49:54", "Maka", "Uthurusala", 2, "Sy/Gu", "Neutr", "Dd"),
]


def test_planet_table():
    rows = {r["key"]: r for r in astro.planet_table(C)}
    for key, deg, sign, nak, pada, ss, dig, av in SAMPLE:
        r = rows[key]
        assert arcsec(r["deg"], deg) <= 15, (key, r["deg"], deg)   # within 15 arc-seconds
        assert r["sign_en"] == sign, key
        assert r["nak_en"] == nak, key
        assert r["pada"] == pada, key
        assert f"{r['star']}/{r['sub']}" == ss, (key, r["star"], r["sub"])
        assert r["dignity"] == dig, (key, r["dignity"])
        assert r["avastha"] == av, (key, r["avastha"])


def test_lordship():
    expect = {"Sy": ([8], 10), "Ch": ([7], 1), "Ku": ([4, 11], 8), "Bu": ([6, 9], 10),
              "Gu": ([3, 12], 10), "Sk": ([5, 10], 12), "Sa": ([1, 2], 9)}
    got = {r["key"]: (r["lords"], r["in"]) for r in astro.lordships(C)}
    for k, v in expect.items():
        assert got[k] == v, (k, got[k])


def test_ashtakavarga():
    av = astro.ashtakavarga(C)
    expect = {
        "Lg": [2, 2, 5, 5, 5, 2, 5, 5, 4, 5, 3, 6],
        "Sy": [4, 4, 8, 3, 4, 3, 4, 5, 3, 1, 3, 6],
        "Ch": [5, 4, 4, 5, 4, 3, 6, 3, 3, 5, 3, 4],
        "Ku": [1, 3, 4, 4, 4, 3, 2, 4, 3, 1, 3, 7],
        "Bu": [5, 3, 6, 3, 7, 5, 5, 3, 3, 2, 6, 6],
        "Gu": [4, 6, 4, 5, 6, 4, 5, 7, 2, 6, 5, 2],
        "Sk": [5, 5, 4, 4, 6, 4, 2, 3, 5, 5, 5, 4],
        "Sa": [2, 4, 4, 4, 3, 2, 4, 5, 1, 4, 2, 4],
    }
    for k, row in expect.items():
        assert av["rows"][k] == row, (k, av["rows"][k])
    assert av["sav"] == [26, 29, 34, 28, 34, 24, 28, 30, 20, 24, 27, 33]
    assert av["sav_total"] == 337


def _d(p):
    return p.start.strftime("%Y-%m-%d")


def test_maha_dasha():
    vim = astro.vimshottari(C)
    got = [(p.maha, _d(p)) for p in vim["mahas"][:11]]
    sample = [("Ch", "1973-03-18"), ("Ku", "1983-03-19"), ("Ra", "1990-03-18"), ("Gu", "2008-03-18"),
              ("Sa", "2024-03-17"), ("Bu", "2043-03-18"), ("Ke", "2060-03-17"), ("Sk", "2067-03-18"),
              ("Sy", "2087-03-18"), ("Ch", "2093-03-17"), ("Ku", "2103-03-19")]
    # dates may differ by at most one day where a boundary falls within hours of midnight
    for (gm, gd), (sm, sd) in zip(got, sample):
        assert gm == sm
        diff = abs((dt.date.fromisoformat(gd) - dt.date.fromisoformat(sd)).days)
        assert diff <= 1, (gm, gd, sd)


def test_antar_dasha():
    vim = astro.vimshottari(C)
    when = dt.datetime(2020, 2, 5, tzinfo=dt.timezone(dt.timedelta(hours=5.5)))
    got = [(p.maha, p.antar, _d(p)) for p in astro.antars_from(vim, when, 12)]
    sample = [("Gu", "Ch", "2019-07-18"), ("Gu", "Ku", "2020-11-16"), ("Gu", "Ra", "2021-10-23"),
              ("Sa", "Sa", "2024-03-17"), ("Sa", "Bu", "2027-03-21"), ("Sa", "Ke", "2029-11-28"),
              ("Sa", "Sk", "2031-01-07"), ("Sa", "Sy", "2034-03-09"), ("Sa", "Ch", "2035-02-19"),
              ("Sa", "Ku", "2036-09-19"), ("Sa", "Ra", "2037-10-29"), ("Sa", "Gu", "2040-09-04")]
    for (gm, ga, gd), (sm, sa, sd) in zip(got, sample):
        assert (gm, ga) == (sm, sa)
        diff = abs((dt.date.fromisoformat(gd) - dt.date.fromisoformat(sd)).days)
        assert diff <= 1, (gm, ga, gd, sd)


def test_varga_windows():
    a, b = astro.varga_lagna_window(C, "D9")
    assert abs((a.replace(tzinfo=None) - dt.datetime(1981, 11, 5, 11, 30, 13)).total_seconds()) <= 30
    assert abs((b.replace(tzinfo=None) - dt.datetime(1981, 11, 5, 11, 43, 38)).total_seconds()) <= 30
    a, b = astro.varga_lagna_window(C, "D3")
    assert abs((a.replace(tzinfo=None) - dt.datetime(1981, 11, 5, 11, 3, 23)).total_seconds()) <= 30


def test_bhava_matches_sample():
    bh = astro.sripati_bhava(C)
    # sample Bhava chart: Lg/Ch/Ke 1, Sk 12, Sy/Bu/Gu 10, Sa 9, Ku 8, Ra 7
    assert bh["Ch"] == 1 and bh["Ke"] == 1 and bh["Sk"] == 12
    assert bh["Sy"] == 10 and bh["Bu"] == 10 and bh["Gu"] == 10
    assert bh["Sa"] == 9 and bh["Ku"] == 8 and bh["Ra"] == 7


def test_navamsa_lagna():
    d9 = astro.varga_signs(C, "D9")
    assert astro.SIGN_EN[d9["Lg"]] == "Meen"


def test_same_result_on_worker_thread():
    """Regression: Swiss Ephemeris sidereal mode is per thread; web requests run on worker threads."""
    import threading
    out = {}

    def work():
        out["rows"] = astro.planet_table(astro.compute(B))
    t = threading.Thread(target=work)
    t.start()
    t.join()
    rows = {r["key"]: r for r in out["rows"]}
    assert arcsec(rows["Sy"]["deg"], "19:08:27") <= 15
    assert arcsec(rows["Lg"]["deg"], "07:36:23") <= 15


def test_api_end_to_end():
    from fastapi.testclient import TestClient
    from app.main import app
    cl = TestClient(app)
    r = cl.post("/api/preview", json={"name": "Kavinda", "dob": "1981-11-05", "tob": "11:34:00",
                                      "lat": 5 + 58 / 60, "lon": 80 + 13 / 60, "tz": "Asia/Colombo"})
    assert r.status_code == 200
    rows = {x["key"]: x for x in r.json()["rows"]}
    assert arcsec(rows["Sy"]["deg"], "19:08:27") <= 15
    assert arcsec(rows["Ch"]["deg"], "21:30:48") <= 15
    bad = cl.post("/api/preview", json={"name": "x", "dob": "1990-02-31", "tob": "10:00",
                                        "lat": 6, "lon": 80, "tz": "Asia/Colombo"})
    assert bad.status_code == 422 and bad.json()["detail"]["code"] == "bad_date"
    amb = cl.post("/api/preview", json={"name": "x", "dob": "2021-11-07", "tob": "01:30",
                                        "lat": 40.7, "lon": -74, "tz": "America/New_York"})
    assert amb.status_code == 422 and amb.json()["detail"]["code"] == "ambiguous_time"
