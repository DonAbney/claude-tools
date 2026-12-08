#!/usr/bin/env python3
"""ats.py - deterministic GoFMX AI Throughput Score (ATS) calculator.

Source of truth for the ATS data fetch, exclusion rules and math
(see ../references/ats-formula.md for the human-readable spec).

Read-only: issues GitHub REST GET requests only. Token comes from the
GITHUB_TOKEN environment variable (needs repo + read:org). Python 3.8+ stdlib only.

Usage:
  python3 ats.py --end 2026-11-30 [--config ~/.ats-tracker/config.json]
                 [--json out.json] [--markdown out.md] [--prior path/to/prior-report.md]

--end defaults to today. --markdown writes the deterministic report skeleton
(header, results table, formula section) with a <!-- NARRATIVE --> marker
where the reviewer inserts the summary and notes. --json writes all raw data,
per-developer metrics, exclusions and anomaly flags for review.
"""
import argparse, datetime as dt, glob, json, os, re, sys, time, urllib.error, urllib.parse, urllib.request

API = "https://api.github.com"
SYNC_TITLE = re.compile(r"\bmerge\s+(origin/)?(main|master)\s+into\b|\bsync\b.*\bwith\s+(main|master)\b|\bmerge\s+branch\s+'?(main|master)'?", re.I)
PROMO_TARGETS = ("staging", "main", "master", "prod", "production")
BIG_PR_ADDITIONS = 20000      # flag single PRs above this many additions
BIG_PR_SHARE = 0.80           # ...or carrying >80% of a multi-PR developer's week (if >= 5000 lines)
TRUNK_BRANCHES = ("main", "master", "staging")   # never treated as a stack branch (plus each repo's default branch)
STACK_LOOKBACK_DAYS = 60      # a child merged more than this long before its parent is treated as branch-name reuse


# ----------------------------------------------------------------- GitHub I/O
class GitHub:
    def __init__(self, token):
        self.token = token
        self.calls = 0

    def _req(self, url):
        for attempt in range(8):
            req = urllib.request.Request(url, headers={
                "Authorization": f"Bearer {self.token}",
                "Accept": "application/vnd.github+json",
                "X-GitHub-Api-Version": "2022-11-28",
                "User-Agent": "ats-tracker"}, method="GET")
            try:
                self.calls += 1
                with urllib.request.urlopen(req, timeout=60) as r:
                    return json.loads(r.read().decode()), r.headers
            except urllib.error.HTTPError as e:
                hdr = e.headers or {}
                if e.code in (403, 429) and (hdr.get("Retry-After") or hdr.get("X-RateLimit-Remaining") == "0"
                                             or "rate limit" in (e.read().decode(errors="ignore").lower())):
                    if hdr.get("Retry-After"):
                        wait = int(hdr["Retry-After"])
                    elif hdr.get("X-RateLimit-Reset"):
                        wait = max(1, int(hdr["X-RateLimit-Reset"]) - int(time.time()) + 2)
                    else:
                        wait = 60
                    print(f"[ats] rate limited; sleeping {wait}s", file=sys.stderr)
                    time.sleep(min(wait, 900))
                    continue
                if e.code >= 500 and attempt < 7:
                    time.sleep(2 ** attempt)
                    continue
                raise SystemExit(f"GitHub API GET {url} failed: HTTP {e.code}. "
                                 "Token needs scopes repo, read:org.")
            except urllib.error.URLError as e:
                if attempt < 7:
                    time.sleep(2 ** attempt); continue
                raise SystemExit(f"GitHub API GET {url} failed: {e}")
        raise SystemExit(f"GitHub API GET {url}: retries exhausted")

    def paged(self, path, params=None, key=None):
        params = dict(params or {}, per_page=100)
        url = f"{API}{path}?{urllib.parse.urlencode(params)}"
        out = []
        while url:
            data, hdr = self._req(url)
            out.extend(data[key] if key else data)
            m = re.search(r'<([^>]+)>;\s*rel="next"', hdr.get("Link", "") or "")
            url = m.group(1) if m else None
        return out

    def get(self, path):
        return self._req(f"{API}{path}")[0]


# ------------------------------------------------------------------- rules
def is_revert(title):
    return title.startswith('Revert "')

def title_matches(candidate, recovered):
    """Exact title match; GitHub truncates long revert titles with '…', so a
    recovered title ending in '…' matches any title starting with its prefix."""
    if candidate == recovered:
        return True
    if recovered.endswith("…"):
        pre = recovered[:-1].rstrip()
        return len(pre) >= 20 and candidate.rstrip("…").startswith(pre)
    return False

