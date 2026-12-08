# ATS Formula Reference

Implemented by `scripts/ats.py` (plugin root). This document and that script
are the source of truth; change both together.

Version 1.0 — GoFMX Engineering

## Full Formula

```
ATS = (PR_component + LOC_component) × churn_penalty
```

Where:

```
PR_component     = (PRs_merged / weeks) × PR_weight × 10 × complexity
LOC_component    = max(0, net_LOC_per_week / 100) × LOC_weight
churn_penalty    = max(0, 1 − (lines_reverted / lines_committed))
complexity       = min(3.0, avg_files_per_PR / baseline_files_per_PR)
net_LOC_per_week = (lines_committed − lines_reverted) / weeks
```

## GitHub Data Mapping

| Formula input     | GitHub field       | Notes                                     |
|-------------------|--------------------|-------------------------------------------|
| PRs merged        | `is:merged` count  | Non-revert PRs only                       |
| avg_files_per_PR  | `changed_files`    | Average across non-revert merged PRs      |
| lines_committed   | sum of `additions` | Non-revert PRs only                       |
| lines_reverted    | sum of `deletions` | See Revert Attribution below              |

## Default Weights

| Parameter          | Default | Notes                                          |
|--------------------|---------|------------------------------------------------|
| prWeight           | 0.60    | PRs capture intent and review cycles           |
| locWeight          | 0.40    | LOC is a secondary, noisier signal             |
| baselineFilesPerPR | 5       | Tune to GoFMX's typical PR breadth            |
| complexity cap     | ×3.0    | Prevents one large PR distorting the score     |

## Score Thresholds

| Score   | Classification  | Suggested action              |
|---------|-----------------|-------------------------------|
| ≥ 8.0   | High throughput | Recognise; watch for burnout  |
| 4.0–7.9 | Moderate        | Monitor trend direction        |
| 1.0–3.9 | Low throughput  | Investigate blockers          |
| < 1.0   | Net negative    | Manager conversation          |

## Window Boundaries

`windowStart = windowEnd − windowDays + 1`, so a 7-day window covers exactly
7 calendar days (e.g. `windowEnd−6 .. windowEnd`). This is deliberately one
day short of a naive subtraction: `windowStart = windowEnd − windowDays`
would make each week's start date equal the *previous* week's end date, and
since the GitHub search uses an inclusive `merged:start..end` range, any PR
merged exactly on that shared date would be double-counted across both
reports. Consecutive weekly reports must have adjacent, non-overlapping
windows.

## Auto-discovery

With `teamMode: "auto"`, org members and repos are fetched live on every
run. New hires and new repos are included automatically. Archived repos are
excluded. Use `excludeMembers` / `excludeRepos` in config for permanent
opt-outs.

## Revert Detection

Revert PRs are identified by the title prefix `Revert "` — the title GitHub
generates when using the Revert button on a merged PR. Manual reverts not
using this convention will not be detected as reverts.

## Revert Attribution

A revert's `lines_reverted` impact is charged to the **original author of the
reverted PR**, not to whoever merged the revert. Reverting someone else's
broken code is cleanup work, not poor throughput — the churn penalty exists
to catch developers whose own code gets rolled back, not developers who roll
back other people's code.

Resolution: GitHub's revert-button title is `Revert "<original PR title>"`.
For each revert PR, strip the `Revert "` prefix and trailing `"` to recover
the original title, then search **the same repo** for a non-revert PR with
that exact title, merged before the revert. GitHub truncates long revert
titles with `…` (and drops the closing quote); a recovered title ending in `…`
matches a PR whose title starts with that prefix (prefix ≥ 20 characters). If more than one PR shares that
title (e.g. the same ticket was reworked and re-merged under an identical
title after the revert), pick the one merged most recently before the
revert's merge time — never one merged after it. Attribute the revert's
`deletions` to that PR's author as `lines_reverted`; the reverter's own
`lines_committed`/`lines_reverted` are unaffected by having merged the
revert.

