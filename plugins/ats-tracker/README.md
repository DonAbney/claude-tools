# ATS Tracker — GoFMX

Weekly AI Developer Throughput Score (ATS) reporting for the
[GoFMX GitHub organization](https://github.com/GoFMX), built for **Claude Code**.

## Components

| Component        | Type       | Purpose                                                       |
|------------------|------------|---------------------------------------------------------------|
| `/calculate-ats` | Command    | Fetches all org members & repos live, computes weekly report  |
| `/configure-ats` | Command    | One-time setup — token check, exclusions, tuning parameters   |
| `SessionStart`   | Hook       | Reminds you when a weekly report is overdue on session start  |
| `github`         | MCP server | Reads org members, repos, PRs, and commit stats from GitHub   |

## Installation

### 1. Install the plugin

```bash
claude plugin install ./ats-tracker.plugin
```

### 2. Set a GitHub token

Create a personal access token at https://github.com/settings/tokens
with scopes: `repo`, `read:org`, `read:user`.

```bash
# Add to ~/.zshrc or ~/.bashrc
export GITHUB_TOKEN=ghp_your_token_here
```

### 3. Configure

```
/configure-ats
```

### 4. Run your first report

```
/calculate-ats
```

## Commands

| Command           | What it does                                          |
|-------------------|-------------------------------------------------------|
| `/calculate-ats`  | Generates this week's ATS report for all GoFMX members |
| `/configure-ats`  | Opens setup / updates exclusions or weights           |

## Auto-discovery

Every `/calculate-ats` run fetches the current member and repo list live
from GitHub. New hires appear automatically; departed members drop out.
Use `/configure-ats` to set permanent exclusions.

## Configuration file

`~/.ats-tracker/config.json`:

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

See `references/ats-formula.md` for the full formula specification.
