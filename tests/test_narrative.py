"""Narrative step with a fake writing service: privacy, approvals, validation and rendering."""
import datetime as dt
import json
import sys
from pathlib import Path

import pytest

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
from app import facts, narrative  # noqa: E402
from tests.test_sample import B  # noqa: E402

RD = dt.datetime(2020, 2, 5, 12, tzinfo=dt.timezone(dt.timedelta(hours=5.5)))
F = facts.build(B, RD)
CLIENT = {"name": B.name, "city": B.city, "date": B.date, "time": B.time, "lat": B.lat, "lon": B.lon}
GOOD = ("ඔබේ ලග්නය {s:Maka} වන අතර එහි අධිපති {p:Sa} {h:9} වැනි භාවයේ {s:Kany} රාශියේ පිහිටයි. "
        "මෙය වගකීම් හා ඉවසීම තුළින් ක්‍රමයෙන් දියුණුව ලබා දෙන පිහිටීමකි.")


@pytest.fixture
def approved(tmp_path, monkeypatch):
    monkeypatch.setattr(narrative, "APPROVALS", tmp_path / "approvals.json")
    monkeypatch.setattr(narrative, "ENV_FILE", tmp_path / ".env")
    monkeypatch.delenv("GEMINI_API_KEY", raising=False)
    monkeypatch.delenv("GEMINI_MODEL", raising=False)
    for rid in ("lagna.sign.Maka", "lagna.lord_in_house.9", "dignity.GrtFr"):
        narrative.set_approval(rid, True)
    return tmp_path


def test_blocked_until_rules_approved(tmp_path, monkeypatch):
    monkeypatch.setattr(narrative, "APPROVALS", tmp_path / "none.json")
    called = []
    r = narrative.write_section("lagna", F, CLIENT, "si", call=lambda *a: called.append(1) or GOOD)
    assert r["status"] == "blocked" and not called


def test_payload_has_no_personal_data(approved):
    payload, missing = narrative.build_request("lagna", F, "si")
    assert not missing
    text = json.dumps(payload, ensure_ascii=False)
    for s in ("Kavinda", "Galle", "1981", "11:34", "5.97", "80.22"):
        assert s not in text


def test_privacy_guard_blocks_leak(approved):
    payload, _ = narrative.build_request("lagna", F, "si")
    payload["note"] = "client Kavinda born 1981-11-05"
    with pytest.raises(narrative.PrivacyError):
        narrative.privacy_guard(payload, CLIENT)


def test_good_draft_passes_and_renders(approved):
    r = narrative.write_section("lagna", F, CLIENT, "si", call=lambda *a: GOOD)
    assert r["status"] == "ok", r["problems"]
    assert "මකර" in r["text"] and "ශනි" in r["text"] and "{" not in r["text"]


@pytest.mark.parametrize("bad,expect", [
    (GOOD.replace("{h:9}", "{h:10}"), "not in the fact list"),
    (GOOD + " {p:Gu} ද බලවත්ය.", "not in the fact list"),
    (GOOD + " 2027 දී රැකියා වෙනසක්.", "without a tag"),
    (GOOD + " ගුරු ග්‍රහයාද සහාය වේ.", "without a tag"),
    (GOOD + " ඔබ අනිවාර්යයෙන්ම ධනවත් වේ.", "certain"),
    (GOOD.replace("{s:Kany}", "කන්‍යා"), "required fact"),
])
def test_validator_rejects(approved, bad, expect):
    pack = narrative.lang("si")
    payload, _ = narrative.build_request("lagna", F, "si")
    probs = narrative.validate(bad, payload, pack)
    assert any(expect in p for p in probs), probs


def test_retry_then_manual(approved):
    calls = []

    def fake(system, messages, settings):
        calls.append(len(messages))
        return GOOD + " 2027"           # always has an untagged number
    r = narrative.write_section("lagna", F, CLIENT, "si", call=fake)
    assert r["status"] == "needs_manual" and len(calls) == 3
    assert calls == [1, 3, 5]           # each retry includes the problems found


def test_words_like_teachers_are_not_planets(approved):
    pack = narrative.lang("si")
    payload, _ = narrative.build_request("lagna", F, "si")
    assert narrative.validate(GOOD + " ගුරුවරුන්ට ගෞරව කරන්න.", payload, pack) == []


def test_changed_wording_needs_new_approval(approved, monkeypatch):
    rules = narrative.load_rules()
    assert rules["lagna.sign.Maka"]["approved"]
    data = json.loads(narrative.RULES.read_text(encoding="utf-8"))
    for r in data["rules"]:
        if r["id"] == "lagna.sign.Maka":
            r["meaning"] += " Changed."
    tmp = approved / "meanings.json"
    tmp.write_text(json.dumps(data, ensure_ascii=False), encoding="utf-8")
    monkeypatch.setattr(narrative, "RULES", tmp)
    assert not narrative.load_rules()["lagna.sign.Maka"]["approved"]


def test_english_pack_renders():
    pack = narrative.lang("en")
    assert narrative.render_tags("{s:Maka} and {p:Sa} on {d:2027-03-21}", pack) == \
        "Capricorn (Makara) and Saturn on 21 March 2027"
