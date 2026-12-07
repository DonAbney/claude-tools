---
description: Set up or update ATS tracker config for the GoFMX org
allowed-tools: mcp__github__list_org_members, mcp__github__list_org_repos, Bash, Read, Write
---

Set up or update the ATS tracker configuration for the GoFMX GitHub organization.

## Step 1 — Check for existing config

Read `~/.ats-tracker/config.json`.
- If it exists, show current values and ask what the user wants to change.
- If not, run full setup.

## Step 2 — Verify GitHub token

Run `echo $GITHUB_TOKEN`. If empty, warn the user:

> GITHUB_TOKEN is not set. Set a personal access token with `repo`,
> `read:org`, and `read:user` scopes in your shell profile, then re-run
> `/configure-ats`.

Stop here if the token is missing.

## Step 3 — Auto-discover members and repos

Using the `github` MCP server, fetch:
1. All current members of the `GoFMX` org
2. All non-archived repositories in the `GoFMX` org

Show a summary:
> Found <N> members and <N> repositories in https://github.com/GoFMX.
> All will be included by default.

Ask: "Any members or repos to exclude? If not, say 'looks good'."

Record exclusions in `excludeMembers` / `excludeRepos`; otherwise leave
both as empty arrays.

## Step 4 — Collect tuning parameters

Prompt for each (accept default on skip):

| Parameter | Question | Default |
|-----------|----------|---------|
| `windowDays` | Reporting window length in days? | 7 |
| `baselineFilesPerPR` | Typical files changed per PR on your team? | 5 |
| `prWeight` | Weight for PR velocity (0–1; LOC weight = 1 minus this)? | 0.6 |
| `reportPath` | Where to save reports? | ~/ats-reports/ |

## Step 5 — Write config

Write `~/.ats-tracker/config.json` (create dir if needed):

```json
{
  "githubOrg": "GoFMX",
  "githubOrgUrl": "https://github.com/GoFMX",
  "teamMode": "auto",
  "excludeMembers": [],
  "excludeRepos": [],
  "windowDays": 7,
  "baselineFilesPerPR": 5,
  "prWeight": 0.6,
  "locWeight": 0.4,
  "reportPath": "~/ats-reports/"
}
```

`locWeight` is always `1 - prWeight`; compute and store it automatically.

## Step 6 — Initialise state file

If `~/.ats-tracker/state.json` does not exist, create it:
```json
{ "lastRunDate": null, "lastReportPath": null }
```

## Step 7 — Confirm

Tell the user:
- Configuration saved. Team and repos are fetched live on every report run.
- New org members appear automatically — no reconfiguration needed.
- Run `/calculate-ats` to generate the first report.
