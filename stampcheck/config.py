"""Tool name, data model constants, default thresholds, and config-file loading (YAML or JSON)."""
from __future__ import annotations

import json
from pathlib import Path

NAME = "stampcheck"  # the command and package name (also rename the package folder and pyproject.toml)
BRAND = "StampCheck"  # the product name wherever it appears in prose
VERSION = "0.1.8"
CONFIG_FILE = f"{NAME}.yaml"
DB_FILE = f"{NAME}.db"
ENV_PATH = f"{NAME.upper()}_PATH"

FIELDS = ("case_id", "recommended", "decision", "reviewer", "opened_at", "decided_at",
          "notified_at", "category", "executed")
RECOMMENDATIONS = ("approve", "reject")
DECISIONS = ("approve", "reject", "escalate", "timeout_approve", "timeout_reject", "approve_edited")
DECIDED = ("approve", "reject", "escalate", "approve_edited")  # a human decided; timeouts are not decisions

THRESHOLDS: dict[str, float] = {
    "min_cases": 30,
    "max_disagreement_upper": 0.05,
    "max_median_seconds": 30,
    "max_gap_seconds": 1800,
    "drift_recent_days": 14,
    "drift_baseline_days": 28,
    "drift_change": 0.5,
    "logging_dominant_share": 0.99,
    "logging_min_second_value": 5,
    "queue_max_per_day": 200,
}
# Short names for the thresholds that can be set per category, under thresholds: default: and categories:
SHORT_THRESHOLDS = {"seconds": "max_median_seconds", "disagreement": "max_disagreement_upper", "min_cases": "min_cases"}
PER_CATEGORY = tuple(SHORT_THRESHOLDS.values())
KEYS = {"thresholds", "columns", "values", "timezone", "csv_delimiter", "single_reviewer",
        "edits_count_as_disagreement",
        "pseudonymize_salt"}  # no longer used; still accepted so configs from 0.1.5 and earlier load


class ConfigError(Exception):
    """A bad config or mapping file. The message is shown to the user (exit code 2)."""


def load_config(path: str | None = None, auto: bool = True) -> dict:
    """Defaults merged with `path`, or with ./stampcheck.yaml if it exists and `auto` is set."""
    cfg: dict = {"thresholds": dict(THRESHOLDS), "columns": {}, "values": {}, "timezone": "UTC",
                 "csv_delimiter": None, "single_reviewer": None, "categories": {},
                 "edits_count_as_disagreement": True, "path": None}
    if path is None:
        if not (auto and Path(CONFIG_FILE).is_file()):
            return cfg
        path = CONFIG_FILE
    p = Path(path)
    if not p.is_file():
        raise ConfigError(f"config file not found: {path}")
    data = _parse(p)
    if unknown := set(data) - KEYS:
        raise ConfigError(f"{p}: unknown keys {sorted(unknown)}; allowed: {sorted(KEYS)}")
    th = dict(data.get("thresholds") or {})
    default, categories = th.pop("default", None) or {}, th.pop("categories", None) or {}
    for where, block in (("thresholds", th), ("thresholds: default", default)):
        if not isinstance(block, dict):
            raise ConfigError(f"{p}: {where} must be key: value pairs")
        for k, v in block.items():
            name = _threshold(p, where, k, v, THRESHOLDS)
            cfg["thresholds"][name] = v
    if not isinstance(categories, dict):
        raise ConfigError(f"{p}: thresholds: categories must map category names to thresholds")
    for cat, block in categories.items():
        if not isinstance(block, dict):
            raise ConfigError(f"{p}: thresholds for category {cat!r} must be key: value pairs, e.g. {{seconds: 120}}")
        cfg["categories"][str(cat)] = {_threshold(p, f"category {cat!r}", k, v, PER_CATEGORY): v
                                       for k, v in block.items()}
    edits = data.get("edits_count_as_disagreement")
    if edits is not None:
        if not isinstance(edits, bool):
            raise ConfigError(f"{p}: edits_count_as_disagreement must be true or false, got {edits!r}")
        cfg["edits_count_as_disagreement"] = edits
    for f, col in (data.get("columns") or {}).items():
        if f not in FIELDS:
            raise ConfigError(f"{p}: unknown field {f!r} under columns; allowed: {', '.join(FIELDS)}")
        cfg["columns"][f] = None if col in (None, {}) else str(col)
    allowed = {"recommended": RECOMMENDATIONS, "decision": DECISIONS}
    for f, mapping in (data.get("values") or {}).items():
        if f not in allowed:
            raise ConfigError(f"{p}: values can be mapped for recommended and decision, not {f!r}")
        cfg["values"][f] = {}
        for raw, canon in (mapping or {}).items():
            if str(canon).strip().lower() not in allowed[f]:
                raise ConfigError(f"{p}: {f} value {raw!r} maps to {canon!r}; must be one of {', '.join(allowed[f])}")
            cfg["values"][f][str(raw).strip().lower()] = str(canon).strip().lower()
    for k in ("timezone", "csv_delimiter", "single_reviewer"):
        if data.get(k) not in (None, {}):
            cfg[k] = str(data[k])
    cfg["path"] = str(p)
    return cfg