def is_promotion_candidate(pr):
    """Widened promotion-PR detection (candidate only; exclusion needs an exact-diff match)."""
    t = pr["title"].lower()
    if pr.get("head_ref") == "staging" and pr.get("base_ref") in ("main", "master"):
        return True
    if "promot" in t and any(re.search(rf"\b{w}\b", t) for w in PROMO_TARGETS):
        return True
    if re.search(r"\bstaging\b", t) and any(re.search(rf"\b{w}\b", t) for w in ("main", "master", "prod", "production")):
        return True
    return False

def parse_ts(s):
    return dt.datetime.strptime(s, "%Y-%m-%dT%H:%M:%SZ")

def net_stacked_prs(gh, org, prs, counted, default_branch):
    """Stacked-PR netting. A PR whose base_ref equals another merged PR's head_ref (same repo) is
    that PR's child and merged first; the parent's diff against its own base already contains the
    child's lines, so the child's additions/deletions/changed_files are subtracted from the parent
    (floored at 0). Children are subtracted at their RAW size, because a child's raw diff already
    contains its own children - so a chain A->B->C nets to A-B, B-C, C, i.e. each PR keeps only
    its own lines. Raw values are never modified; the netted values are stored in net_* fields.

    Children come from (a) the fetched window PRs and (b) a GET /pulls?state=closed&base=<head_ref>
    per counted PR whose head_ref is a feature branch, which also finds children merged in earlier
    weeks (or authored by non-members). Returns the list of subtractions."""
    known = {(p["repo"], p["number"]): p for p in prs}
    window_keys = set(known)
    detail_cache, query_cache = {}, {}
    for p in prs:
        p["net_additions"], p["net_deletions"], p["net_changed_files"] = p["additions"], p["deletions"], p["changed_files"]
    netted = []
    for par in counted:
        repo, head = par["repo"], par["head_ref"]
        if head in TRUNK_BRANCHES or head == default_branch.get(repo):
            continue
        qk = (repo, head)
        if qk not in query_cache:
            q = urllib.parse.urlencode({"state": "closed", "base": head, "sort": "updated",
                                        "direction": "desc", "per_page": 100})
            query_cache[qk] = [c for c in gh.get(f"/repos/{org}/{repo}/pulls?{q}") if c.get("merged_at")]
        t_par = parse_ts(par["merged_at"])
        kids = []
        for c in query_cache[qk]:
            if c["number"] == par["number"] or c["head"]["ref"] == head or c["title"].startswith('Revert "'):
                continue
            if not (c["merged_at"] < par["merged_at"]):
                continue                                    # only net a child that merged before the parent
            if (t_par - parse_ts(c["merged_at"])).days > STACK_LOOKBACK_DAYS:
                continue
            k = (repo, c["number"])
            if k not in known:
                if k not in detail_cache:
                    detail_cache[k] = gh.get(f"/repos/{org}/{repo}/pulls/{c['number']}")
                d = detail_cache[k]
                known[k] = {"repo": repo, "number": d["number"], "author": d["user"]["login"], "merged_at": d["merged_at"],
                            "additions": d["additions"], "deletions": d["deletions"], "changed_files": d["changed_files"]}
            kids.append((known[k], k not in window_keys))
        kids.sort(key=lambda kv: kv[0]["merged_at"])
        for kid, outside in kids:
            sub = {}
            for raw, net in (("additions", "net_additions"), ("deletions", "net_deletions"), ("changed_files", "net_changed_files")):
                sub[raw] = min(kid[raw], par[net])          # floor at 0
                par[net] -= sub[raw]
            netted.append({"parent": f"{repo}#{par['number']}", "parentAuthor": par["author"],
                           "child": f"{repo}#{kid['number']}", "childAuthor": kid["author"],
                           "childMergedAt": kid["merged_at"], "childOutsideWindow": outside,
                           "additions": sub["additions"], "deletions": sub["deletions"], "changedFiles": sub["changed_files"],
                           "floored": (sub["additions"], sub["changed_files"]) != (kid["additions"], kid["changed_files"])})
    return netted

def rating(score):
    if score >= 8.0: return "High throughput"
    if score >= 4.0: return "Moderate"
    if score >= 1.0: return "Low"
    return "Net negative"


