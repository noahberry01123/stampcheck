"""The checks. Each returns a finding: a verdict (GREEN / AMBER / RED / GREY) and one plain sentence."""
from __future__ import annotations

import json
import math
from collections import Counter, defaultdict
from collections.abc import Callable
from datetime import datetime, time, timedelta, timezone
from statistics import median

from .config import DECIDED, NAME, VERSION

GREEN, AMBER, RED, GREY = "GREEN", "AMBER", "RED", "GREY"
RANK = {GREY: 0, GREEN: 1, AMBER: 2, RED: 3}
Z = 1.96  # 95% interval


def wilson_upper(k: int, n: int, z: float = Z) -> float:
    """Upper end of the Wilson score interval for k events in n trials."""
    if n == 0:
        return 1.0
    p = k / n
    centre = p + z * z / (2 * n)
    margin = z * math.sqrt(p * (1 - p) / n + z * z / (4 * n * n))
    return min(1.0, (centre + margin) / (1 + z * z / n))


def wilson_lower(k: int, n: int, z: float = Z) -> float:
    """Lower end of the Wilson score interval (the interval is symmetric under swapping events and non-events)."""
    return 1.0 - wilson_upper(n - k, n, z)


def fmt_s(s: float | None) -> str:
    if s is None:
        return "n/a"
    if s < 60:
        return f"{s:.0f} s"
    if s < 3600:
        m, sec = divmod(round(s), 60)
        return f"{m} min {sec} s" if sec else f"{m} min"
    return f"{s / 3600:.1f} h"


def pct(x: float | None) -> str:
    return "n/a" if x is None else f"{x:.0%}" if x >= 0.1 or x == 0 else f"{x:.1%}"


# Where time per case comes from. opened_at is exact; the other two can only overstate the real time.
SOURCES = {"opened_at": "opened_at (exact, the most precise)",
           "notified_at": "notified_at to decided_at (an upper bound)",
           "gaps": "gaps between consecutive decisions (an upper bound)"}
ESTIMATED = " Estimated from decision timestamps. Add opened_at logging for exact timings."


def annotate_gaps(rows: list[dict], th: dict) -> None:
    """gap_s on each decided row: seconds since the same reviewer's previous decision. A reviewer can't
    have spent longer than that on the case, so it is an upper bound. Longer gaps are breaks: left out."""
    for rs in group([r for r in rows if r["reviewer"] and r["decision"] in DECIDED], "reviewer").values():
        rs.sort(key=lambda r: r["decided_at"])
        rs[0]["gap_s"] = None
        for prev, cur in zip(rs, rs[1:]):
            gap = (cur["decided_at"] - prev["decided_at"]).total_seconds()
            cur["gap_s"] = gap if gap <= th["max_gap_seconds"] else None


def compared(r: dict) -> str:
    """The decision as compared with the recommendation. An edited approval disagrees (the reviewer changed
    something), unless edits_count_as_disagreement is false: then run_all marks it to count as a plain approve."""
    return "approve" if r["decision"] == "approve_edited" and r.get("edit_agrees") else r["decision"]


def edit_stats(rows: list[dict]) -> dict:
    """Edited approvals out of all approvals by a human, reported next to the disagreement rate."""
    approvals = [r for r in rows if r["decision"] in ("approve", "approve_edited")]
    edited = sum(r["decision"] == "approve_edited" for r in approvals)
    return {"approvals": len(approvals), "edited": edited, "edit_rate": edited / len(approvals) if approvals else None}


def stats(rows: list[dict], th: dict, source: str | None = None) -> dict:
    """Disagreement and time per case for the cases a human actually decided. The timing source is
    opened_at when there is enough of it, otherwise whichever upper-bound estimate is tighter."""
    decided = [r for r in rows if r["decision"] in DECIDED]
    n = len(decided)
    known = [r for r in decided if r["recommended"]]
    k = sum(compared(r) != r["recommended"] for r in known)
    times = {"opened_at": [(r["decided_at"] - r["opened_at"]).total_seconds() for r in decided if r["opened_at"]],
             "notified_at": [t for r in decided if r["notified_at"]
                             and (t := (r["decided_at"] - r["notified_at"]).total_seconds()) >= 0],
             "gaps": [r["gap_s"] for r in decided if r.get("gap_s") is not None]}
    if source is None:
        exact = times["opened_at"]
        if len(exact) >= th["min_cases"] or (exact and len(exact) == n):
            source = "opened_at"
        else:
            options = [(median(v), src) for src, v in times.items() if src != "opened_at" and len(v) >= th["min_cases"]]
            source = min(options)[1] if options else None
    sample = times[source] if source else []
    return {"n": n, "disagree": k, "rate": k / len(known) if known else None,
            "upper": wilson_upper(k, len(known)) if known else None,
            "median_s": median(sample) if sample else None, "timed": len(sample),
            "under": sum(t < th["max_median_seconds"] for t in sample), "source": source}


