"""Minimal data: a log with only a decision and a decided_at timestamp still gets a first result (issue #11)."""
import json
from datetime import datetime, timedelta, timezone

from stampcheck.checks import run_all
from stampcheck.cli import main
from stampcheck.config import load_config
from stampcheck.record import write_rows
from stampcheck.sources import load


def two_columns(path, n=40, gap=12):
    """One person approving every case about every 12 seconds, rejecting one in ten."""
    t = datetime(2026, 12, 1, 9, tzinfo=timezone.utc)
    lines = ["decision,decided_at"] + [
        f"{'rejected' if i % 10 == 9 else 'approved'},{(t + timedelta(seconds=gap * i)).isoformat()}" for i in range(n)]
    path.write_text("\n".join(lines) + "\n")
    return str(path)


def test_decision_and_timestamp_only_runs_and_shows_speed(tmp_path, capsys):
    src = two_columns(tmp_path / "log.csv")
    assert main(["check", "--source", src, "--out", str(tmp_path)]) == 0  # AMBER at most, never RED
    out = capsys.readouterr().out
    assert "Note: No case_id column: using row numbers." in out
    assert "all rows are treated as one reviewer. If several people decide, add a reviewer column" in out
    assert "No reviewer column: the per-reviewer verdict and queue load count everyone as one person" in out
    assert "Most useful column to add next: recommended" in out
    res = json.loads((tmp_path / "result.json").read_text())
    stamp = res["steps"]["default"]["findings"][0]
    assert stamp["check"] == "rubber_stamp" and stamp["verdict"] == "AMBER" and "fast" in stamp["message"]
    assert list(res["reviewers"]) == ["reviewer"]
    assert not any("only the agreement checks run" in m for m in res["not_possible"])  # no contradictory lines


def test_single_reviewer_flag_names_the_reviewer(tmp_path, capsys):
    src = two_columns(tmp_path / "log.csv")
    assert main(["check", "--source", src, "--out", str(tmp_path), "--single-reviewer", "me"]) == 0
    out = capsys.readouterr().out
    assert "all rows are treated as one reviewer (single_reviewer is set)" in out
    assert "No reviewer column: the per-reviewer verdict" not in out
    res = json.loads((tmp_path / "result.json").read_text())
    assert list(res["reviewers"]) == ["me"]
    assert res["next_column"].startswith("recommended")


def test_single_reviewer_in_config_and_ignored_with_a_reviewer_column(tmp_path):
    cfg_file = tmp_path / "stampcheck.yaml"
    cfg_file.write_text('single_reviewer: "me"\n')
    cfg = load_config(str(cfg_file))
    rows, q = load(two_columns(tmp_path / "log.csv"), cfg)
    assert {r["reviewer"] for r in rows} == {"me"} and q["single_reviewer"]
    with_col = tmp_path / "with_reviewer.csv"
    with_col.write_text("decision,reviewer,decided_at\napprove,ann,2026-12-01T09:00:00Z\n"
                        "approve,,2026-12-01T09:01:00Z\n")
    rows, q = load(str(with_col), cfg)
    assert [r["reviewer"] for r in rows] == ["ann", None]  # an empty cell stays empty, as before
    assert "single_reviewer is ignored because the data has a reviewer column." in q["assumptions"]


def test_missing_case_id_column_uses_row_numbers(tmp_path):
    rows, q = load(two_columns(tmp_path / "log.csv", n=3), load_config(auto=False))
    assert [r["case_id"] for r in rows] == ["row-1", "row-2", "row-3"]
    assert "case_id" in q["missing_columns"]
    empty_id = tmp_path / "empty_id.csv"  # a case_id column with an empty cell still skips that row
    empty_id.write_text("case_id,decision,decided_at\nA,approve,2026-12-01T09:00:00Z\n,approve,2026-12-01T09:01:00Z\n")
    rows, q = load(str(empty_id), load_config(auto=False))
    assert [r["case_id"] for r in rows] == ["A"] and q["skipped"] == {"case_id missing": 1}
    assert q["assumptions"][0].startswith("No reviewer column")


def test_full_data_is_unchanged(tmp_path, demo_rows, th):
    db = write_rows(demo_rows, tmp_path / "demo.db")
    rows, q = load(str(db), load_config(auto=False))
    res = run_all(rows, th, q)
    assert q["assumptions"] == [] and not q["single_reviewer"]
    assert res["not_possible"] == [] and res["next_column"] is None
    assert {r["reviewer"] for r in rows} == {r["reviewer"] for r in demo_rows}
