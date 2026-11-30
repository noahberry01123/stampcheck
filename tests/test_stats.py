from datetime import datetime, timedelta, timezone

import pytest

from stampcheck.checks import AMBER, GREEN, GREY, fmt_s, rubber_stamp, signs, stats, wilson_lower, wilson_upper


def timed(seconds: list[float]) -> list[dict]:
    """One reviewer, exact timings (opened_at), always agreeing with the system."""
    t0 = datetime(2026, 10, 1, 9, tzinfo=timezone.utc)
    return [{"case_id": f"C-{i}", "recommended": "approve", "decision": "approve", "reviewer": "r",
             "opened_at": t0 + timedelta(hours=i), "decided_at": t0 + timedelta(hours=i, seconds=s),
             "notified_at": None, "category": "default", "executed": None} for i, s in enumerate(seconds)]


def test_wilson_lower_mirrors_upper():
    assert wilson_lower(21, 30) == pytest.approx(1 - wilson_upper(9, 30))
    assert wilson_lower(0, 0) == 0.0


def test_fast_needs_95_percent_evidence_not_just_a_median_under_30s(th):
    # 21 of 30 cases under 30 s: 95% sure most cases are under it. 20 of 30: median under 30 s, but not proven.
    assert signs(stats(timed([5] * 21 + [60] * 9), th), th)[1] is True
    assert signs(stats(timed([5] * 20 + [60] * 10), th), th)[1] is None


def test_slow_needs_95_percent_evidence_too(th):
    assert signs(stats(timed([120] * 30), th), th)[1] is False
    assert signs(stats(timed([5] * 14 + [60] * 16), th), th)[1] is None  # median over 30 s, but not proven


def test_borderline_speed_no_longer_gives_a_warning(th):
    # Median just under 30 s on 30 cases used to count as "fast" (AMBER). Now it isn't proven, so no sign is confirmed.
    f = rubber_stamp(timed([5] * 16 + [60] * 14), th)
    assert f["verdict"] == GREEN and "No warning sign confirmed" in f["message"]
    assert rubber_stamp(timed([5] * 30), th)["verdict"] == AMBER  # clearly fast: still a warning sign


def test_wilson_known_values():
    assert wilson_upper(1, 219) == pytest.approx(0.0254, abs=5e-4)
    assert wilson_upper(0, 90) == pytest.approx(0.041, abs=5e-4)


def test_wilson_edges():
    assert wilson_upper(0, 0) == 1.0
    assert wilson_upper(10, 10) == 1.0
    assert wilson_upper(5, 100) > 0.05  # 5% observed is not "below 5%" once uncertainty is counted


def test_fmt_seconds():
    assert fmt_s(6) == "6 s"
    assert fmt_s(120) == "2 min"
    assert fmt_s(92) == "1 min 32 s"
    assert fmt_s(None) == "n/a"


def test_too_few_cases_is_grey_not_green(demo_rows, th):
    kim = [r for r in demo_rows if r["reviewer"] == "kim"]
    assert rubber_stamp(kim, th)["verdict"] == GREY