def signs(s: dict, th: dict) -> tuple[bool | None, bool | None] | None:
    """(agrees almost always, decides fast). Each is None when the data can't tell; None overall if too few cases.
    Both signs need 95% evidence from the same Wilson interval: on the disagreement rate, and on the share of
    cases decided under the time threshold (more than half under it means the median is under it).
    An upper-bound timing under the threshold is reliable evidence of speed; above it, it proves nothing."""
    if s["n"] < th["min_cases"]:
        return None
    agree = None if s["upper"] is None else s["upper"] < th["max_disagreement_upper"]
    if not s["timed"]:
        return agree, None
    if wilson_lower(s["under"], s["timed"]) > 0.5:
        return agree, True
    if s["source"] == "opened_at" and wilson_upper(s["under"], s["timed"]) < 0.5:
        return agree, False
    return agree, None


def finding(check: str, verdict: str, message: str, **data) -> dict:
    return {"check": check, "verdict": verdict, "message": message, "data": data}


def timing(s: dict) -> str:
    if s["source"] == "opened_at":
        return f"median {fmt_s(s['median_s'])} from opening to decision"
    if s["source"]:
        return f"median at most {fmt_s(s['median_s'])} per case, from {SOURCES[s['source']]}"
    return "no timestamps to estimate speed from"


def rubber_stamp(rows: list[dict], th: dict) -> dict:
    s = stats(rows, th)
    n, k, minc = s["n"], s["disagree"], th["min_cases"]
    if n < minc:
        return finding("rubber_stamp", GREY, f"Only {n} decided cases; at least {minc} are needed to judge.", **s)
    agree, fast = signs(s, th)
    agreed, rate, when = f"agreed with the system on {n - k} of {n} decided cases", pct(s["rate"]), timing(s)
    # agree is False either because they really disagree often, or because there are too few cases to be sure
    unsure = s["rate"] is not None and s["rate"] < th["max_disagreement_upper"]
    disagrees = (f"{agreed}, but that is too few cases to rule out a disagreement rate up to {pct(s['upper'])}"
                 if unsure else f"disagrees with the system on {rate} of cases")
    no_rec = "Agreement can't be checked without the system's recommendation."
    if agree and fast:
        verdict, msg = RED, f"Looks like rubber-stamping: {agreed}, {when}."
    elif agree and fast is False:
        verdict, msg = AMBER, f"One warning sign: {agreed}, but a {when} suggests the cases are being read."
    elif agree:
        verdict, msg = AMBER, f"One warning sign: {agreed}. Speed can't be confirmed ({when})."
    elif agree is False and fast:
        verdict, msg = AMBER, (f"One warning sign: fast ({when}). It {disagrees}." if unsure else
                               f"One warning sign: fast ({when}), but still {disagrees}.")
    elif agree is False:
        verdict, msg = GREEN, (f"No warning sign confirmed: {disagrees} ({when})." if unsure else
                               f"Engaged: {disagrees} ({when}).")
    elif fast:
        verdict, msg = AMBER, f"One warning sign: fast ({when}). {no_rec}"
    elif fast is False:
        verdict, msg = GREEN, f"Not fast ({when}). {no_rec}"
    else:
        verdict, msg = GREY, f"Can't judge: no recommendation to compare against and no reliable timing ({when})."
    return finding("rubber_stamp", verdict, msg + ("" if s["source"] == "opened_at" else ESTIMATED), **s)


def weeks(days: float) -> str:
    return f"{days // 7:g} weeks" if days % 7 == 0 else f"{days:g} days"


