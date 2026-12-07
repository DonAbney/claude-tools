---
name: configure-ats
description: >
  Use this skill when the user says "set up ATS tracker", "configure the
  throughput report", "add a developer to ATS tracking", "change the ATS
  baseline", "update my team list", or "change the report weights". Also
  use on first run when ~/.ats-tracker/config.json does not exist.
metadata:
  version: "0.3.0"
---

# Configure ATS Tracker

Guide the user through setting up or updating the ATS tracker configuration
for the GoFMX GitHub organization. By default the tracker includes all org
members and all repos automatically — no manual lists required.

## Step 1 — Check for existing config

Read `~/.ats-tracker/config.json`.

- If it exists, show the current values and ask the user what they want to change.
- If it does not exist, proceed with full setup.

## Step 2 — Verify GitHub token

Check that the `GITHUB_TOKEN` environment variable is set:
```
echo $GITHUB_TOKEN
```

If it is empty or unset, warn the user:
> "The GITHUB_TOKEN environment variable is not set. The plugin needs a
> GitHub personal access token with `repo`, `read:org`, and `read:user`
> scopes to query the GoFMX organization. Set it in your shell profile
> or Cowork environment settings before running reports."

Stop here if the token is missing.

## Step 3 — Auto-discover org members and repos

Use the `github` MCP server to fetch live data from the GoFMX org:

1. **Members** — list all members of the `GoFMX` GitHub organization.
   Collect their GitHub usernames (logins).
2. **Repos** — list all repositories in the `GoFMX` organization.
   Collect repo names. Exclude archived repos by default.

Show the user a summary:
> "Found X members and Y repositories in https://github.com/GoFMX.
> By default the weekly report will cover all of them."

## Step 4 — Ask about optional overrides

Ask the user if they want to exclude anyone or any repos from tracking.
Present the discovered lists and let them opt out rather than opt in.

Example prompt:
> "Any members or repos you'd like to exclude? If not, just say 'looks good'."

If they provide exclusions, record them in `config.excludeMembers` and
`config.excludeRepos`. Otherwise leave those fields as empty arrays.

## Step 5 — Collect tuning parameters

Ask for (or confirm) the following. Use defaults if the user skips:

| Field | Prompt | Default |
|-------|--------|---------|
| `windowDays` | "How many days per reporting window?" | 7 |
| `baselineFilesPerPR` | "What's the typical number of files changed per PR? This sets the complexity baseline (1.0 = normal)." | 5 |
| `prWeight` | "What weight for PR velocity? (0.0–1.0; LOC weight = 1 minus this)" | 0.6 |
| `reportPath` | "Where should reports be saved?" | ~/ats-reports/ |

## Step 6 — Write config

Write to `~/.ats-tracker/config.json`, creating the directory if needed:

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

`teamMode: "auto"` means members and repos are re-discovered from GitHub
at report time — the config never needs updating when the team changes.
`locWeight` is always `1 - prWeight`; compute and store it automatically.

## Step 7 — Initialise state file

If `~/.ats-tracker/state.json` does not exist, create it:

```json
{
  "lastRunDate": null,
  "lastReportPath": null
}
```

## Step 8 — Confirm and next steps

Tell the user:
- Configuration saved. Team and repos will be fetched live from GitHub each run.
- If the team changes, no reconfiguration is needed — new members appear automatically.
- Run "calculate ATS" to generate the first report.
