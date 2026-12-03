import csv
import json
import re

from conftest import ROOT
from stampcheck.cli import main

MESSY, MAPPING = ROOT / "examples/messy.csv", ROOT / "examples/mapping.yaml"


def raw_values(column: str) -> set[str]:
    with MESSY.open(encoding="utf-8") as f:
        return {v.strip() for r in csv.DictReader(f, delimiter=";") if (v := (r.get(column) or "").strip())}


NAMES = raw_values("Handled By")  # alex, jordan, kim, sam, taylor
CASE_IDS = raw_values("Ref")


def leaked(text: str, values: set[str]) -> set[str]:
    return {v for v in values if re.search(rf"(?<![\w-]){re.escape(v)}(?![\w-])", text, re.IGNORECASE)}


def check(tmp_path, capsys, *extra: str) -> str:
    main(["check", "--source", str(MESSY), "--mapping", str(MAPPING), "--out", str(tmp_path), *extra])
    return capsys.readouterr().out


def test_pseudonymize_leaves_no_reviewer_names_in_any_output(tmp_path, capsys):
    assert len(NAMES) == 5
    terminal = check(tmp_path, capsys, "--pseudonymize")
    html = (tmp_path / "report.html").read_text(encoding="utf-8")
    result = (tmp_path / "result.json").read_text(encoding="utf-8")
    for out in (terminal, html, result):
        assert not leaked(out, NAMES)
        assert "reviewer-1" in out
    assert set(re.findall(r"reviewer-\d+", result)) == {f"reviewer-{i}" for i in range(1, 6)}


def test_pseudonymize_gives_the_same_person_the_same_code(tmp_path, capsys):
    check(tmp_path / "real", capsys)
    check(tmp_path / "coded", capsys, "--pseudonymize")
    real = json.loads((tmp_path / "real/result.json").read_text())["reviewers"]
    coded = json.loads((tmp_path / "coded/result.json").read_text())["reviewers"]
    # Every reviewer keeps their numbers under a code, so each code stands for exactly one person.
    key = lambda r: (r["stats"]["n"], r["stats"]["disagree"], r["steps"], r["verdict"])  # noqa: E731
    assert sorted(map(key, real.values())) == sorted(map(key, coded.values()))


def test_share_output_has_no_names_case_ids_or_timestamps(tmp_path, capsys):
    for extra in ((), ("--pseudonymize",)):
        check(tmp_path, capsys, *extra)
        assert main(["share", str(tmp_path)]) == 0
        out = capsys.readouterr().out
        assert not leaked(out, NAMES)
        assert not leaked(out, CASE_IDS)
        assert "reviewer-" not in out
        assert not re.search(r"\d{4}-\d{2}-\d{2}|\d{1,2}:\d{2}", out)
        assert "refund_50_to_500: " in out and "Timing source: " in out and "Skipped " in out
        assert out.rstrip().endswith("Safe to share: no reviewer names, case IDs or raw data included.")


def test_share_without_a_result_is_an_input_error(tmp_path, capsys):
    assert main(["share", str(tmp_path / "missing.json")]) == 2
    assert "Run `stampcheck check` first" in capsys.readouterr().err