# -------------------------------------------------------------------- main
def main():
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("--end", help="window end date YYYY-MM-DD (or MM/DD/YYYY); default today")
    ap.add_argument("--config", default="~/.ats-tracker/config.json")
    ap.add_argument("--json", help="write full results JSON here")
    ap.add_argument("--markdown", help="write report skeleton markdown here")
    ap.add_argument("--prior", help="prior report .md for week-over-week (default: latest report before --end in reportPath)")
    a = ap.parse_args()

    cfg = json.load(open(os.path.expanduser(a.config)))
    token = os.environ.get("GITHUB_TOKEN")
    if not token:
        raise SystemExit("GITHUB_TOKEN is not set (needs repo, read:org).")
    if a.end and "/" in a.end:
        end = dt.datetime.strptime(a.end, "%m/%d/%Y").date()
    else:
        end = dt.date.fromisoformat(a.end) if a.end else dt.date.today()
    wdays = int(cfg.get("windowDays", 7))
    start = end - dt.timedelta(days=wdays - 1)
    weeks = wdays / 7
    prw, locw, base = float(cfg["prWeight"]), float(cfg["locWeight"]), float(cfg["baselineFilesPerPR"])
    org = cfg["githubOrg"]
    gh = GitHub(token)

    # Step 3: auto-discovery
    members = sorted(m["login"] for m in gh.paged(f"/orgs/{org}/members")
                     if m["login"] not in set(cfg.get("excludeMembers", [])))
    repo_objs = [r for r in gh.paged(f"/orgs/{org}/repos", {"type": "all"})
                 if not r.get("archived") and r["name"] not in set(cfg.get("excludeRepos", []))]
    repos = sorted(r["name"] for r in repo_objs)
    repo_set, member_set = set(repos), set(members)
    default_branch = {r["name"]: r.get("default_branch") for r in repo_objs}

    # Step 4: merged PRs in window, authored by tracked members, in scoped repos
    q = f"is:pr is:merged org:{org} merged:{start.isoformat()}..{end.isoformat()}"
    # one org-wide search (paged, <=1000 hits) instead of one search per member: the
    # search API allows only 30 requests/min. Author/repo scoping is applied below.
    hits = gh.paged("/search/issues", {"q": q, "sort": "created", "order": "asc"}, key="items")
    if len(hits) >= 1000:
        hits = []
        for login in members:
            hits += gh.paged("/search/issues", {"q": f"{q} author:{login}"}, key="items")
    prs = []
    seen = set()
    for h in hits:
        repo = h["repository_url"].rsplit("/", 1)[1]
        if repo not in repo_set or h["user"]["login"] not in member_set:
            continue
        k = (repo, h["number"])
        if k in seen: continue
        seen.add(k)
        d = gh.get(f"/repos/{org}/{repo}/pulls/{h['number']}")
        prs.append({"repo": repo, "number": d["number"], "title": d["title"], "author": d["user"]["login"],
                    "merged_at": d["merged_at"], "additions": d["additions"], "deletions": d["deletions"],
                    "changed_files": d["changed_files"], "head_ref": d["head"]["ref"], "base_ref": d["base"]["ref"],
                    "url": d["html_url"]})
    prs.sort(key=lambda p: (p["merged_at"], p["repo"], p["number"]))

    reverts = [p for p in prs if is_revert(p["title"])]
    forward = [p for p in prs if not is_revert(p["title"])]

    # promotion-PR dedup (widened rule)
    excluded_promos, unmatched_promos = [], []
    cands = [p for p in forward if is_promotion_candidate(p)]
    non_cands = [p for p in forward if not is_promotion_candidate(p)]
    for c in cands:
        matches = [p for p in non_cands if p["repo"] == c["repo"] and p["merged_at"] < c["merged_at"]
                   and (p["additions"], p["deletions"], p["changed_files"]) == (c["additions"], c["deletions"], c["changed_files"])]
        if matches:
            m = max(matches, key=lambda p: p["merged_at"])
            excluded_promos.append({"pr": c, "duplicate_of": f"{m['repo']}#{m['number']}"})
        else:
            unmatched_promos.append(c)
    excl_keys = {(e["pr"]["repo"], e["pr"]["number"]) for e in excluded_promos}
    counted = [p for p in forward if (p["repo"], p["number"]) not in excl_keys]

    # stacked-PR netting (after promotion dedup, which compares raw diffs)
    stacked = net_stacked_prs(gh, org, prs, counted, default_branch)

    # revert attribution
    reverted_by = {}
    revert_notes = []
    for r in reverts:
        orig_title = r["title"][len('Revert "'):]
        if orig_title.endswith('"'): orig_title = orig_title[:-1]
        m = [p for p in forward if p["repo"] == r["repo"] and title_matches(p["title"], orig_title) and p["merged_at"] < r["merged_at"]]
        if m:
            o = max(m, key=lambda p: p["merged_at"])
            who, resolved = o["author"], f"{o['repo']}#{o['number']}"
        else:
            who, resolved = r["author"], None
        reverted_by[who] = reverted_by.get(who, 0) + r["deletions"]
        revert_notes.append({"revert": f"{r['repo']}#{r['number']}", "deletions": r["deletions"],
                             "charged_to": who, "original": resolved, "unresolved": resolved is None})

    # Step 5: ATS per developer
    rows, no_activity, anomalies = [], [], []
    for login in members:
        mine = [p for p in counted if p["author"] == login]
        reverted = reverted_by.get(login, 0)
        if not mine:
            no_activity.append(login)
            continue
        n = len(mine)
        files = sum(p["net_changed_files"] for p in mine)
        adds = sum(p["net_additions"] for p in mine)
        avg_files = files / max(n, 1)
        complexity = min(3.0, avg_files / base)
        churn = max(0.0, 1 - reverted / max(adds, 1))
        pr_c = (n / weeks) * prw * 10 * complexity
        loc_c = max(0.0, (adds - reverted) / weeks / 100) * locw
        ats_raw = (pr_c + loc_c) * churn
        ats = round(ats_raw, 2)
        rows.append({"developer": login, "prs": n, "files": files, "additions": adds, "linesReverted": reverted,
                     "avgFilesPerPR": avg_files, "complexity": complexity, "netLOCPerWeek": (adds - reverted) / weeks,
                     "churnPct": 100 * reverted / max(adds, 1), "ats": ats, "atsRaw": ats_raw, "rating": rating(ats),
                     "prList": [f"{p['repo']}#{p['number']}" for p in mine]})
        big = max(mine, key=lambda p: p["net_additions"])
        share = big["net_additions"] / max(adds, 1)
        if big["net_additions"] >= BIG_PR_ADDITIONS or SYNC_TITLE.search(big["title"]) or (n >= 2 and share >= BIG_PR_SHARE and big["net_additions"] >= 5000):
            rest = [p for p in mine if p is not big]
            if rest:
                rf = sum(p["net_changed_files"] for p in rest); ra = sum(p["net_additions"] for p in rest)
                alt = ((len(rest) / weeks) * prw * 10 * min(3.0, rf / len(rest) / base) + max(0, (ra - reverted) / weeks / 100) * locw) * max(0, 1 - reverted / max(ra, 1))
            else:
                alt = 0.0
            anomalies.append({"developer": login, "pr": f"{big['repo']}#{big['number']}", "title": big["title"],
                              "additions": big["net_additions"], "changed_files": big["net_changed_files"],
                              "shareOfWeek": round(share, 3), "syncLikeTitle": bool(SYNC_TITLE.search(big["title"])),
                              "atsWithoutThisPR": round(alt, 2)})
    rows.sort(key=lambda r: (-r["ats"], r["developer"]))
    no_activity.sort()
    for p in unmatched_promos:
        anomalies.append({"unmatchedPromotionPR": f"{p['repo']}#{p['number']}", "title": p["title"],
                          "author": p["author"], "additions": p["additions"]})

    scores = [r["ats"] for r in rows]
    avg = round(sum(scores) / len(scores), 2) if scores else 0.0
    srt = sorted(r["atsRaw"] for r in rows)
    median = round((srt[len(srt)//2] if len(srt) % 2 else (srt[len(srt)//2-1] + srt[len(srt)//2]) / 2), 2) if srt else 0.0

    # prior report (week-over-week)
    prior = {}
    prior_path = a.prior
    if not prior_path:
        rp = os.path.expanduser(cfg.get("reportPath", "~/ats-reports/"))
        cands_p = sorted(f for f in glob.glob(os.path.join(rp, "*-ats-report.md")) if os.path.basename(f)[:10] < end.isoformat())
        prior_path = cands_p[-1] if cands_p else None
    if prior_path and os.path.exists(prior_path):
        for line in open(prior_path):
            c = [x.strip() for x in line.strip().strip("|").split("|")]
            if len(c) == 8 and re.match(r"^-?[\d.]+$", c[6] or ""):
                prior[c[0]] = float(c[6])
    wow = None
    if prior:
        pv = list(prior.values())
        wow = {"priorReport": prior_path, "priorAverage": round(sum(pv) / len(pv), 2),
               "drops_gt_2": sorted([{"developer": d, "prior": s, "now": next((r["ats"] for r in rows if r["developer"] == d), 0.0)}
                                     for d, s in prior.items() if s - next((r["ats"] for r in rows if r["developer"] == d), 0.0) > 2],
                                    key=lambda x: x["now"] - x["prior"])}

    result = {"org": org, "orgUrl": cfg.get("githubOrgUrl"), "windowStart": start.isoformat(), "windowEnd": end.isoformat(),
              "generated": dt.date.today().isoformat(), "membersTracked": len(members), "reposInScope": len(repos),
              "mergedPRsFetched": len(prs), "mergedPRsCounted": len(counted), "revertPRs": len(reverts),
              "teamAverageATS": avg, "medianATS": median, "noActivity": no_activity,
              "config": {k: cfg[k] for k in ("prWeight", "locWeight", "baselineFilesPerPR", "windowDays")},
              "rows": rows, "excludedPromotionPRs": [{"pr": f"{e['pr']['repo']}#{e['pr']['number']}", "title": e["pr"]["title"],
                                                     "author": e["pr"]["author"], "duplicate_of": e["duplicate_of"]} for e in excluded_promos],
              "stackedPRsNetted": stacked, "reverts": revert_notes, "anomalies": anomalies, "weekOverWeek": wow, "apiCalls": gh.calls, "prs": prs}

    if a.json:
        json.dump(result, open(a.json, "w"), indent=2)
    md = render_md(result)
    if a.markdown:
        open(a.markdown, "w").write(md)
    if not a.json and not a.markdown:
        print(md)
    print(json.dumps({k: result[k] for k in ("windowStart", "windowEnd", "membersTracked", "reposInScope", "mergedPRsFetched",
                                              "mergedPRsCounted", "teamAverageATS", "medianATS", "apiCalls")}), file=sys.stderr)


def render_md(r):
    L = ["# GoFMX Weekly ATS Report",
         f"Organization : {r['orgUrl']}",
         f"Members      : {r['membersTracked']} (all active org members, minus excludeMembers)",
         f"Repos        : {r['reposInScope']} (all active repos, minus excludeRepos)",
         f"Period       : {r['windowStart']} → {r['windowEnd']}",
         f"Generated    : {r['generated']}", "",
         "| Developer | PRs | Avg files/PR | Complexity × | Net LOC/wk | Churn % | ATS | Rating |",
         "|---|---|---|---|---|---|---|---|"]
    for x in r["rows"]:
        L.append(f"| {x['developer']} | {x['prs']} | {x['avgFilesPerPR']:.1f} | {x['complexity']:.2f}× | "
                 f"{x['netLOCPerWeek']:,.0f} | {x['churnPct']:.1f}% | {x['ats']:.2f} | {x['rating']} |")
    for d in r["noActivity"]:
        L.append(f"| {d} | 0 | – | – | – | – | – | No activity |")
    c = r["config"]
    L += ["", f"Team average ATS: {r['teamAverageATS']:.2f} (median {r['medianATS']:.2f}); "
              f"{len(r['noActivity'])} of {r['membersTracked']} members with no activity; "
              f"{r['mergedPRsCounted']} merged PRs counted ({len(r['excludedPromotionPRs'])} duplicate promotion PRs excluded, "
              f"{len(r['stackedPRsNetted'])} stacked-PR overlaps netted).", ""]
    if r["stackedPRsNetted"]:
        L += ["### Stacked PRs netted", "",
              "A parent PR's diff already contains its merged child PRs; the child's lines were subtracted from the parent (child counts in full for its own author):", ""]
        for s in r["stackedPRsNetted"]:
            L.append(f"- {s['parent']} ({s['parentAuthor']}) − {s['child']} ({s['childAuthor']}): "
                     f"−{s['additions']:,} additions, −{s['changedFiles']:,} files"
                     + (" (merged before this window)" if s["childOutsideWindow"] else "") + (" (floored at 0)" if s["floored"] else ""))
        L.append("")
    L += ["<!-- NARRATIVE: summary and notes go here -->", "",
          "## Formula used", "", "```",
          "ATS = (PR_component + LOC_component) × churn_penalty", "",
          "PR_component   = (mergedPRCount / windowWeeks) × prWeight × 10 × complexity",
          "LOC_component  = max(0, netLOCPerWeek / 100) × locWeight",
          "churn_penalty  = max(0, 1 − linesReverted / linesCommitted)",
          "complexity     = min(3.0, avgFilesPerPR / baselineFilesPerPR)", "```", "",
          "Computed by `plugins/ats-tracker/scripts/ats.py` (revert attribution, widened promotion-PR",
          "deduplication, stacked-PR netting and window rules as specified in `references/ats-formula.md`).", "",
          f"This report used: prWeight={c['prWeight']}, locWeight={c['locWeight']}, "
          f"baselineFilesPerPR={c['baselineFilesPerPR']}, windowDays={c['windowDays']}.",
          "Full definitions and score thresholds: `plugins/ats-tracker/references/ats-formula.md`", ""]
    return "\n".join(L)


if __name__ == "__main__":
    main()
