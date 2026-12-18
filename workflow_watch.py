#!/usr/bin/env python3
"""WORKFLOW WATCH - every scheduled job in both repos, escalated to Telegram (Peter, Dec 16 2026: "I should never discover
another five-day outage myself").

Why: Model Lab timed out five days running (Dec 11-15) and its only alarm went to ntfy; the Novig dispatch census failed
~100 times on Dec 16 and nothing escalated. feed_watch covered three feeds by name. This covers every workflow that runs
on a schedule or a chained trigger, in sharp-monitor AND novig-runner, plus a named list of dispatch-only jobs that are
expected to run (Model Lab daily) or must never fail (live orders).

Conditions (pure, from run lists; keys are stable so feed_watch alerts once, reminds, and reports RECOVERED):
  WF_FAIL:<repo>/<wf>    newest N finished runs all failed (failure / timed_out / startup_failure, or `cancelled` after
                         running >= 85% of the job timeout - a timeout reports as cancelled; a queue drop does not run)
  WF_STALE:<repo>/<wf>   no successful run for 1.25 x the longest gap in its recent history + 30 min (learned per job,
                         so an overnight pause is not an outage, while a missed daily report is caught within ~31 h)
  WF_STUCK:<repo>/<wf>   a run queued > 30 min (self-hosted runner offline) or in progress > timeout + 15 min (dead runner)
  WF_UNREADABLE:<repo>   the run history itself cannot be read - health of that repo is UNKNOWN, which is itself an alert
Counts and names only; nothing financial.
"""
import json
import os
import re
import subprocess
from datetime import datetime, timedelta, timezone

# Dec 16: WF_FAIL also fires on FLAPPING - 3+ of the last 5 real runs failed with no 2 in a row.
FAIL_CONCL = ("failure", "timed_out", "startup_failure")
# Dispatch-only jobs that must be watched anyway: (file, failures-in-a-row to alarm, watch staleness)
EXTRA = {
    "faros4life/sharp-monitor": {"model-lab.yml": (1, True)},
    "faros4life/novig-runner": {"novig-live-order.yml": (1, False)},
}
# A failure on these is a money-path failure: one is enough
CRITICAL = {"executor-dry-run.yml", "novig-live-order.yml", "novig-dispatch-census.yml", "novig-order-status.yml"}
SKIP_PREFIX = ("research-",)   # one-off research jobs: their failures are reported by the research itself
STUCK_QUEUED_MIN = 30


def tp(s):
    return datetime.fromisoformat(str(s).replace("Z", "+00:00")) if s else None


def wf_meta(path):
    """(scheduled_or_chained, timeout_min) from a workflow file. Timeout = the longest job timeout (default 360)."""
    try:
        t = open(path).read()
    except OSError:
        return False, 360
    sched = bool(re.search(r"^\s*(schedule|workflow_run):", t, re.M))
    tos = [int(x) for x in re.findall(r"^\s{4}timeout-minutes:\s*(\d+)", t, re.M)]
    return sched, (max(tos) if tos else 360)


def watch_list(repo, wf_dir):
    """{workflow file: (fail_n, watch_stale, timeout_min)} for one repo, from its checked-out workflow directory."""
    out = {}
    try:
        files = sorted(f for f in os.listdir(wf_dir) if f.endswith((".yml", ".yaml")))
    except OSError:
        return None   # the workflow definitions themselves are missing: reported, never read as "nothing to watch"
    for f in files:
        if f.startswith(SKIP_PREFIX):
            continue
        sched, to = wf_meta(os.path.join(wf_dir, f))
        if sched:
            out[f] = (1 if f in CRITICAL else 2, True, to)
        elif f in EXTRA.get(repo, {}):
            n, st = EXTRA[repo][f]
            out[f] = (n, st, to)
    return out


def ran_long(r, timeout_min):
    """A `cancelled` run that executed for >= 85% of its timeout: the timeout killed it (CLAUDE.md: a timed-out job
    reports as cancelled). A run dropped from the concurrency queue barely starts and is not a failure."""
    s, u = tp(r.get("run_started_at") or r.get("createdAt")), tp(r.get("updated_at") or r.get("updatedAt"))
    return bool(s and u and (u - s).total_seconds() >= 0.85 * timeout_min * 60)


def is_fail(r, timeout_min):
    c = r.get("conclusion")
    return c in FAIL_CONCL or (c == "cancelled" and ran_long(r, timeout_min))


