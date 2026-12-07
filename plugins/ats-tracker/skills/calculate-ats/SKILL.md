---
name: calculate-ats
description: >
  Use this skill when the user says "run the ATS report", "calculate developer
  throughput", "generate the weekly ATS", "show me this week's throughput scores",
  or "run the weekly developer metrics". Also triggers automatically from the
  SessionStart hook when a weekly report is due.
metadata:
  version: "0.3.1"
---

# Calculate ATS — Weekly Developer Throughput Report

Fetch data from the GoFMX GitHub organization (https://github.com/GoFMX), compute
the AI Throughput Score (ATS) for each org member, and produce the weekly report.

## Step 1 — Load configuration

Read `~/.ats-tracker/config.json`. If the file does not exist, tell the user to
run the configure-ats skill first and stop.

## Step 2 — Determine the measurement window

- `windowEnd` = today's date (ISO: YYYY-MM-DD)
- `windowStart` = today minus `config.windowDays`, **plus one day** — i.e.
  `windowStart = windowEnd − windowDays + 1`. This makes the window exactly
  `windowDays` calendar days inclusive (e.g. a 7-day window is
  `windowEnd−6 .. windowEnd`, not `windowEnd−7 .. windowEnd`).
  Do not drop the `+ 1`: without it, `windowStart` lands on the *previous*
  report's `windowEnd`, and since the GitHub search below uses an inclusive
  `merged:start..end` range, any PR merged exactly on that shared date gets
  double-counted across both reports. Consecutive reports run one week apart
  must have adjacent, non-overlapping windows.
- `windowWeeks` = `config.windowDays / 7`

## Step 3 — Auto-discover members and repos from GitHub

Since `config.teamMode` is `"auto"`, fetch live data from the `github` MCP server
at the start of every report run. Do not use a hardcoded list.

### 3a — Fetch all org members

List all current members of the `GoFMX` GitHub organization.
Filter out any usernames in `config.excludeMembers`.
This is the developer list for this report.

### 3b — Fetch all active repos

List all non-archived repositories in the `GoFMX` organization.
Filter out any repo names in `config.excludeRepos`.
This is the repo scope for PR queries.

If either fetch fails (e.g. token permission issue), stop and tell the user
which GitHub API call failed and what scopes the token needs (`repo`, `read:org`).

## Step 4 — Fetch PR data per developer

For each developer discovered in Step 3a, search for pull requests merged in
the window across all repos discovered in Step 3b:

```
is:pr is:merged author:<github-username> org:GoFMX merged:<windowStart>..<windowEnd>
```

Collect for each merged PR:
- `changed_files` — number of files changed
- `additions` — lines added
- `deletions` — lines removed
- `merged_at` — merge timestamp
- Whether the PR title starts with `Revert "` (marks it as a revert PR)

**Forward PRs:** non-revert merged PRs.
**Revert PRs:** merged PRs whose title starts with `Revert "`.

**Revert attribution — charge the original author, not the reverter.** For
each revert PR, strip `Revert "` and the trailing `"` from its title to
recover the original PR's title, then look for a forward PR in the *same
repo* with that exact title, merged before the revert. If more than one PR
shares that title (e.g. the ticket was reworked and re-merged after the
revert under the same title), pick the one merged most recently before the
revert — never one merged after it. The revert's `deletions` count against
*that PR's author*, not whoever merged the revert: reverting someone else's
broken code is cleanup work, not poor throughput. If no matching forward PR
turns up in the fetched data (commonly because it merged before the current
window), fall back to charging the reverter and call out the unresolved
attribution in the report rather than silently dropping it.

**Promotion-PR deduplication.** A merged PR is a *promotion candidate* if
ANY of these holds (title checks are case-insensitive):
  (a) its head branch is `staging` and its base branch is `main`/`master`;
  (b) its title contains `promot` (promote/promotes/promotion) AND at least
      one of `staging`, `main`, `master`, `prod`, `production`;
  (c) its title contains `staging` AND at least one of `main`, `master`,
      `prod`, `production`.
Examples it catches: `Promote staging → main: ...`, `chore: promote staging
to main (#N)`, `Promote staging: <description>`, `Release staging to main`.

Detection only makes a PR a candidate — it is never excluded on title alone.
For each candidate, look for another non-candidate PR in the *same repo*
with identical `additions`, `deletions` AND `changed_files`, merged before
it (pick the most recent match if more than one exists). A match means the
candidate is a confirmed re-merge of already-counted work — exclude it
entirely (it contributes to no one's `mergedPRCount`, `totalFilesChanged`, or
`linesCommitted`). No match means count it normally: it may be the only
record of otherwise-uncounted direct-to-staging commits, and call it out in
the report if it's a large, unmatched contributor to someone's score. Apply
this rule exactly as written; do not hand-adjust rows beyond it.

Per developer:
- `mergedPRCount` = count of forward PRs *they authored*
- `totalFilesChanged` = sum of `changed_files` across those forward PRs
- `linesCommitted` = sum of `additions` across those forward PRs
- `linesReverted` = sum of `deletions` from revert PRs *attributed to them*
  via the resolution above

Developers with zero merged PRs in the window are recorded as "no activity"
and excluded from scoring but listed in the report.

## Step 5 — Calculate ATS per developer

Use the formula in `references/ats-formula.md`.

```
avgFilesPerPR   = totalFilesChanged / max(mergedPRCount, 1)
complexity      = min(3.0, avgFilesPerPR / config.baselineFilesPerPR)
churnPenalty    = max(0, 1 - (linesReverted / max(linesCommitted, 1)))
prComponent     = (mergedPRCount / windowWeeks) × config.prWeight × 10 × complexity
locComponent    = max(0, (linesCommitted - linesReverted) / windowWeeks / 100) × config.locWeight
ATS             = (prComponent + locComponent) × churnPenalty
```

## Step 6 — Classify each score

| Score    | Classification   |
|----------|-----------------|
| ≥ 8.0    | High throughput  |
| 4.0–7.9  | Moderate         |
| 1.0–3.9  | Low throughput   |
| < 1.0    | Net negative     |

## Step 7 — Produce the report

```
# GoFMX Weekly ATS Report
Organization: https://github.com/GoFMX
Members tracked: <N> (all active org members)
Repos in scope: <N> (all active repos)
Period: YYYY-MM-DD → YYYY-MM-DD
Generated: YYYY-MM-DD
```

**Results table** (sorted by ATS descending, no-activity members at the bottom):

| Developer | PRs | Avg files/PR | Complexity × | Net LOC/wk | Churn % | ATS | Rating |
|-----------|-----|-------------|-------------|-----------|--------|-----|--------|

**Summary narrative** (3–5 sentences):
- Team average ATS and week-over-week change if a prior report exists
- Any developer with churn above 30% — flag for follow-up
- Any developer whose score dropped more than 2 points vs the prior week
- Count of members with no activity this week

**Formula used** — append this section at the end of every report, after the
summary narrative, so the scoring logic is always visible alongside the results:

```
## Formula used

ATS = (PR_component + LOC_component) × churn_penalty

PR_component   = (mergedPRCount / windowWeeks) × prWeight × 10 × complexity
LOC_component  = max(0, netLOCPerWeek / 100) × locWeight
churn_penalty  = max(0, 1 − linesReverted / linesCommitted)
complexity     = min(3.0, avgFilesPerPR / baselineFilesPerPR)

This report used: prWeight=<config.prWeight>, locWeight=<config.locWeight>,
baselineFilesPerPR=<config.baselineFilesPerPR>, windowDays=<config.windowDays>.
Full definitions and score thresholds: references/ats-formula.md
```

Fill in the four `<config.*>` placeholders with the actual values from the
loaded config, not the literal placeholder text.

## Step 8 — Save outputs

1. Write the report as `YYYY-MM-DD-ats-report.md` in `config.reportPath`.
2. Update `~/.ats-tracker/state.json`:
```json
{
  "lastRunDate": "YYYY-MM-DD",
  "lastReportPath": "~/ats-reports/YYYY-MM-DD-ats-report.md"
}
```

Show the report inline and confirm the save path to the user.
