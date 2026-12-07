---
description: Generate the weekly ATS throughput report for all GoFMX org members
allowed-tools: mcp__github__list_org_members, mcp__github__list_org_repos, mcp__github__search_issues, mcp__github__get_pull_request, Bash, Read, Write
---

Generate the weekly AI Throughput Score (ATS) report for the GoFMX GitHub
organization (https://github.com/GoFMX). Follow every step below in order.

## Step 1 — Load configuration

Read `~/.ats-tracker/config.json`. If it does not exist, tell the user to run
`/configure-ats` first and stop.

## Step 2 — Determine the measurement window

- `windowEnd` = today's date (YYYY-MM-DD)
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

Fetch live from the `github` MCP server:

1. **Members** — list all current members of the `GoFMX` org.
   Remove any in `config.excludeMembers`.

2. **Repos** — list all non-archived repositories in the `GoFMX` org.
   Remove any in `config.excludeRepos`.

If either call fails, report the specific GitHub API error and the token
scopes needed (`repo`, `read:org`) then stop.

## Step 4 — Fetch PR data per developer

For each developer, search for merged PRs in the window:

```
is:pr is:merged author:<login> org:GoFMX merged:<windowStart>..<windowEnd>
```

For each merged PR collect: `changed_files`, `additions`, `deletions`,
`mergedAt`, and whether the title starts with `Revert "`.

**Revert attribution — charge the original author, not the reverter.** For
each revert PR, strip `Revert "` and the trailing `"` from its title to get
the original PR's title, then look for a non-revert PR in the *same repo*
with that exact title, merged before the revert. If more than one PR shares
that title, pick the one merged most recently before the revert (never one
merged after it). Attribute the revert's `deletions` to *that PR's author*,
not to whoever merged the revert — reverting someone else's broken code is
cleanup, not poor throughput. If no matching original PR is found in the
fetched data (e.g. it was merged before this window), fall back to charging
the reverter and note it as an unresolved attribution in the report.

**Promotion-PR deduplication.** A merged PR is a *promotion candidate* if
ANY of these holds (title checks are case-insensitive):
  (a) its head branch is `staging` and its base branch is `main`/`master`;
  (b) its title contains `promot` (promote/promotes/promotion) AND at least
      one of `staging`, `main`, `master`, `prod`, `production`;
  (c) its title contains `staging` AND at least one of `main`, `master`,
      `prod`, `production`.
Examples it catches: `Promote staging → main: ...`, `chore: promote staging
to main (#N)`, `Promote staging: <description>`, `Release staging to main`.
Detection only makes a PR a candidate — never exclude on title alone. For
each candidate, look for another non-candidate PR in the *same repo* with
identical `additions`, `deletions` AND `changed_files`, merged before it
(most recent such match if more than one). If found, it's a confirmed
duplicate re-merge — exclude it entirely from scoring (it contributes
nothing to `mergedPRCount`, `totalFiles`, or `linesCommitted`). If no
exact-diff match is found, count it normally — it may be the only record of
otherwise-uncounted direct-to-staging work — and call it out in the report
as a large unmatched promotion PR if it's a significant contributor.

Per developer compute:
- `mergedPRCount`    = count of non-revert merged PRs *authored by them*
- `totalFiles`       = sum of `changed_files` on those non-revert PRs
- `linesCommitted`   = sum of `additions` on those non-revert PRs
- `linesReverted`    = sum of `deletions` on revert PRs *attributed to them*
  per the resolution above (regardless of who merged the revert)

Developers with zero merged PRs are listed as "no activity" — no score computed.

## Step 5 — Calculate ATS per developer

Read `${CLAUDE_PLUGIN_ROOT}/references/ats-formula.md` for the full formula.

```
avgFilesPerPR  = totalFiles / max(mergedPRCount, 1)
complexity     = min(3.0, avgFilesPerPR / config.baselineFilesPerPR)
churnPenalty   = max(0, 1 - linesReverted / max(linesCommitted, 1))
prComponent    = (mergedPRCount / windowWeeks) × config.prWeight × 10 × complexity
locComponent   = max(0, (linesCommitted - linesReverted) / windowWeeks / 100) × config.locWeight
ATS            = (prComponent + locComponent) × churnPenalty
```

## Step 6 — Classify each score

≥ 8.0 → High throughput | 4.0–7.9 → Moderate | 1.0–3.9 → Low | < 1.0 → Net negative

## Step 7 — Write the report

Header:
```
# GoFMX Weekly ATS Report
Organization : https://github.com/GoFMX
Members      : <N> (all active org members)
Repos        : <N> (all active repos)
Period       : <windowStart> → <windowEnd>
Generated    : <today>
```

Table (sorted by ATS descending, no-activity members at the bottom):
| Developer | PRs | Avg files/PR | Complexity × | Net LOC/wk | Churn % | ATS | Rating |

3–5 sentence summary covering: team average ATS vs prior week (if
`config.lastReportPath` exists), any developer with churn > 30%, any score
drop > 2 points week-over-week, and count of no-activity members.

Append a "Formula used" section at the end of every report, after the
summary, so the scoring logic is always visible alongside the results:

```
## Formula used

ATS = (PR_component + LOC_component) × churn_penalty

PR_component   = (mergedPRCount / windowWeeks) × prWeight × 10 × complexity
LOC_component  = max(0, netLOCPerWeek / 100) × locWeight
churn_penalty  = max(0, 1 − linesReverted / linesCommitted)
complexity     = min(3.0, avgFilesPerPR / baselineFilesPerPR)

This report used: prWeight=<config.prWeight>, locWeight=<config.locWeight>,
baselineFilesPerPR=<config.baselineFilesPerPR>, windowDays=<config.windowDays>.
Full definitions and score thresholds: ${CLAUDE_PLUGIN_ROOT}/references/ats-formula.md
```

Fill in the four `<config.*>` placeholders with the actual values from the
loaded config, not the literal placeholder text.

## Step 8 — Save outputs

Write the report to `<config.reportPath>/YYYY-MM-DD-ats-report.md`.
Create the directory if it does not exist.

Update `~/.ats-tracker/state.json`:
```json
{ "lastRunDate": "YYYY-MM-DD", "lastReportPath": "<path>" }
```

Print the full report to stdout and confirm the save path.