def evaluate(now, repo, runs_by_wf, meta):
    """{condition key: detail} currently true for one repo. runs_by_wf: {wf: [runs newest first]} (REST shape:
    created_at, run_started_at, updated_at, status, conclusion); None = that workflow's list could not be read."""
    bad = {}
    short = repo.split("/")[-1]
    for wf, (fail_n, watch_stale, to) in meta.items():
        runs = runs_by_wf.get(wf)
        if runs is None:
            bad[f"WF_UNREADABLE:{short}/{wf}"] = f"{short}/{wf}: run history could not be read - health UNKNOWN"
            continue
        if not runs:
            continue
        name = f"{short}/{wf}"
        done = [r for r in runs if r.get("status") == "completed"]
        streak = 0
        for r in done:
            if is_fail(r, to):
                streak += 1
            elif r.get("conclusion") in ("cancelled", "skipped"):
                continue   # a queue drop neither breaks nor extends a failure streak
            else:
                break
        recent = [r for r in done if r.get("conclusion") not in ("cancelled", "skipped") or is_fail(r, to)][:5]
        nfail = sum(is_fail(r, to) for r in recent)
        if streak < fail_n and len(recent) >= 4 and nfail >= 3:   # Dec 16: exchange-lag failed 4 of 5, never 2 in a row
            bad[f"WF_FAIL:{name}"] = f"{name} is FLAPPING: {nfail} of its last {len(recent)} runs failed"
        if streak >= fail_n:
            last = tp(done[0].get("created_at")) if done else None
            bad[f"WF_FAIL:{name}"] = (f"{name} has FAILED {streak} run(s) in a row"
                                      + (f", latest {round((now - last).total_seconds() / 3600, 1)} h ago" if last else ""))
        for r in runs:
            c = tp(r.get("created_at"))
            if not c:
                continue
            if r.get("status") == "queued" and now - c > timedelta(minutes=STUCK_QUEUED_MIN):
                bad[f"WF_STUCK:{name}"] = (f"{name} has a run QUEUED {round((now - c).total_seconds() / 60)} min - "
                                           f"no runner is picking it up")
                break
            s = tp(r.get("run_started_at")) or c
            if r.get("status") == "in_progress" and now - s > timedelta(minutes=to + 15):
                bad[f"WF_STUCK:{name}"] = (f"{name} has a run IN PROGRESS {round((now - s).total_seconds() / 60)} min "
                                           f"(timeout {to}) - the runner is likely dead")
                break
        alive = any(r.get("status") == "in_progress" and (tp(r.get("run_started_at")) or tp(r.get("created_at")))
                    and now - (tp(r.get("run_started_at")) or tp(r.get("created_at"))) <= timedelta(minutes=to + 15)
                    for r in runs)
        if watch_stale and not alive:   # a long looping job (feed-watch) is alive while its run is in progress
            created = sorted((tp(r.get("created_at")) for r in runs if r.get("created_at")), reverse=True)
            if wf in EXPECTED_GAP_H:
                # Dec 17: a gated job's real runs are its cron plus a due backstop; its 5-minute gate passes say nothing
                # about cadence. Learning the gap from what is left of 30 passes gave "normal 0.1 h" and a false
                # NOT RUNNING for lane-decision-check (cron every 2 h). Its schedule IS the expected gap.
                created = [now, now - timedelta(hours=EXPECTED_GAP_H[wf])] * 2
            if len(created) >= 4:
                gaps = [(a - b).total_seconds() for a, b in zip(created, created[1:])]
                allow = timedelta(seconds=1.25 * max(gaps) + 1800)
                ok = [tp(r.get("created_at")) for r in done if r.get("conclusion") == "success"]
                last_ok = max(ok) if ok else None
                if last_ok is None or now - last_ok > allow:
                    age = f"{round((now - last_ok).total_seconds() / 3600, 1)} h" if last_ok else "ever (none in history)"
                    bad[f"WF_STALE:{name}"] = (f"{name}: no successful run for {age} "
                                               f"(normal longest gap {round(max(gaps) / 3600, 1)} h)")
    return bad


