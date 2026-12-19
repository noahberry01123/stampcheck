# Changelog

## 0.1.8 (2026-12-20)

Per-category thresholds ([#4](https://github.com/noahberry01123/stampcheck/issues/4)) and approved-with-changes decisions ([#5](https://github.com/noahberry01123/stampcheck/issues/5)).

- **Thresholds per category:** under `thresholds: categories:` in `stampcheck.yaml`, each approval step can have its own `seconds`, `disagreement` and `min_cases`. Unset values and unlisted categories use the default. A category's thresholds are shown in the output, `report.html` and `result.json` when they differ from the default, and the "time per case vs disagreement" chart draws one chart per set of thresholds, each with its own rubber-stamp zone. `thresholds: default:` takes the same short names.
- **Approved with changes:** a new decision value, `approve_edited`. Map your own values to it (e.g. `edited: approve_edited`). By default it counts as disagreement in the rubber-stamp test; set `edits_count_as_disagreement: false` to count it as a plain approval. The edit rate is shown per category and per reviewer, next to the disagreement rate.
- The built-in YAML reader (used without PyYAML) now reads one-line mappings like `{seconds: 120}`.

Results without these settings and without `approve_edited` are unchanged.

## 0.1.7 (2026-12-19)

Run on minimal data: a log with only a decision and a timestamp now gets a first result ([#11](https://github.com/noahberry01123/stampcheck/issues/11)).

- **`case_id` is optional.** Without the column, rows are numbered and the output says so.
- **`--single-reviewer NAME`** (or `single_reviewer: NAME` in `stampcheck.yaml`): one person made every decision. Speed is timed from the gaps between their decisions.
- **No reviewer column and no `recommended` column:** all rows count as one reviewer, and the output says so. Queue overload and speed drift are skipped, because several people deciding would look like one fast person.
- **No reviewer column but a `recommended` column:** nothing is assumed, as before. The output asks for a reviewer column or `--single-reviewer`.
- **Clearer "Not possible" lines:** each names the missing column and what adding it gives, and the output names the most useful column to add next.
- **Docs:** a "Minimum data" section in the README, plus updates to AGENTS.md, llms.txt and the quick start page and PDF.

Results on data with a reviewer column are unchanged.

Earlier versions: see [GitHub Releases](https://github.com/noahberry01123/stampcheck/releases).
