"""The dasha chain must be continuous, complete and consistent with the verified sample dates."""
import datetime as dt
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
from app import astro  # noqa: E402
from tests.test_sample import B, C  # noqa: E402

CHAIN = astro.dasha_chain(C, years=80, depth=3)
SECOND = 1 / 86400


def test_levels_continuous_no_gaps():
    for level in (1, 2, 3):
        nodes = astro.flatten(CHAIN, level)
        for a, b in zip(nodes, nodes[1:]):
            assert abs(b.start_jd - a.end_jd) < SECOND, (level, a.lords, b.lords)


def test_children_fill_parent_exactly():
    def walk(n):
        if not n.children:
            return
        if n.start_jd >= C.jd and n.end_jd <= astro.eightieth_birthday_jd(B):
            # periods fully inside the window must have all 9 children summing to the parent
            assert len(n.children) == 9, n.lords
            assert abs(n.children[0].start_jd - n.start_jd) < SECOND
            assert abs(n.children[-1].end_jd - n.end_jd) < SECOND
        for ch in n.children:
            walk(ch)
    for n in CHAIN:
        walk(n)


def test_covers_birth_to_80():
    pr = astro.flatten(CHAIN, 3)
    assert pr[0].start_jd <= C.jd < pr[0].end_jd
    end80 = astro.eightieth_birthday_jd(B)
    assert pr[-1].start_jd < end80 <= pr[-1].end_jd
    assert len(pr) == 440


def test_antardasha_dates_match_sample():
    tz = B.local_dt().tzinfo
    got = {n.lords: astro.jd_to_local(n.start_jd, tz).date() for n in astro.flatten(CHAIN, 2)}
    sample = {("Gu", "Ch"): "2019-07-18", ("Gu", "Ku"): "2020-11-16", ("Gu", "Ra"): "2021-10-23",
              ("Sa", "Bu"): "2027-03-21", ("Sa", "Ke"): "2029-11-28", ("Sa", "Gu"): "2040-09-04"}
    for k, v in sample.items():
        assert abs((got[k] - dt.date.fromisoformat(v)).days) <= 1, (k, got[k], v)


def test_pratyantar_lengths_follow_formula():
    for n in astro.flatten(CHAIN, 3):
        m, a, p = n.lords
        expect = astro.DASHA_YEARS[m] * astro.DASHA_YEARS[a] * astro.DASHA_YEARS[p] / 14400 * astro.DASHA_YEAR_DAYS
        assert abs((n.end_jd - n.start_jd) - expect) < SECOND * 10, n.lords


def test_birth_time_sensitivity():
    s = astro.birth_time_sensitivity(B, 5)
    assert 10 < s < 14          # about 2.4 days per minute for this chart
