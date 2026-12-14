import datetime as dt
import json
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
from app import facts  # noqa: E402
from tests.test_sample import B  # noqa: E402

RD = dt.datetime(2020, 2, 5, 12, tzinfo=dt.timezone(dt.timedelta(hours=5.5)))
F = facts.build(B, RD)


def test_no_personal_data():
    text = json.dumps(F, ensure_ascii=False)
    for secret in ("Kavinda", "Wimarshana", "Galle", "1981-11-05", "11:34"):
        assert secret not in text, secret


def test_language_neutral():
    text = json.dumps(F, ensure_ascii=False)
    assert not any("඀" <= ch <= "෿" for ch in text)   # no Sinhala words in facts


def test_current_dasha_matches_sample():
    cur = F["dasha"]["current"]
    assert cur["maha"]["lords"] == ["Gu"]
    assert cur["antar"]["lords"] == ["Gu", "Ch"]
    assert cur["antar"]["start"] == "2019-07-18"


def test_lagna_and_relation():
    assert F["lagna"] == {"sign": "Maka", "lord": "Sa", "lord_house": 9}
    row = next(t for t in F["dasha"]["antardasha_timeline"] if (t["maha"], t["antar"]) == ("Sa", "Bu"))
    assert row["relation"] == "2/12" and row["tense"] == "future"   # Saturn Kanya, Mercury Tula
    assert F["age_band"] == "adult" and F["age_years"] == 38
