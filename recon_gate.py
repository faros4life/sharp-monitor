#!/usr/bin/env python3
"""RECONCILIATION GATE (Peter, Dec 18: "Require reconciliation between the scoreboard and tracker before performance
reports are published").

The systematic settlement lag, measured Dec 18: Muse's nightly tracker export is sent ~00:30 UTC (7:30 PM ET), before
that night's games end, and rows are settled late - the Dec 17 export still had 10 Dec 16 games unsettled (3 PENDING,
13 rows with a BLANK status). Every morning report therefore graded last night from the venues/alerts while the
tracker - the official record - did not have it. The two could not agree, and nothing said so.

A performance report is published only when BOTH hold, read from the private copy of the export
(holds/tracker_pending.json, written by tracker_holds.py):
  G1 FRESH    the export was sent at or after the most recent 4:00 AM ET, so it can contain last night's results;
  G2 SETTLED  no tracker row is still open (PENDING or blank status) more than SETTLE_H hours after its listed start.
Otherwise the report is HELD: a short notice says why (counts and the oldest open games), the report itself is not
sent. Unreadable tracker copy -> HELD (never treated as reconciled). Read-only; changes no strategy, unit or record.
"""
import os
import re
from datetime import datetime, time as dtime, timedelta, timezone
from zoneinfo import ZoneInfo

ET = ZoneInfo("America/New_York")
PATH = "holds/tracker_pending.json"
SETTLE_H = 5.0          # a game listed at its start; 5 h covers overtime and the venue's settlement


def _t(s):
    try:
        return datetime.fromisoformat(str(s).replace("Z", "+00:00"))
    except Exception:
        return None


def _event_utc(s):
    """'2026-12-16 21:00' (ET) or '2026-12-16' -> UTC datetime; a date alone counts as 11:59 PM ET (latest possible)."""
    s = str(s or "").strip()
    for fmt, late in (("%Y-%m-%d %H:%M", False), ("%Y-%m-%d", True)):
        try:
            d = datetime.strptime(s[:16] if not late else s[:10], fmt)
            if late:
                d = d.replace(hour=23, minute=59)
            return d.replace(tzinfo=ET).astimezone(timezone.utc)
        except ValueError:
            continue
    return None


def last_cutoff(now):
    """The most recent 4:00 AM ET at or before `now`."""
    n = now.astimezone(ET)
    c = datetime.combine(n.date(), dtime(4, 0), ET)
    return (c if c <= n else c - timedelta(days=1)).astimezone(timezone.utc)


def check(doc, now):
    """(ok, issues, detail). Pure."""
    if not isinstance(doc, dict) or not isinstance(doc.get("rows"), list):
        return False, ["tracker copy unreadable - cannot reconcile"], []
    sent = _t(doc.get("export_sent_utc"))
    issues = []
    cut = last_cutoff(now)
    if sent is None:
        issues.append("tracker export time unknown")
    elif sent < cut:
        issues.append(f"tracker export {sent:%Y-%m-%d %H:%MZ} predates {cut.astimezone(ET):%b %d 4:00 AM ET} - "
                      "last night's results cannot be in it")
    late = []
    ref = sent or now
    for r in doc["rows"]:
        ev = _event_utc(r.get("event_et"))
        if ev and (ref - ev).total_seconds() > SETTLE_H * 3600:
            late.append((ev, r))
    late.sort(key=lambda x: x[0])
    if late:
        issues.append(f"{len(late)} tracker row(s) still open more than {SETTLE_H:.0f} h after the start "
                      f"(oldest {late[0][0].astimezone(ET):%b %d %I:%M %p ET})")
    detail = [f"{ev.astimezone(ET):%b %d %I:%M %p} {r.get('sport', '')} {r.get('game', '')} - {r.get('bet', '')} "
              f"({r.get('book', '')}, status {r.get('status') or 'PENDING'})" for ev, r in late[:15]]
    return (not issues), issues, detail


def gate(now=None, reader=None):
    """Read the private tracker copy and check it. Never raises."""
    now = now or datetime.now(timezone.utc)
    try:
        if reader is None:
            import registry
            reader = registry.read_json
        d, _why = reader(PATH)
    except Exception:
        d = None
    return check(d, now)


HELD_PATH = "holds/report_held.json"   # Dec 18: which reports are held, and the issue set last notified


def _wf():
    ref = os.environ.get("GITHUB_WORKFLOW_REF") or ""
    m = re.search(r"/\.github/workflows/([^@]+)@", ref)
    return m.group(1) if m else ""


def held_record(subject, issues, now=None, reader=None, writer=None):
    """Dec 18 (Peter: "Suppress duplicate REPORT HELD notifications unless the underlying issue changes"). Records the
    report as held (with its workflow, so it can be re-run the moment the tracker reconciles) and returns True when a
    notice should go out: first hold, or the issue set changed. Unreadable state -> True (a notice is never lost)."""
    now = now or datetime.now(timezone.utc)
    sig = " | ".join(issues)
    try:
        if reader is None or writer is None:
            import registry
            reader, writer = reader or registry.read_json, writer or registry.put_json
        d, why = reader(HELD_PATH)
        if d is None and why != "http 404":
            return True
        d = d if isinstance(d, dict) else {}
        cur = d.get(subject) or {}
        notify = cur.get("signature") != sig
        d[subject] = {"signature": sig, "workflow": _wf() or cur.get("workflow") or "",
                      "first_held_utc": cur.get("first_held_utc") or now.strftime("%Y-%m-%dT%H:%M:%SZ"),
                      "last_held_utc": now.strftime("%Y-%m-%dT%H:%M:%SZ"),
                      "notified_utc": now.strftime("%Y-%m-%dT%H:%M:%SZ") if notify else cur.get("notified_utc")}
        if not writer(HELD_PATH, d, "report held"):
            return True
        return notify
    except Exception:
        return True


def held_clear(subject, reader=None, writer=None):
    """The report published: it is no longer held. Never raises."""
    try:
        if reader is None or writer is None:
            import registry
            reader, writer = reader or registry.read_json, writer or registry.put_json
        d, _w = reader(HELD_PATH)
        if isinstance(d, dict) and subject in d:
            d.pop(subject)
            writer(HELD_PATH, d, "report published")
    except Exception:
        pass


def held_notice(report_name, issues, detail):
    return ("\n".join([f"{report_name} - HELD: the scoreboard and Muse's tracker are not reconciled, so this "
                       "performance report was not published (Peter, Dec 18).", ""]
                      + [f"  - {x}" for x in issues]
                      + ([""] + ["  open: " + x for x in detail] if detail else [])
                      + ["", "The report publishes on the first run after the tracker export is reconciled: sent after "
                             "4:00 AM ET, with every finished game settled."]))
