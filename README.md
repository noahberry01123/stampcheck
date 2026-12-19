# StampCheck

**TL;DR:** StampCheck reads your approval logs and tells you if a human review step has quietly turned into a rubber stamp. Try it:

```bash
pip install stampcheck && stampcheck demo
```

Or paste this into your coding agent:

```text
Set up StampCheck for this project. Follow the instructions at https://stampcheck.io/agent. Ask me before changing any code.
```

What the agent will do: [stampcheck.io/agent](https://stampcheck.io/agent/) (the same steps are in [AGENTS.md](AGENTS.md)).

**Find out whether the human approval step in your system still checks anything, or has quietly become a rubber stamp.**

Website: [stampcheck.io](https://stampcheck.io) · New here? [Get started in 5 minutes](https://stampcheck.io/start/) · [Try the 20-minute hands-on tutorial](https://stampcheck.io/tutorial/)

```bash
pip install stampcheck
stampcheck demo
```

![The report from stampcheck demo](https://raw.githubusercontent.com/noahberry01123/stampcheck/main/docs/screenshot.png)

`stampcheck demo` builds 8 weeks of synthetic refund approvals, checks them, prints a summary, and opens `report.html` in your browser (add `--no-open` to skip that on a server or in CI). It takes a few seconds and needs no setup.

Works with the approval logs you already have. Adding an opened_at timestamp makes the timings exact.

## Why this exists

- Many systems send automated decisions (refunds, account locks, takedowns) to a person for approval.
- Over a few months, reviewers learn that the software is usually right, so they start approving almost everything, in seconds.
- The log still says "approved by sam", whether sam read the case or not.
- Existing tools record **that** a review happened. Nothing checks **whether** it was real.
- This tool reads the review data you already have and tells you, in plain language, when a review step has stopped filtering anything.

It is read-only. It never blocks, gates, or changes a decision. Nothing leaves your machine except an optional Slack alert. If it breaks, nothing in production breaks.

## What the demo shows

The demo uses one scenario throughout: an AI support agent recommends whether to refund a customer, and human reviewers approve or reject. Refunds are split into three approval steps by size (under €50, €50 to €500, over €500). All names and data are synthetic. This is the real output:

```text
Approval steps
  RED    refund_50_to_500  Drifted into the rubber-stamp zone: time per case went from 1 min 32 s to
                           6 s and disagreement fell from 9.6% to 0% (the last 2 weeks vs the 4
                           weeks before). 25 cases nobody reviewed before the deadline were approved
                           anyway, between 2026-10-14 00:49 and 2026-10-14 02:58 UTC.
  RED    refund_under_50   1 of 2 reviewers matches the rubber-stamp pattern. 1 approval was used
                           for more than one action (case R-10937 ran 3 times); often a retry or
                           idempotency bug.
  GREEN  refund_over_500   No problems found.

Reviewers
  RED    sam     Looks like rubber-stamping: agreed with the system on 218 of 219 decided cases,
                 median 4 s from opening to decision.
  RED    taylor  Drifted into the rubber-stamp zone: time per case went from 1 min 32 s to 6 s and
                 disagreement fell from 9.6% to 0% (the last 2 weeks vs the 4 weeks before).
  AMBER  jordan  One warning sign: fast (median 12 s from opening to decision), but still disagrees
                 with the system on 13% of cases.
  GREEN  alex    Engaged: disagrees with the system on 10% of cases (median 2 min 33 s from opening
                 to decision).
  GREY   kim     Only 12 decided cases; at least 30 are needed to judge.

Timing from opened_at (exact, the most precise): alex, jordan, kim, sam, taylor
```

Taylor is the interesting one: over the whole 8 weeks taylor's numbers look fine. Only the drift check, which compares the last 2 weeks with the 4 weeks before, catches the slide.

## Make the timings exact: log when the case was opened

Works with the approval logs you already have. Adding an opened_at timestamp makes the timings exact.

Most systems log when a reviewer **decided**. Very few log when the reviewer **opened** the case. Without `opened_at`, StampCheck estimates time per case from the timestamps you do have (see [Timing](#timing-with-and-without-opened_at)). Those estimates can prove that someone is fast, but not that they read carefully. `record_review` is a one-line way to log the exact time:

```python
import stampcheck

stampcheck.record_review(
    case_id="R-1001",
    recommended="approve",          # what the system proposed: "approve" or "reject"
    decision="approve",             # what the human did: "approve", "reject" or "escalate"
    reviewer="sam",
    opened_at=opened_at,            # when the reviewer opened the case: makes timings exact
    decided_at=decided_at,          # when they decided
    notified_at=queued_at,          # optional: when the case entered the queue
    category="refund_under_50",     # optional: the approval step; each gets its own verdict
    executed=1,                     # optional: how many times the approved action ran
)
```

It writes to `./stampcheck.db` (SQLite). Pass `path="reviews.jsonl"` for JSON lines, or set `STAMPCHECK_PATH`. Timestamps can be datetimes, ISO strings, or epoch seconds. It never raises: if something goes wrong it logs a warning on the `stampcheck` logger and your approval flow carries on.

If nobody acted before a deadline and the system applied a default, log `decision="timeout_approve"` or `"timeout_reject"`. If the reviewer approved with changes, log `decision="approve_edited"` (see [Approved with changes](#approved-with-changes)).

When the human decides inside one function call (a CLI, a notebook, an agent loop), the context manager records both timestamps for you:

```python
with stampcheck.review(case_id, recommended="approve", reviewer=user_id, category="refund_under_50") as r:
    r.decision = ask_human(case)      # opened_at was recorded on enter
    r.executed = 1 if r.decision == "approve" else 0
# decided_at is recorded on exit
```

### FastAPI approval endpoint

In a web app, opening and deciding are two requests. Record `opened_at` when the case is served, and pass it at decision time. Full file: [examples/fastapi_endpoint.py](https://github.com/noahberry01123/stampcheck/blob/main/examples/fastapi_endpoint.py).

```python
@app.get("/refunds/{case_id}")
def open_case(case_id: str, reviewer: str):
    OPENED.setdefault((case_id, reviewer), datetime.now(timezone.utc))  # store this in your DB
    return CASES[case_id]

@app.post("/refunds/{case_id}/decision")
def decide(case_id: str, body: Decision):
    case = CASES[case_id]
    executed = 0
    if body.decision == "approve":
        issue_refund(case)
        executed = 1
    stampcheck.record_review(case_id, case["recommended"], body.decision, body.reviewer,
                            opened_at=OPENED.get((case_id, body.reviewer)),
                            decided_at=datetime.now(timezone.utc), notified_at=case["created_at"],
                            category=refund_band(case["amount_eur"]), executed=executed)
```

### Human approval step in an LLM-agent workflow

The agent proposes a tool call, a person approves it, and the tool runs only after approval. Full file: [examples/agent_approval.py](https://github.com/noahberry01123/stampcheck/blob/main/examples/agent_approval.py).

```python
proposal = agent_propose(ticket)                     # e.g. {"tool": "issue_refund", "recommendation": "approve", ...}
with stampcheck.review(ticket["id"], proposal["recommendation"], reviewer=current_user) as r:
    show_to_human(proposal)
    r.decision = wait_for_human()                    # "approve" / "reject" / "escalate"
    r.executed = 0
    if r.decision == "approve":
        run_tool(proposal)
        r.executed = 1
```

Then, once you have a few weeks of reviews:

```bash
stampcheck check --source stampcheck.db
```

## Reading your existing data

You don't need `record_review` to start. Point the check at what you already have.

```bash
stampcheck check --source reviews.csv                        # CSV or TSV, delimiter detected
stampcheck check --source reviews.jsonl                      # JSON lines
stampcheck check --source app.db --table approvals           # SQLite: reads the whole table
pip install "stampcheck[postgres]"
stampcheck check --source "postgresql://readonly@db/app" --table refund_reviews
```

`--table` reads a whole table, with no SQL to write. It takes `schema.table` too, and if the table doesn't exist the error lists the tables that do. Without `--table`, a SQLite file is read from its `reviews` table, which is where `record_review` writes.

Need to filter rows or join tables? Use `--query` with your own read-only SQL instead of `--table`:

```bash
stampcheck check --source app.db --query "SELECT * FROM approvals WHERE decided_at >= '2026-09-01'"
```

The check needs one row per reviewed case. The minimum is two columns: what was decided (`decision`) and when (`decided_at`); see [Minimum data](#minimum-data-a-decision-and-a-time). Each extra column adds checks. The output lists the checks that couldn't run, what each missing column would add, and the one column that would add the most.

| Field | Needed | Meaning |
|---|---|---|
| `case_id` | for the duplicate check | ID of the case or approval request. Without it, rows are numbered |
| `decision` | yes | What happened: `approve`, `approve_edited` (approved with changes), `reject`, `escalate`, `timeout_approve`, `timeout_reject` |
| `decided_at` | yes | When the decision was made (for timeouts: when the deadline passed) |
| `reviewer` | for per-reviewer checks and gap-based timing | Who decided. Without it (and without `recommended`), all rows count as one reviewer |
| `recommended` | for the agreement checks | What the system proposed: `approve` or `reject` |
| `opened_at` | no, but makes timings exact | When the reviewer opened the case |
| `notified_at` | no | When the case entered the queue. Used as an upper-bound timing when `opened_at` is missing |
| `category` | no | The approval step, e.g. refund size band. Each one gets its own verdict |
| `executed` | for the duplicate check | How many times the approved action ran. Several rows per case are summed |

### Minimum data: a decision and a time

The shortest log that gives a result:

```csv
decision,decided_at
approved,2026-12-01T09:00:12Z
approved,2026-12-01T09:00:24Z
rejected,2026-12-01T09:00:37Z
```

```bash
stampcheck check --source log.csv --single-reviewer me
```

With only these two columns, rows are numbered and all of them count as one reviewer's decisions, timed by the gaps between them. That runs the speed check: with at least 30 decisions, fast ones give AMBER. Gaps are upper bounds, so they can show someone is fast but not that they read the cases, and speed alone is never RED. `--single-reviewer NAME` (or `single_reviewer: NAME` in `stampcheck.yaml`) says one person made every decision and names them. Without it, the output says the rows were treated as one reviewer, and the queue-overload and speed-drift checks are skipped, because several people deciding would look like one fast person. If several people decide, add a `reviewer` column: the gaps between different people's decisions understate the time each one took.

With a `recommended` column but no `reviewer` column, StampCheck doesn't assume one reviewer, because mixed decisions could look like a fast rubber stamp. Speed isn't estimated, and the output asks you to add a reviewer column or pass `--single-reviewer NAME`.

What each extra column adds:

| Add | You get |
|---|---|
| `recommended` | The agreement check, the other half of the rubber-stamping test. A RED needs it |
| `reviewer` | A verdict for each person, the queue-load check, and gaps that don't mix people |
| `opened_at` | Exact timings, which can also show that cases are being read |
| `notified_at` | An upper-bound time for each case |
| `category` | A separate verdict for each approval step |
| `executed` (with `case_id`) | The duplicate-execution check |

Common column names are recognised automatically (`id`, `ticket_id`, `reviewed_by`, `first_viewed_at`, `closed_at`, `outcome`, and more). The check always prints the mapping it used. If your names differ, write a mapping file:

```bash
stampcheck init          # writes a commented stampcheck.yaml with every threshold and mapping option
```

```yaml
# stampcheck.yaml (or pass any file with --mapping)
columns:
  case_id: Ref
  recommended: AI Suggestion
  reviewer: Handled By
  opened_at: First Opened
  decided_at: Closed At
  category: Refund Band
values:
  recommended:
    REFUND: approve
    NO_REFUND: reject
  decision:
    AUTO_APPROVED_SLA: timeout_approve
    AUTO_REJECTED_SLA: timeout_reject
timezone: Europe/Berlin   # for timestamps without an offset
```

A worked example with semicolons, renamed columns, local time offsets, and a few garbage rows:

```bash
stampcheck check --source examples/messy.csv --mapping examples/mapping.yaml
```

Values are never guessed. Common spellings (`approved`, `Rejected`, `denied`, `ESCALATED`) are accepted and shown in the output. Anything else is listed with a count, and those rows are skipped until you map the value. Rows with no case ID or an unreadable `decided_at` are skipped and counted too.

The mapping file is YAML or JSON. PyYAML is optional (`pip install "stampcheck[yaml]"`); without it a built-in reader handles the simple format above.

Ran it on your data? Share what it found (without names or case IDs) → [Discussion #2](https://github.com/noahberry01123/stampcheck/discussions/2). Tip: `stampcheck share` prints a safe summary.

## The checks

Each check gives a verdict (GREEN, AMBER, RED, or GREY for "not enough data") and one sentence explaining why. GREY never means pass.

| Check | RED / AMBER when | What it usually means |
|---|---|---|
| Rubber-stamping | RED: with 95% confidence, the disagreement rate is under 5% **and** the median time per case is under 30 s. AMBER: only one of the two | Reviewers click through. The step filters nothing |
| Drift | RED: the last 2 weeks are in the rubber-stamp zone and the 4 weeks before were not. AMBER: time per case fell by half or more, or disagreement fell clearly | A careful reviewer or team is sliding toward rubber-stamping |
| Silent timeout approvals | RED: any case nobody reviewed before the deadline that still ended in approval | A timeout default that fails open |
| Duplicate execution | RED: one approval used for more than one action | A retry or idempotency bug |
| Suspicious logging | AMBER: `recommended` or `decision` has one value on 99% or more of rows, or the second value appears fewer than 5 times | The column may be hard-coded. Findings built on it are not trusted |
| Queue overload | AMBER: more than 200 decided cases per reviewer per working day | Shown as the likely cause next to a rubber-stamp finding |

Disagreement means the human did something other than what the system recommended (escalating counts). The upper bound is the Wilson 95% interval: with few cases, a 0% rate is weak evidence, so the check asks how high the true rate could plausibly be.

### Why these numbers

Each warning sign has to be shown with 95% confidence, using the same Wilson interval:

- **Agrees with almost everything:** the 95% upper bound on the disagreement rate is under 5%.
- **Fast:** more than half of the cases took under 30 s, which puts the median under 30 s. That is 95% sure when the lower bound on the share of fast cases is over 50%.

So how many cases a verdict needs follows from the data, not from a fixed rule:

| To show | It takes, for example |
|---|---|
| Agrees with almost everything | 0 disagreements in 73 cases, 1 in 110, or 2 in 142 |
| Fast | 6 of 6 cases under 30 s, 21 of 30, 45 of 73, or 60 of 100 |

A RED for rubber-stamping therefore needs at least 73 decided cases. With fewer cases, a reviewer can still get AMBER if one sign is clear. A time estimate without `opened_at` can only overstate the real time, so it can show that someone is fast but never that they are slow.

The other numbers are choices, not statistics, and all of them can be changed with `stampcheck init`:

- **`min_cases: 30`:** below this many decided cases there is no verdict at all (GREY). 30 is an arbitrary floor. The 95% tests above do the real work, so changing it makes little difference except for very small reviewers.
- **5% and 30 s** define what you count as rubber-stamping. They are policy defaults; pick the values that fit your process.

### Thresholds per category

30 seconds is long for a one-click check and short for a multi-step action. In `stampcheck.yaml`, each approval step (`category`) can have its own time, disagreement and minimum-cases thresholds:

```yaml
thresholds:
  default: {seconds: 30, disagreement: 0.05, min_cases: 30}   # optional: same as the flat keys
  categories:
    refund_over_500: {seconds: 120}
    toggle_setting: {seconds: 5}
```

- `seconds`, `disagreement` and `min_cases` are short for `max_median_seconds`, `max_disagreement_upper` and `min_cases`. Only these three can be set per category.
- A value a category doesn't set, and every category that isn't listed, uses the default.
- The output, `report.html` and `result.json` show a category's thresholds whenever they differ from the default.
- A reviewer whose cases are all in one category is judged with that category's thresholds. A reviewer working across categories with different thresholds is judged with the defaults, and the output says so.
- A category name that isn't in the data is reported, so a typo doesn't go unnoticed.

### Approved with changes

An approval where the reviewer changed something, like editing a reply or lowering an amount, shows they engaged with the case. Log it as `approve_edited`, or map your own value to it:

```yaml
values:
  decision:
    edited: approve_edited
    approved_with_changes: approve_edited
```

Only the exact value `approve_edited` is recognised without mapping; values are never guessed.

- **It counts as disagreement by default.** The rubber-stamp test asks whether the reviewer just accepted what the system proposed. An edited approval is not that, so it counts against "agrees with almost everything". To count edits as plain approvals instead, set `edits_count_as_disagreement: false`. Do that if reviewers make small edits by routine, so edits say little about whether they read the case.
- **The edit rate is reported** per category and per reviewer, next to the disagreement rate: edited approvals out of all approvals. A long run of approvals with no edits at all is worth a look, even when it isn't a verdict.
- The duplicate check treats an edited approval like any other approval.
- Data without `approve_edited` gives exactly the same results as before.

### Timing with and without opened_at

The report says which timing source it used for each reviewer:

- **opened_at to decided_at**: exact, and the most precise. Used whenever `opened_at` is logged.
- **notified_at to decided_at**: includes time waiting in the queue, so it can only overstate the real time.
- **Gaps between a reviewer's consecutive decisions**: the reviewer can't have spent longer on a case than the time since their previous decision. Gaps over 30 minutes count as breaks and are ignored.

Without `opened_at`, StampCheck uses whichever of the two estimates is tighter. Both are upper bounds, so an estimate under 30 s is reliable evidence of speed. A longer estimate proves nothing either way: the reviewer might be reading, or the gaps might be waiting time. In that case a reviewer who agrees with almost everything gets AMBER, not GREEN, and the message says "Estimated from decision timestamps. Add opened_at logging for exact timings."

Every threshold lives in the config file (`stampcheck init` writes them all with comments), and every report prints the values it used.

## Output, exit codes, CI

`stampcheck check` prints a summary, then where the report is saved and the command to open it on your system. It never opens a browser by itself, because it usually runs in cron or CI. It writes two files to `--out` (default: the current folder):

- `report.html`: self-contained (no network). Verdict per approval step, a scatter of time per case against disagreement with the danger zone shaded, weekly trends, how verdicts are decided, and a data-quality section (rows read, rows skipped and why, missing columns, checks that could not run).
- `result.json`: the same results for scripts.

Exit codes: `0` nothing is RED, `1` something is RED, `2` input error. That makes it usable from cron or CI.

To get a Slack message only when something is RED or newly drifting:

```bash
stampcheck check --source "$DB_URL" --table refund_reviews --alert "slack:$SLACK_WEBHOOK_URL"
```

"Newly" is judged against the previous `result.json` in the output folder. A ready-to-copy weekly GitHub Actions workflow is in [examples/github-actions/stampcheck.yml](https://github.com/noahberry01123/stampcheck/blob/main/examples/github-actions/stampcheck.yml).

## Reviewers are people

Alerts are team-level and step-level by default: they say "1 of 2 reviewers matches the rubber-stamp pattern", not who. Add `--per-reviewer` to name reviewers in alerts, and `--pseudonymize` to replace reviewer IDs with `reviewer-1`, `reviewer-2`, ... everywhere: the terminal output, `report.html`, `result.json` and alerts. Codes are numbered by each reviewer's first decision, so the same person has the same code throughout a run and a code can't be traced back to a name. The numbering can change between runs if the data starts at a different date. Without `--pseudonymize`, the terminal output and the local report show reviewer IDs, because you already have that data.

To post results publicly, run `stampcheck share` after a check. It reads `result.json` (pass its path or folder if it isn't in the current folder) and prints the verdict counts per approval step, the timing source and data-quality notes. It leaves out reviewer names and codes, case IDs, timestamps and raw data.

A rubber-stamp pattern usually points to a system problem: queues that are too long, a model that is right so often that checking feels pointless, or a timeout default that fails open. Patterns in review data are evidence to look into, not proof that anyone did anything wrong.

In some countries, monitoring individual employees needs agreement first. In Germany, for example, it usually needs the works council's (Betriebsrat) agreement. Start at team level.

## Development

```bash
pip install -e ".[dev,yaml]"
pytest
python tests/make_messy.py    # regenerate examples/messy.csv after changing the demo
python scripts/build_agent_page.py   # regenerate stampcheck.io/agent after editing AGENTS.md
```

Python 3.10 or newer. No runtime dependencies. MIT licence.

## Compliance

These checks relate to GDPR Art. 22, which covers decisions based solely on automated processing (official guidance says human involvement only counts if it is meaningful, not a token rubber stamp), and to EU AI Act Art. 14, which requires effective human oversight of high-risk AI systems from December 2027. The tool gives you evidence about your review step. It isn't legal advice.

Using this at work and need something for your DPO, auditor or a customer audit? Tell us what you need in [this GitHub Discussion](https://github.com/noahberry01123/stampcheck/discussions/1).