def drift(rows: list[dict], th: dict, end: datetime) -> dict:
    """Last drift_recent_days vs the drift_baseline_days before, both ending at `end`, same timing source."""
    src = stats(rows, th)["source"]
    recent_from = end - timedelta(days=th["drift_recent_days"])
    base_from = recent_from - timedelta(days=th["drift_baseline_days"])
    a = stats([r for r in rows if base_from <= r["decided_at"] < recent_from], th, src)
    b = stats([r for r in rows if r["decided_at"] >= recent_from], th, src)
    span = f"the last {weeks(th['drift_recent_days'])} vs the {weeks(th['drift_baseline_days'])} before"
    minc = th["min_cases"]
    if min(a["n"], b["n"]) < minc:
        return finding("drift", GREY, f"Not enough cases to compare {span} ({b['n']} vs {a['n']}; "
                                      f"need {minc} in each).", baseline=a, recent=b)
    est = "" if src == "opened_at" else " (estimated)"
    trends = []
    if min(a["timed"], b["timed"]) >= minc and b["median_s"] <= a["median_s"] * (1 - th["drift_change"]):
        trends.append(f"time per case went from {fmt_s(a['median_s'])} to {fmt_s(b['median_s'])}{est}")
    if a["rate"] is not None and b["upper"] < a["rate"]:
        trends.append(f"disagreement fell from {pct(a['rate'])} to {pct(b['rate'])}")
    trend = " and ".join(trends)
    sa, sb = signs(a, th), signs(b, th)
    zone_a, zone_b = sa == (True, True), sb == (True, True)
    if zone_b and False in sa:
        return finding("drift", RED, f"Drifted into the rubber-stamp zone: {trend or 'now agrees and decides fast'}"
                                     f" ({span}).", baseline=a, recent=b)
    if zone_b and not zone_a:
        return finding("drift", RED, f"In the rubber-stamp zone over the last {weeks(th['drift_recent_days'])}. "
                                     "The earlier period can't be compared reliably.", baseline=a, recent=b)
    if trend and not zone_b:
        return finding("drift", AMBER, f"Trending toward rubber-stamping: {trend} ({span}), not in the "
                                       "rubber-stamp zone yet.", baseline=a, recent=b)
    if zone_a and zone_b:
        return finding("drift", GREEN, "No change: already in the rubber-stamp zone in both periods.",
                       baseline=a, recent=b)
    rates = f", disagreement {pct(a['rate'])} then {pct(b['rate'])}" if a["rate"] is not None else ""
    return finding("drift", GREEN, f"Stable: median {fmt_s(a['median_s'])} then {fmt_s(b['median_s'])} per case{est}"
                                   f"{rates} ({span}).", baseline=a, recent=b)


def timeouts(rows: list[dict], th: dict) -> dict:
    hits = sorted(r["decided_at"] for r in rows if r["decision"] == "timeout_approve")
    total = sum(r["decision"].startswith("timeout") for r in rows)
    if not hits:
        msg = f"No timeouts ended in approval ({total} timed out, all rejected)." if total else "No timeouts."
        return finding("timeouts", GREEN, msg, count=0, total=total)
    when = f"between {hits[0]:%Y-%m-%d %H:%M} and {hits[-1]:%Y-%m-%d %H:%M} UTC" if len(hits) > 1 \
        else f"at {hits[0]:%Y-%m-%d %H:%M} UTC"
    return finding("timeouts", RED, f"{len(hits)} cases nobody reviewed before the deadline were approved "
                                    f"anyway, {when}.", count=len(hits), total=total)


def duplicates(rows: list[dict], th: dict) -> dict:
    if all(r["executed"] is None for r in rows):
        return finding("duplicates", GREY, "No executed column: duplicate-execution check not possible.")
    runs: Counter = Counter()
    approved = set()
    for r in rows:
        runs[r["case_id"]] += r["executed"] or 0
        if r["decision"] in ("approve", "approve_edited", "timeout_approve"):
            approved.add(r["case_id"])
    dups = sorted(((c, n) for c, n in runs.items() if c in approved and n > 1), key=lambda x: (-x[1], x[0]))
    if not dups:
        return finding("duplicates", GREEN, "Every approval was executed at most once.", cases={})
    names = ", ".join(f"case {c} ran {n} times" for c, n in dups[:3])
    return finding("duplicates", RED, f"{len(dups)} approval{'s were' if len(dups) > 1 else ' was'} used for more "
                                      f"than one action ({names}); often a retry or idempotency bug.",
                   cases=dict(dups))