def _threshold(p: Path, where: str, k: str, v, allowed) -> str:
    """The canonical name of threshold k (short names like seconds are accepted), after checking its value."""
    name = SHORT_THRESHOLDS.get(k, k)
    if name not in allowed:
        short = ", ".join(SHORT_THRESHOLDS)
        raise ConfigError(f"{p}: unknown threshold {k!r} in {where}; allowed: "
                          + (f"{short} (or {', '.join(PER_CATEGORY)})" if allowed is PER_CATEGORY
                             else f"{sorted(THRESHOLDS)}, or {short}"))
    if isinstance(v, bool) or not isinstance(v, (int, float)):
        raise ConfigError(f"{p}: threshold {k} in {where} must be a number, got {v!r}")
    return name


def _parse(p: Path) -> dict:
    text = p.read_text(encoding="utf-8")
    try:
        if p.suffix.lower() == ".json":
            data = json.loads(text)
        else:
            try:
                import yaml
            except ImportError:
                data = mini_yaml(text)
            else:
                data = yaml.safe_load(text)
    except ConfigError:
        raise
    except Exception as e:  # any parser error becomes a readable input error
        raise ConfigError(f"could not read {p}: {e}") from None
    if data is None:
        return {}
    if not isinstance(data, dict):
        raise ConfigError(f"{p}: expected key: value pairs at the top level")
    return data


def mini_yaml(text: str) -> dict:
    """The YAML subset our config uses (nested mappings of scalars), so PyYAML stays optional."""
    root: dict = {}
    stack: list[tuple[int, dict]] = [(-1, root)]
    for n, raw in enumerate(text.splitlines(), 1):
        line = _strip_comment(raw)
        if not line.strip():
            continue
        indent = len(line) - len(line.lstrip(" "))
        key, rest = _split_key(line.strip(), n)
        while indent <= stack[-1][0]:
            stack.pop()
        parent = stack[-1][1]
        if rest.strip():
            parent[key] = _scalar(rest)
        else:
            parent[key] = {}
            stack.append((indent, parent[key]))
    return root


def _strip_comment(line: str) -> str:
    quote = None
    for i, ch in enumerate(line):
        if quote:
            quote = None if ch == quote else quote
        elif ch in "'\"":
            quote = ch
        elif ch == "#" and (i == 0 or line[i - 1].isspace()):
            return line[:i].rstrip()
    return line.rstrip()


def _split_key(s: str, n: int) -> tuple[str, str]:
    if s[0] in "'\"" and (end := s.find(s[0], 1)) > 0 and s[end + 1:end + 2] == ":":
        return s[1:end], s[end + 2:]
    if ": " in s:
        key, rest = s.split(": ", 1)
        return key.strip(), rest
    if s.endswith(":"):
        return s[:-1].strip(), ""
    raise ConfigError(f"line {n}: expected 'key: value', got {s!r}")


