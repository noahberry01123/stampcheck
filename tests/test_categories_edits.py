"""Per-category thresholds (issue #4) and approved-with-changes decisions (issue #5)."""
import json
from datetime import datetime, timedelta, timezone

import pytest

from conftest import verdicts
from stampcheck.checks import run_all
from stampcheck.cli import main
from stampcheck.config import ConfigError, load_config, mini_yaml


def rows(category, reviewer, n=100, seconds=20, edit_every=0, start=datetime(2026, 11, 2, 9, tzinfo=timezone.utc)):
    """Exact timings (opened_at) of `seconds` per case. Agrees with every recommendation, except that every
    edit_every-th recommended approval is approved with changes. One in ten recommendations is a reject."""
    out = []
    for i in range(n):
        opened = start + timedelta(minutes=2 * i)
        rec = "reject" if i % 10 == 5 else "approve"
        dec = "approve_edited" if rec == "approve" and edit_every and i % edit_every == 0 else rec
        out.append({"case_id": f"{category}-{reviewer}-{i}", "recommended": rec, "decision": dec,
                    "reviewer": reviewer, "opened_at": opened, "decided_at": opened + timedelta(seconds=seconds),
                    "notified_at": None, "category": category, "executed": None})
    return out


def rubber(item):
    return next(f for f in item["findings"] if f["check"] == "rubber_stamp")


# ---- #4 per-category thresholds


def test_override_changes_the_verdict_only_for_that_category(th):
    data = rows("toggle_setting", "ann") + rows("refund_over_500", "bo")  # both 20 s per case, never disagree
    before = run_all([dict(r) for r in data], th)
    assert {s: rubber(x)["verdict"] for s, x in before["steps"].items()} == {"toggle_setting": "RED",
                                                                            "refund_over_500": "RED"}
    after = run_all([dict(r) for r in data], th, categories={"refund_over_500": {"max_median_seconds": 10}})
    assert rubber(after["steps"]["refund_over_500"])["verdict"] == "AMBER"  # 20 s is not fast against 10 s
    assert after["steps"]["refund_over_500"]["thresholds"] == {"max_median_seconds": 10}
    assert after["steps"]["toggle_setting"] == before["steps"]["toggle_setting"]  # untouched, no thresholds key
    assert after["reviewers"]["bo"]["thresholds"] == {"max_median_seconds": 10}  # bo only works in that step
    assert verdicts(after)[("reviewers", "ann", "rubber_stamp")] == "RED"


def test_values_not_set_fall_back_to_the_default(tmp_path):
    cfg_file = tmp_path / "stampcheck.yaml"
    cfg_file.write_text("thresholds:\n  default: {seconds: 45, min_cases: 20}\n  queue_max_per_day: 150\n"
                        "  categories:\n    refund_over_500: {seconds: 120}\n    toggle_setting:\n      disagreement: 0.1\n")
    cfg = load_config(str(cfg_file))
    th = cfg["thresholds"]
    assert (th["max_median_seconds"], th["min_cases"], th["queue_max_per_day"]) == (45, 20, 150)
    assert th["max_disagreement_upper"] == 0.05  # not set anywhere: the built-in default
    assert cfg["categories"] == {"refund_over_500": {"max_median_seconds": 120},
                                 "toggle_setting": {"max_disagreement_upper": 0.1}}
    res = run_all(rows("refund_over_500", "bo") + rows("other", "cy"), th, categories=cfg["categories"])
    assert res["steps"]["refund_over_500"]["thresholds"] == {"max_median_seconds": 120}
    assert "thresholds" not in res["steps"]["other"]  # a category that isn't listed uses the default


def test_reviewer_across_categories_with_different_thresholds_uses_the_default(th):
    data = rows("toggle_setting", "ann", n=40) + rows("refund_over_500", "ann", n=40)
    res = run_all(data, th, categories={"refund_over_500": {"max_median_seconds": 120}})
    ann = res["reviewers"]["ann"]
    assert "thresholds" not in ann and "span categories with different thresholds" in ann["thresholds_note"]


def test_bad_category_thresholds_are_config_errors(tmp_path):
    bad = tmp_path / "bad.yaml"
    bad.write_text("thresholds:\n  categories:\n    big: {queue_max_per_day: 10}\n")
    with pytest.raises(ConfigError, match="unknown threshold 'queue_max_per_day' in category 'big'"):
        load_config(str(bad))
    bad.write_text("thresholds:\n  categories:\n    big: {seconds: fast}\n")
    with pytest.raises(ConfigError, match="must be a number"):
        load_config(str(bad))


def test_flow_mappings_without_pyyaml():
    assert mini_yaml("a:\n  b: {seconds: 120, disagreement: 0.1}\n  c: {}\n") == {
        "a": {"b": {"seconds": 120, "disagreement": 0.1}, "c": {}}}


def test_a_category_not_in_the_data_is_reported(th, tmp_path, capsys):
    csv = tmp_path / "r.csv"
    csv.write_text("case_id,decision,reviewer,decided_at,category\n1,approve,ann,2026-11-02T09:00:00Z,refunds\n")
    (tmp_path / "c.yaml").write_text("thresholds:\n  categories:\n    refundz: {seconds: 60}\n")
    main(["check", "--source", str(csv), "--mapping", str(tmp_path / "c.yaml"), "--out", str(tmp_path)])
    assert "Thresholds are set for 'refundz', but the data has no such category" in capsys.readouterr().out