def logging_quality(rows: list[dict], th: dict) -> dict:
    if len(rows) < th["min_cases"]:
        return finding("logging", GREY, f"Only {len(rows)} rows; too few to tell whether logging is hard-coded.",
                       suspicious=[])
    issues, suspicious = [], []
    for col in ("recommended", "decision"):
        if all(r[col] is None for r in rows):
            continue
        top = Counter(r[col] for r in rows).most_common(2)
        share, second = top[0][1] / len(rows), top[1][1] if len(top) > 1 else 0
        if share >= th["logging_dominant_share"] or second < th["logging_min_second_value"]:
            suspicious.append(col)
            issues.append(f"{col} is '{top[0][0]}' on {share:.1%} of rows (next value: {second} times)")
    if not issues:
        return finding("logging", GREEN, "The recommended and decision columns both vary.", suspicious=[])
    return finding("logging", AMBER, f"Your logging may be hard-coded: {'; '.join(issues)}. Check it before "
                                     "trusting the numbers built on it.", suspicious=suspicious)


def per_day(rows: list[dict]) -> float | None:
    """Mean decided cases per reviewer per active day."""
    days = Counter((r["reviewer"], r["decided_at"].date()) for r in rows
                   if r["reviewer"] and r["decision"] in DECIDED)
    return sum(days.values()) / len(days) if days else None


def queue_load(rows: list[dict], th: dict) -> dict | None:
    load = per_day(rows)
    if load is None or load <= th["queue_max_per_day"]:
        return None
    return finding("queue", AMBER, f"Queue overload: ~{load:.0f} cases per reviewer per working day (limit "
                                   f"{th['queue_max_per_day']:g}), which leaves little time to read each one.",
                   per_day=load)


def worst(findings: list[dict]) -> str:
    return max((f["verdict"] for f in findings), key=RANK.get, default=GREY)


def weekly(rows: list[dict], th: dict, source: str | None) -> list[dict]:
    by_week = group(rows, lambda r: (r["decided_at"].date() - timedelta(days=r["decided_at"].weekday())).isoformat())
    return [{"week": w, **{k: s[k] for k in ("n", "rate", "median_s")}}
            for w, s in ((w, stats(rs, th, source)) for w, rs in sorted(by_week.items()))]


def group(rows: list[dict], key: str | Callable) -> dict[str, list[dict]]:
    out: dict = defaultdict(list)
    for r in rows:
        out[key(r) if callable(key) else r[key]].append(r)
    return out


def _cap(findings: list[dict], why: str) -> None:
    """Logging looks hard-coded: report RED rubber-stamp/drift findings as AMBER instead of trusting them."""
    for f in findings:
        if f["check"] in ("rubber_stamp", "drift") and f["verdict"] == RED:
            f["verdict"], f["message"] = AMBER, f"{f['message']} (Not trusted: {why}.)"


def _attach_cause(findings: list[dict], queue: dict | None, who: str) -> None:
    if queue:
        for f in findings:
            if f["check"] in ("rubber_stamp", "drift") and f["verdict"] in (RED, AMBER):
                f["message"] += f" Likely cause: {who} handled ~{queue['data']['per_day']:.0f} cases per day."


def _summary(findings: list[dict], verdict: str) -> str:
    if verdict == GREEN:
        return "No problems found."
    return " ".join(f["message"] for f in findings if f["verdict"] == verdict)


def thresholds_for(th: dict, categories: dict, cats: set) -> tuple[dict, dict | None]:
    """The thresholds for rows in these categories, and the overrides that differ from the defaults (None if
    none do). Rows spanning categories with different thresholds use the defaults."""
    merged = [{**th, **categories.get(c, {})} for c in cats]
    if not merged or any(m != merged[0] for m in merged):
        return th, None
    diff = {k: v for k, v in merged[0].items() if v != th[k]}
    return merged[0], diff or None