def fetch_runs(repo, wf, n=12):
    if wf in GATED:
        n = 30   # most are gate-only passes, dropped below
    """Newest n runs of one workflow via gh (GH_TOKEN for this repo, WW_TOKEN_<OWNER_REPO> for another). None = unreadable."""
    env = dict(os.environ)
    alt = os.environ.get("WW_TOKEN_" + re.sub(r"\W", "_", repo.split("/")[-1]).upper())
    if alt:
        env["GH_TOKEN"] = alt
    p = subprocess.run(["gh", "api", f"repos/{repo}/actions/workflows/{wf}/runs?per_page={n}",
                        "--jq", "[.workflow_runs[]|{id,created_at,run_started_at,updated_at,status,conclusion,event}]"],
                       capture_output=True, text=True, timeout=60, env=env)
    if p.returncode:
        return None
    try:
        runs = json.loads(p.stdout or "[]")
    except ValueError:
        return None
    if wf not in GATED:
        return runs
    kept = drop_gate_only(repo, runs, env)
    # Dec 17: the newest successful cron / manual run may be older than the last 30 gate passes - add it so a daily job's
    # real run is seen. Two cheap filtered list calls; no job lookups.
    for ev in ("schedule", "workflow_dispatch"):
        q = subprocess.run(["gh", "api", f"repos/{repo}/actions/workflows/{wf}/runs?event={ev}&status=success&per_page=1",
                            "--jq", "[.workflow_runs[]|{id,created_at,run_started_at,updated_at,status,conclusion,event}]"],
                           capture_output=True, text=True, timeout=60, env=env)
        try:
            extra = json.loads(q.stdout or "[]") if q.returncode == 0 else []
        except ValueError:
            extra = []
        kept += [r for r in extra if r.get("id") not in {k.get("id") for k in kept}]
    return sorted(kept, key=lambda r: r.get("created_at") or "", reverse=True)


# Dec 17: these run on every deadman completion and do work only when due (backstop_due.py). A pass whose work job was
# skipped is not a run at all for this watch - it would otherwise count as a success and shrink the learned gap.
GATED = {"executed-clv.yml", "pin-early-forward.yml", "lane-decision-check.yml", "research-scorecard.yml",
         "odds-minutes-store.yml"}   # Dec 18: the last two are gated the same way
EXPECTED_GAP_H = {"executed-clv.yml": 24, "pin-early-forward.yml": 24, "lane-decision-check.yml": 2,
                  "research-scorecard.yml": 24, "odds-minutes-store.yml": 24}   # their crons


def drop_gate_only(repo, runs, env=None):
    out = []
    for r in runs[:30]:
        if r.get("event") == "workflow_run" and r.get("status") != "completed":
            continue   # Dec 17: an unfinished gate pass is not evidence of a run either way
        if r.get("event") == "workflow_run" and r.get("status") == "completed":
            p = subprocess.run(["gh", "api", f"repos/{repo}/actions/runs/{r.get('id')}/jobs",
                                "--jq", "[.jobs[]|select(.name!=\"gate\")|.conclusion]"],
                               capture_output=True, text=True, timeout=60, env=env)
            try:
                concl = json.loads(p.stdout or "[]")
            except ValueError:
                concl = []
            if p.returncode == 0 and concl and all(c == "skipped" for c in concl):
                continue
        out.append(r)
    return out


def check(now, repos):
    """repos: [(repo, workflow dir)]. Returns {key: detail} across all of them."""
    bad = {}
    for repo, d in repos:
        meta = watch_list(repo, d)
        if meta is None:
            bad[f"WF_UNREADABLE:{repo.split('/')[-1]}"] = (f"{repo}: its workflow definitions could not be loaded - every "
                                                          f"job there is UNWATCHED until this clears")
            continue
        runs = {wf: fetch_runs(repo, wf) for wf in meta}
        if all(v is None for v in runs.values()):
            bad[f"WF_UNREADABLE:{repo.split('/')[-1]}"] = (f"{repo}: the run history cannot be read at all - every job "
                                                          f"there is UNWATCHED until this clears")
            continue
        bad.update(evaluate(now, repo, runs, meta))
    return bad


def repos_from_env():
    """WW_REPOS='owner/repo=path,owner/repo=path' (default: this repo's own workflow directory)."""
    spec = os.environ.get("WW_REPOS") or f"{os.environ.get('GITHUB_REPOSITORY') or 'faros4life/sharp-monitor'}=.github/workflows"
    return [tuple(x.split("=", 1)) for x in spec.split(",") if "=" in x]


if __name__ == "__main__":
    for k, v in sorted(check(datetime.now(timezone.utc), repos_from_env()).items()):
        print(k, "|", v)
