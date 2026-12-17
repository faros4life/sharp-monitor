#!/usr/bin/env python3
"""Dec 17: GitHub's cron skips scheduled runs in this repo (lane-decision-check fired 2 of 8 times overnight; executed-clv
and pin-early-forward never fired). Those workflows now also run on every completed deadman run (deadman is dispatched
externally every 15 min). This gate lets the work go ahead only inside the 20 minutes after a due time (HH:40 UTC of a
listed hour) and only if no scheduled or dispatched run has already started since that due time. Two backstop passes can
land in one window (deadman is irregular); every gated job is read-only reporting, so a rare repeat is harmless.
Writes due=true|false to GITHUB_OUTPUT. Usage: backstop_due.py <workflow file> <hour,hour,...>"""
import json
import os
import sys
import urllib.request
from datetime import datetime, timedelta, timezone

WINDOW = timedelta(minutes=20)


def due_since(now, hours):
    cands = [now.replace(hour=h, minute=40, second=0, microsecond=0) for h in hours]
    cands += [c - timedelta(days=1) for c in cands]
    past = [c for c in cands if c <= now]
    return max(past) if past else None


def is_due(now, hours, runs):
    since = due_since(now, hours)
    if since is None or now - since >= WINDOW:
        return False
    for r in runs:
        if r.get("event") in ("schedule", "workflow_dispatch"):
            c = datetime.fromisoformat(str(r["created_at"]).replace("Z", "+00:00"))
            if c >= since:
                return False
    return True


def main():
    wf, hours = sys.argv[1], tuple(int(h) for h in sys.argv[2].split(","))
    repo = os.environ["GITHUB_REPOSITORY"]
    req = urllib.request.Request(f"https://api.github.com/repos/{repo}/actions/workflows/{wf}/runs?per_page=20",
                                 headers={"Authorization": f"Bearer {os.environ['GITHUB_TOKEN']}",
                                          "Accept": "application/vnd.github+json", "User-Agent": "sharp-monitor"})
    runs = json.loads(urllib.request.urlopen(req, timeout=20).read().decode()).get("workflow_runs") or []
    due = is_due(datetime.now(timezone.utc), hours, runs)
    print(f"backstop gate {wf}: due={due}")
    with open(os.environ["GITHUB_OUTPUT"], "a") as fh:
        fh.write(f"due={'true' if due else 'false'}\n")


if __name__ == "__main__":
    main()