def run_all(rows: list[dict], th: dict, quality: dict | None = None, categories: dict | None = None,
            edits_disagree: bool = True) -> dict:
    """Run every check per approval step and per reviewer. Returns a JSON-ready result. categories holds
    per-category threshold overrides; edits_disagree says whether approve_edited counts as disagreement."""
    categories = categories or {}
    has_edits = any(r["decision"] == "approve_edited" for r in rows)
    for r in rows:
        if r["decision"] == "approve_edited":
            r["edit_agrees"] = not edits_disagree
    last = max(r["decided_at"] for r in rows)
    end = datetime.combine(last.date() + timedelta(days=1), time.min, tzinfo=timezone.utc)
    annotate_gaps(rows, th)
    # An assumed reviewer may be several people: their combined pace says nothing about queue load or speed drift.
    assumed = bool((quality or {}).get("reviewer_default"))
    steps = group(rows, "category")
    step_th = {s: thresholds_for(th, categories, {s}) for s in steps}
    step_logging = {s: logging_quality(rs, step_th[s][0]) for s, rs in steps.items()}
    untrusted = {s for s, f in step_logging.items() if "recommended" in f["data"]["suspicious"]}
    if unknown := sorted(set(categories) - set(steps)):
        quality = quality if quality is not None else {}
        quality.setdefault("assumptions", []).append(
            f"Thresholds are set for {', '.join(map(repr, unknown))}, but the data has no such category. "
            f"Categories in the data: {', '.join(map(repr, sorted(steps)))}.")

    reviewers = {}
    for name, rs in sorted(group([r for r in rows if r["reviewer"]], "reviewer").items()):
        decided_in = {r["category"] for r in rs if r["decision"] in DECIDED} or {r["category"] for r in rs}
        rth, overrides = thresholds_for(th, categories, decided_in)
        fs = [rubber_stamp(rs, rth)] + ([] if assumed else [drift(rs, rth, end)])
        queue = None if assumed else queue_load(rs, th)
        _attach_cause(fs, queue, "this reviewer")
        fs += [queue] if queue else []
        their_steps = sorted({r["category"] for r in rs})
        if untrusted & set(their_steps):
            _cap(fs, "the system's recommendation barely varies in this step")
        st = stats(rs, rth)
        st.update(edit_stats(rs) if has_edits else {})
        reviewers[name] = {"verdict": worst(fs), "steps": their_steps, "stats": st, "per_day": per_day(rs),
                           "findings": fs, "weekly": weekly(rs, rth, st["source"])}
        if overrides:
            reviewers[name]["thresholds"] = overrides
        elif len({json.dumps(thresholds_for(th, categories, {c})[0], sort_keys=True) for c in decided_in}) > 1:
            reviewers[name]["thresholds_note"] = "default thresholds: cases span categories with different thresholds"

    out_steps = {}
    for step, rs in sorted(steps.items()):
        sth, overrides = step_th[step]
        fs = ([rubber_stamp(rs, sth)] + ([] if assumed else [drift(rs, sth, end)])
              + [timeouts(rs, sth), duplicates(rs, sth), step_logging[step]])
        queue = None if assumed else queue_load(rs, th)
        _attach_cause(fs, queue, "each reviewer")
        fs += [queue] if queue else []
        if step in untrusted:
            _cap(fs, "the system's recommendation barely varies in this step")
        names = sorted({r["reviewer"] for r in rs if r["reviewer"]})
        if len(names) > 1:  # with one reviewer the step-level findings already say it
            fs.insert(0, _rollup([reviewers[n] for n in names]))
        verdict = worst(fs)
        st = stats(rs, sth)
        st.update(edit_stats(rs) if has_edits else {})
        out_steps[step] = {"verdict": verdict, "summary": _summary(fs, verdict), "stats": st,
                           "reviewers": len(names), "findings": fs, "weekly": weekly(rs, sth, st["source"])}
        if overrides:
            out_steps[step]["thresholds"] = overrides

    verdicts = [s["verdict"] for s in out_steps.values()] + [r["verdict"] for r in reviewers.values()]
    return {"tool": NAME, "version": VERSION, "generated_at": datetime.now(timezone.utc).isoformat(timespec="seconds"),
            "period": {"from": min(r["decided_at"] for r in rows).isoformat(), "to": last.isoformat()},
            "thresholds": th, "quality": quality or {}, "not_possible": not_possible(rows, quality),
            "next_column": next_column(rows, quality),
            "steps": out_steps, "reviewers": reviewers, "red": RED in verdicts,
            **({"edits_count_as_disagreement": edits_disagree} if has_edits else {})}


