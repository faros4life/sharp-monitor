#!/usr/bin/env python3
"""SHARP ALERT ARCHIVE (Dec 24, 2026). sharp_monitor keeps only the last 45 days in alerts.json (LOG_DAYS), so the oldest
plays silently left every report that reads it. clv/sharp_archive.json holds the graded alerts that have aged out (first
filled from git history). Runs daily (rotation-lanes): copies graded alerts older than 30 days in, 15 days before the cut.
Append-only: an archived record is never changed or removed. Counts only in the log."""
import json
import os
import sys
from datetime import datetime, timedelta, timezone

ARCHIVE = "clv/sharp_archive.json"
DROP = ("prices_at_alert",)          # bulky, not used by any report


def key(a):
    return f"{a.get('alert_utc')}|{a.get('game')}|{a.get('bet')}|{a.get('book_key')}"


def read(path=ARCHIVE):
    """[] only when the file does not exist; unreadable raises, so an update can never overwrite a damaged archive."""
    if not os.path.exists(path):
        return []
    return json.load(open(path))["alerts"]


def merged(live, path=ARCHIVE):
    """Live rows first (newest result), then the archived rows the live file no longer holds."""
    live = [x for x in (live or []) if isinstance(x, dict)]
    have = {key(x) for x in live}
    try:
        old = read(path)
    except Exception as ex:
        print(f"sharp archive UNREADABLE ({type(ex).__name__}) - reports show the last 45 days only")
        old = []
    return live + [x for x in old if key(x) not in have]


def add(old, rows, before):
    have, out = {key(x) for x in old}, list(old)
    for x in rows:
        if isinstance(x, dict) and x.get("result") in ("W", "L", "P") and str(x.get("alert_utc") or "9") < before and key(x) not in have:
            have.add(key(x))
            out.append({k: v for k, v in x.items() if v is not None and k not in DROP})
    return sorted(out, key=lambda x: str(x.get("alert_utc")))


def write(rows, path=ARCHIVE):
    with open(path + ".tmp", "w") as f:
        f.write('{"alerts": [\n' + ",\n".join(json.dumps(x, sort_keys=True) for x in rows) + "\n]}\n")
    os.replace(path + ".tmp", path)


def main():
    old = read()
    live = (json.load(open("alerts.json")) or {}).get("alerts") or []
    new = add(old, live, (datetime.now(timezone.utc) - timedelta(days=30)).strftime("%Y-%m-%dT%H:%M:%SZ"))
    if len(new) > len(old):
        write(new)
    print(f"sharp archive: {len(old)} -> {len(new)}")
    return 0


if __name__ == "__main__":
    sys.exit(main())