def _scalar(s: str):
    s = s.strip()
    if s.startswith("{") and s.endswith("}"):  # a one-line mapping: {seconds: 120, min_cases: 20}
        pairs = [part.split(":", 1) for part in s[1:-1].split(",") if part.strip()]
        if any(len(kv) != 2 for kv in pairs):
            raise ConfigError(f"expected {{key: value, ...}}, got {s!r}")
        return {_scalar(k): _scalar(v) for k, v in pairs}
    if len(s) >= 2 and s[0] == s[-1] and s[0] in "'\"":
        return s[1:-1]
    if s.lower() in ("null", "~"):
        return None
    if s.lower() in ("true", "false"):
        return s.lower() == "true"
    for cast in (int, float):
        try:
            return cast(s)
        except ValueError:
            pass
    return s


INIT_TEMPLATE = """\
# {name} config, written by `{name} init`. Every key is optional.
# `{name} check` reads ./{config} automatically, or pass --config FILE (alias: --mapping).

# Thresholds. All of them are printed in every report.
thresholds:
  min_cases: 30                 # an arbitrary floor: fewer decided cases than this get no verdict (GREY)
  max_disagreement_upper: 0.05  # sign 1 (a policy choice): 95% upper bound on the disagreement rate is below this
  max_median_seconds: 30        # sign 2 (a policy choice): 95% sure more than half the cases took less than this
  max_gap_seconds: 1800         # without opened_at: gaps between a reviewer's decisions longer than this are breaks
  drift_recent_days: 14         # drift compares the most recent N days...
  drift_baseline_days: 28       # ...with the N days before that
  drift_change: 0.5             # time per case falling by 50% or more counts as a trend
  logging_dominant_share: 0.99  # one value on 99%+ of rows looks hard-coded
  logging_min_second_value: 5   # so does a second value seen fewer than 5 times
  queue_max_per_day: 200        # decided cases per reviewer per working day
  # Per approval step (category). Values not set here use the ones above. Short names: seconds
  # (max_median_seconds), disagreement (max_disagreement_upper) and min_cases; only these three.
  # categories:
  #   refund_over_500: {{seconds: 120}}   # multi-step actions take longer to read
  #   toggle_setting: {{seconds: 5}}      # one-click checks are quick even when careful

# Which column in your data holds each field. Columns with common names are found automatically, and
# the check prints the mapping it used. Set a field to null if your data does not have it.
# The minimum is what was decided (decision) and when (decided_at). Without case_id, rows are numbered.
# Without reviewer, all rows count as one reviewer. Without recommended (what the system proposed),
# only the speed checks run. opened_at is optional, but it makes the timings exact.
columns:
  # case_id: ticket_id
  # recommended: ai_suggestion     # what the system proposed
  # decision: final_status         # what the human did
  # reviewer: handled_by
  # opened_at: first_opened_at     # when the reviewer opened the case: makes timings exact
  # decided_at: closed_at
  # notified_at: queued_at
  # category: refund_band          # approval step or category; each one gets its own verdict
  # executed: times_executed       # how many times the approved action actually ran

# Your values -> canonical values. Recognised without mapping: approve, approved, accept, accepted,
# reject, rejected, deny, denied, decline, declined, escalate, escalated, timeout_approve, timeout_reject.
# Any other value is listed in the output and its rows are skipped until you map it here.
values:
  recommended:
    # "REFUND": approve
    # "NO_REFUND": reject
  decision:
    # "AUTO_APPROVED_SLA": timeout_approve   # nobody reviewed it before the deadline, approved anyway
    # "AUTO_REJECTED_SLA": timeout_reject

timezone: UTC                  # applied to timestamps that have no offset
csv_delimiter: null            # detected automatically; set ";" or "tab" to force it
# single_reviewer: "me"        # no reviewer column and one person makes every decision: use this name

# A decision of approve_edited (approved with changes) counts as disagreeing with the system's
# recommendation: the reviewer changed something, so they didn't just stamp it. Set false to count
# an edited approval as a plain approve. Map your own values under values: decision:, e.g. edited: approve_edited.
edits_count_as_disagreement: true
"""


def init_text() -> str:
    return INIT_TEMPLATE.format(name=NAME, config=CONFIG_FILE)