If no matching original PR can be found in the fetched data (commonly
because it was merged before the current reporting window), fall back to
charging the reverter, as before, and note this as an unresolved
attribution in the report — do not silently drop the revert's impact.

## Promotion-PR Deduplication

Some repos (observed in `fmx-benchmarking`) merge a feature to a staging
branch via a normal PR, then open a **second** PR — titled like
`Promote staging → main: <description>` or `chore: promote staging to main
(#N)` — that re-merges the exact same diff into `main`. Counted naively,
this charges the same lines to the same author twice.

Detection: a merged PR is a **promotion candidate** if any of these holds
(title checks case-insensitive):

1. head branch `staging` → base branch `main`/`master` (structural signal,
   independent of title wording);
2. title contains `promot` and one of `staging`, `main`, `master`, `prod`,
   `production` — catches `Promote staging: <description>` (used in
   `fmx-workbench`), which has no literal `main`;
3. title contains `staging` and one of `main`, `master`, `prod`,
   `production` — catches `Release staging to main` style titles.

Detection never excludes a PR by itself; only the exact-diff match below does.

Resolution: for each promotion candidate, look in **the same repo** for another
non-candidate PR with **identical `additions`, `deletions` and
`changed_files`**, merged
before it. If more than one match exists, pick the one merged most recently
before the promotion PR. If found, the promotion PR is a confirmed
duplicate — **exclude it entirely from scoring** (it does not count toward
`mergedPRCount`, `totalFilesChanged`, or `linesCommitted` for anyone; the
original PR already credits its author).

If no exact-diff match is found, count the promotion PR normally. This is
common when a promotion PR squashes many direct-to-staging commits that
were never opened as their own reviewable PRs — in that case the promotion
PR may be the *only* record of that work, not a duplicate, and dropping it
would under-count real work. Note any such large, unmatched promotion PR in
the report rather than silently accepting or excluding it.

## Stacked-PR Netting

Stacked PRs (PR B targets the head branch of PR A; B merges into A's branch,
then A merges into `staging`/`main`) are counted twice if taken at face value:
A's diff against its own base already contains B's lines. `ats.py` nets them.

Detection, per repo: PR *C* is a **child** of PR *P* if `C.base_ref == P.head_ref`,
both are merged, non-revert PRs, and **C merged before P**. Children are
found from the fetched window PRs and, for every counted PR whose `head_ref` is
not the repo's default branch, `main`, `master` or `staging`, from
`GET /repos/{org}/{repo}/pulls?state=closed&base=<head_ref>`. That second lookup
catches cross-week stacks (child merged in an earlier week) and children by
authors outside the tracked member list. A child that merged more than 60 days
before its parent is ignored (branch-name reuse, not a stack). Revert PRs are
never treated as children.

Netting: a parent's counted `additions`, `deletions` and `changed_files` are its
raw values minus the raw values of its direct children, each floored at 0. A
child's raw diff already contains its own children, so chains net correctly:
A→B→C yields A−B, B−C and C, i.e. every PR keeps only its own lines. The
netted values are used everywhere the score uses them (files/complexity,
additions/churn, LOC component, big-PR anomaly checks). Each PR still counts as
one PR, and each author keeps credit for their own netted lines. Raw values stay
in `prs[]`; netted values are `net_additions`, `net_deletions`,
`net_changed_files`. Every subtraction is listed in `stackedPRsNetted`
(parent, child, lines subtracted) and in the report's "Stacked PRs netted"
section. Promotion-PR matching and revert attribution use raw values.

Approximation: netting assumes the parent's diff contains the child's diff
verbatim. If the parent's own commits rewrite lines the child introduced, or
the child's merge was resolved differently, the split is slightly off (the floor
at 0 catches the worst case, and such entries are flagged `floored`). The exact
method (diffing only the parent's own commits via the compare API) costs more
API calls and was judged not worth it.

Cost: about one extra API call per counted PR with a feature-branch head,
plus one per child not already fetched.

## Limitations

- Does not capture code review quality, test coverage, documentation, or mentorship
- File count is a complexity proxy — does not distinguish PR type or difficulty
- ATS should never be the sole basis for a performance evaluation
