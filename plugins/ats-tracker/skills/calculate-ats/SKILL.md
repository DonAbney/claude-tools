---
name: calculate-ats
description: >
  Use this skill when the user says "run the ATS report", "calculate developer
  throughput", "generate the weekly ATS", "show me this week's throughput scores",
  or "run the weekly developer metrics". Also triggers automatically from the
  SessionStart hook when a weekly report is due.
metadata:
  version: "0.4.0"
---

# Calculate ATS — Weekly Developer Throughput Report

The data fetch, exclusion rules and ATS math are done by a fixed script,
`scripts/ats.py` in this plugin's root (`${CLAUDE_PLUGIN_ROOT}/scripts/ats.py`;
from this skill's directory that is `../../scripts/ats.py`). The script and
`references/ats-formula.md` are the **single source of truth** for the
formula, the window, revert attribution, promotion-PR deduplication and stacked-PR netting. Do
not recompute scores yourself, re-implement the rules, or hand-edit table
rows. Your job is to run the script, review its output, and write the
narrative.

## Step 1 — Preconditions

- Read `~/.ats-tracker/config.json`. If it does not exist, tell the user to
  run the configure-ats skill first and stop.
- `GITHUB_TOKEN` must be set in the environment (scopes `repo`, `read:org`).
  If it is not, stop and say so. Never print or echo the token.

## Step 2 — Window end date

`windowEnd` is the date the user gave ("date range ending 11/30/2026" →
`2026-11-30`); if none was given, use today. The script derives
`windowStart = windowEnd − windowDays + 1`.

## Step 3 — Run the script

```bash
python3 "${CLAUDE_PLUGIN_ROOT}/scripts/ats.py" --end <windowEnd> \
  --json /tmp/ats-<windowEnd>.json --markdown /tmp/ats-<windowEnd>.md
```

It makes GitHub REST GET requests only, handles pagination and rate limits
(it may pause for a minute on the search API), and finds the prior report in
`config.reportPath` automatically (override with `--prior <file>`). If it
exits non-zero, report its error message (which API call failed, which token
scopes are needed) and stop.

## Step 4 — Review the output

Read the JSON. Check, and mention in the notes where relevant:
- `anomalies`: single PRs that dominate a developer's week (very large
  additions, branch-sync/merge titles such as "Merge main into …"), with
  `atsWithoutThisPR` for context, plus unmatched promotion PRs. Flag them;
  do **not** remove them from the table.
- `excludedPromotionPRs`: list what was deduplicated and against which PR.
- `stackedPRsNetted`: list the stacked PRs that were netted (parent, child,
  lines subtracted), call out any `floored: true` entries as approximate, and
  mention large netted amounts in the narrative.
- `reverts`: any `unresolved: true` attribution must be called out.
- Sanity: members/repos counts vs the prior report, zero-PR weeks, anything
  that looks like a data problem (e.g. API returned far fewer PRs than usual).
- `weekOverWeek`: prior average and developers whose score dropped > 2.

## Step 5 — Write the report

Start from the script's markdown skeleton (`/tmp/ats-<windowEnd>.md`). Keep
the header, results table, team-average line and "Formula used" section
**verbatim**. Replace the `<!-- NARRATIVE … -->` marker with:

- `## Summary` (3–5 sentences): team average and week-over-week change;
  anyone with churn above 30%; anyone whose score dropped more than 2 points;
  count of no-activity members; context such as holidays.
- `## Notes / data-quality caveats`: the review findings from Step 4.

## Step 6 — Save outputs

1. Write the report as `YYYY-MM-DD-ats-report.md` (the window end date) in
   `config.reportPath`.
2. Update `~/.ats-tracker/state.json`:
```json
{
  "lastRunDate": "YYYY-MM-DD",
  "lastReportPath": "~/ats-reports/YYYY-MM-DD-ats-report.md"
}
```

Show the report inline and confirm the save path to the user.