# ---- #5 approved with changes


def test_edits_count_as_disagreement_by_default(th):
    data = rows("refunds", "ann", edit_every=5)  # 20 s per case; edits 10 of 90 approvals
    on = run_all([dict(r) for r in data], th)
    assert rubber(on["steps"]["refunds"])["verdict"] == "AMBER" and on["steps"]["refunds"]["stats"]["disagree"] == 10
    off = run_all([dict(r) for r in data], th, edits_disagree=False)
    assert rubber(off["steps"]["refunds"])["verdict"] == "RED" and off["steps"]["refunds"]["stats"]["disagree"] == 0
    assert on["edits_count_as_disagreement"] is True and off["edits_count_as_disagreement"] is False


def test_edit_rate_is_reported_per_category_and_reviewer(tmp_path, capsys):
    data = rows("refunds", "ann", n=60, edit_every=5) + rows("toggles", "bo", n=60)
    csv = tmp_path / "r.csv"
    edited = {"approve_edited": "edited"}  # a value the user maps
    csv.write_text("case_id,recommended,decision,reviewer,opened_at,decided_at,category\n" + "".join(
        f"{r['case_id']},{r['recommended']},{edited.get(r['decision'], r['decision'])},{r['reviewer']},"
        f"{r['opened_at'].isoformat()},{r['decided_at'].isoformat()},{r['category']}\n" for r in data))
    (tmp_path / "c.yaml").write_text("values:\n  decision:\n    edited: approve_edited\n")
    main(["check", "--source", str(csv), "--mapping", str(tmp_path / "c.yaml"), "--out", str(tmp_path)])
    out = capsys.readouterr().out
    assert "Edited 6 of 54 approvals (11%); disagreement 10%, edits counted as disagreement." in out
    assert "Edited 0 of 54 approvals (0%)" in out  # toggles: zero edits is worth seeing too
    res = json.loads((tmp_path / "result.json").read_text())
    assert res["steps"]["refunds"]["stats"]["edit_rate"] == pytest.approx(6 / 54)
    assert res["reviewers"]["bo"]["stats"]["edited"] == 0
    assert "<th>Edited</th>" in (tmp_path / "report.html").read_text()


def test_edits_option_in_config(tmp_path):
    (tmp_path / "c.yaml").write_text("edits_count_as_disagreement: false\n")
    assert load_config(str(tmp_path / "c.yaml"))["edits_count_as_disagreement"] is False
    (tmp_path / "c.yaml").write_text("edits_count_as_disagreement: sometimes\n")
    with pytest.raises(ConfigError, match="true or false"):
        load_config(str(tmp_path / "c.yaml"))


def test_edited_approvals_count_for_the_duplicate_check(th):
    data = rows("refunds", "ann", n=40, edit_every=5)
    for r in data:
        r["executed"] = 2 if r["decision"] == "approve_edited" else 1 if r["decision"] == "approve" else 0
    dup = next(f for f in run_all(data, th)["steps"]["refunds"]["findings"] if f["check"] == "duplicates")
    assert dup["verdict"] == "RED"


# ---- unchanged without the new features


def test_no_new_keys_or_lines_without_the_new_features(tmp_path, demo_rows, th, capsys):
    res = run_all(demo_rows, th)
    assert "edits_count_as_disagreement" not in res
    assert not any("thresholds" in x or "edit_rate" in x["stats"]
                   for x in [*res["steps"].values(), *res["reviewers"].values()])
    two = tmp_path / "two.csv"
    two.write_text("decision,decided_at\n" + "".join(f"approve,2026-12-01T09:{i:02d}:00Z\n" for i in range(40)))
    main(["check", "--source", str(two), "--out", str(tmp_path)])
    out = capsys.readouterr().out
    assert "Thresholds here" not in out and "Edited" not in out
    assert "Queue overload not checked" in out and "Speed drift not checked" in out  # 0.1.7 minimal-data rules


def test_chart_zone_matches_each_categorys_thresholds(th):
    import re
    from stampcheck.report import _log_x, html

    def zones(result):
        """(zone label, zone width) per chart in the time-vs-disagreement section."""
        out = html(result)
        widths = re.findall(r'<rect x="52" y="[\d.]+" width="([\d.]+)" height="[\d.]+" fill="var\(--zone\)"/>'
                            r'<text [^>]*>([^<]*)</text>', out)
        return [(label, float(w)) for w, label in widths]

    width = lambda s: round(_log_x(s, 52, 640 - 52 - 20) - 52, 1)  # noqa: E731
    data = rows("toggle_setting", "ann", seconds=8) + rows("refund_over_500", "bo", seconds=60)
    plain = run_all([dict(r) for r in data], th)
    assert zones(plain) == [("rubber-stamp zone", width(30))]  # no per-category config: one chart, as in 0.1.7

    res = run_all([dict(r) for r in data], th, categories={"refund_over_500": {"max_median_seconds": 120},
                                                            "toggle_setting": {"max_median_seconds": 5}})
    assert sorted(zones(res)) == [("rubber-stamp zone (120 s, 5%)", width(120)),
                                  ("rubber-stamp zone (5 s, 5%)", width(5))]
    page = html(res)
    assert "<b>Own thresholds (120 s, 5%)</b>: bo" in page and "<b>Own thresholds (5 s, 5%)</b>: ann" in page