def _rollup(revs: list[dict]) -> dict:
    """Step-level line about its reviewers, without naming anyone."""
    def count(check: str, verdict: str) -> int:
        return sum(any(f["check"] == check and f["verdict"] == verdict for f in r["findings"]) for r in revs)

    n, stamp, drifted = len(revs), count("rubber_stamp", RED), count("drift", RED)
    of_n = f"of {n} reviewer{'s' if n != 1 else ''}"
    parts = [f"{stamp} {of_n} match{'es' if stamp == 1 else ''} the rubber-stamp pattern"] if stamp else []
    parts += [f"{drifted} {of_n} drifted into the rubber-stamp zone"] if drifted else []
    if parts:
        return finding("reviewers", RED, " and ".join(parts) + ".", red=stamp + drifted)
    amber = sum(r["verdict"] == AMBER for r in revs)
    if amber:
        return finding("reviewers", AMBER, f"{amber} of {n} reviewers show one warning sign or a downward trend.")
    if all(r["verdict"] == GREY for r in revs):
        return finding("reviewers", GREY, f"Not enough data to judge any of the {n} reviewers yet.")
    return finding("reviewers", GREEN, f"None of the {n} reviewers match the rubber-stamp pattern.")


# What each optional column adds, most useful first. The first one missing is suggested as the next to add.
UNLOCKS = {
    "recommended": "recommended (what the system proposed): adds the agreement check, the other half of the "
                   "rubber-stamping test",
    "reviewer": "reviewer (who decided): a verdict for each person, queue load, and timing gaps that don't mix "
                "people's decisions",
    "opened_at": "opened_at (when the reviewer opened the case): exact timings, which can also show that cases "
                 "are being read",
    "executed": "executed (how many times the approved action ran): the duplicate-execution check",
    "category": "category (the approval step): a separate verdict for each step",
}


def not_possible(rows: list[dict], quality: dict | None = None) -> list[str]:
    """One line per check or detail that can't run, naming the missing column and what adding it unlocks."""
    q = quality or {}
    no_reviewer = "reviewer" in q.get("missing_columns", []) or all(r["reviewer"] is None for r in rows)
    no_rec = all(r["recommended"] is None for r in rows)
    no_timing = not any(r["opened_at"] or r["notified_at"] or r["reviewer"] for r in rows)
    out = []
    if no_rec and no_timing:
        out.append("No recommended column and no opened_at, notified_at or reviewer column: the rubber-stamping "
                   "check can't run. Add recommended to check agreement, or reviewer to estimate speed.")
    elif all(r["opened_at"] is None for r in rows):
        out.append("No opened_at column." + ESTIMATED if not no_timing else
                   "No opened_at, notified_at, or reviewer column: speed can't be estimated, so only the agreement "
                   "checks run. Add opened_at logging for exact timings.")
    if no_rec and not no_timing:
        out.append("No recommended column: agreement with the system can't be checked, so only the speed checks run. "
                   "Add recommended to check agreement.")
    if q.get("reviewer_default"):
        out.append("No reviewer column: all rows count as one person, so there is no verdict for each person. "
                   "Add reviewer to get one.")
        out.append("Queue overload not checked: queue load needs a reviewer column or --single-reviewer.")
        out.append("Speed drift not checked: with no reviewer column, more people deciding looks like faster "
                   "decisions. Add a reviewer column or --single-reviewer.")
    elif no_reviewer and not q.get("single_reviewer"):
        out.append("No reviewer column: per-reviewer checks and queue load not possible. "
                   "Add reviewer to get a verdict for each person.")
    if all(r["executed"] is None for r in rows):
        out.append("No executed column: duplicate-execution check not possible. "
                   "Add executed to catch one approval used for more than one action.")
    if all(r["category"] == "default" for r in rows):
        out.append("No category column: all rows are treated as one approval step. "
                   "Add category to get a verdict for each step.")
    return out


def next_column(rows: list[dict], quality: dict | None = None) -> str | None:
    """The one missing column that would add the most, or None when nothing useful is missing."""
    q = quality or {}
    missing = {
        "recommended": all(r["recommended"] is None for r in rows),
        "reviewer": ("reviewer" in q.get("missing_columns", []) or all(r["reviewer"] is None for r in rows))
                    and not q.get("single_reviewer"),
        "opened_at": all(r["opened_at"] is None for r in rows),
        "executed": all(r["executed"] is None for r in rows),
        "category": all(r["category"] == "default" for r in rows),
    }
    return next((UNLOCKS[c] for c, m in missing.items() if m), None)
