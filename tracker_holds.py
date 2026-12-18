#!/usr/bin/env python3
"""Copy Peter's OPEN bets from Muse's nightly tracker export into the private runner repo, as holds the bot checks.

Peter, Dec 6, 2026: "I want you to check tracker." The bot reads no Gmail, so Claude reads the nightly
"Bets tracker export" email (the one Gmail exception Peter gave for it) and runs this. It writes ONLY the
status PENDING rows - sport, game, bet, book, event time, date placed - to faros4life/novig-runner
holds/tracker_pending.json. No stakes, prices or payouts are copied. positions.tracker_positions() reads it on
every executor and BM1 run and blocks the other side of each open bet until it settles.

Dec 9 (Peter: "Weekly review fix - do it"): the same run also writes holds/tracker_results.json, the SETTLED rows of
the manual lanes the weekly review grades from the tracker (HR1, Street Value, Street Value CFB): source, date
placed, event time, sport, game, bet, book, price and status. The price is the odds taken, so the review can grade
1u at that price; still no stakes, payouts or profit.

Since Dec 8 the export carries the CSV as an attachment (replacement-tracker.csv), not in the body: pass the
downloaded CSV file with --sent <the email's sent time>.

usage:  python3 tracker_holds.py EXPORT [--sent ISO_UTC] [--dry]
        EXPORT is the get_thread JSON saved by the Gmail tool (date and body are read from it),
        or the plain CSV text with --sent giving the email's sent time.
Refuses (writes nothing) when the export does not parse, looks truncated, or is older than what is stored.
Prints counts only.
"""
import base64
import csv
import io
import json
import subprocess
import sys
from datetime import datetime, timezone

REPO = "faros4life/novig-runner"
PATH = "holds/tracker_pending.json"
RESULTS_PATH = "holds/tracker_results.json"
RESULT_SOURCES = ("HR1", "Street Value", "Street Value CFB")   # the manual lanes the weekly review grades from here
SETTLED = ("WON", "LOST", "PUSH")
CLOSED = ("VOID", "VOIDED", "CANCELLED", "CANCELED", "REFUNDED")   # Dec 18: not open, not graded
NEED = {"date_placed", "event_date_et", "sport", "game", "bet", "book", "status"}
MIN_ROWS = 20          # a full export is hundreds of rows; fewer means a truncated or wrong email


def load(path, sent=None):
    raw = open(path).read()
    try:
        d = json.loads(raw)
        m = (d.get("messages") or [d])[0]
        return m.get("plaintextBody") or "", sent or m.get("date")
    except ValueError:
        return raw, sent


def parse(body):
    """Every row of the export. Raises ValueError when the CSV is not the tracker export."""
    i = body.find("date_placed,")
    if i < 0:
        raise ValueError("no tracker header")
    rows = list(csv.DictReader(io.StringIO(body[i:])))
    if not rows or not NEED <= set(rows[0]):
        raise ValueError("header missing required columns")
    if len(rows) < MIN_ROWS:
        raise ValueError(f"only {len(rows)} rows - looks truncated")
    return rows


def results(body):
    """SETTLED rows of the manual lanes in RESULT_SOURCES, for the weekly review. No stake, payout or profit."""
    out = []
    for r in parse(body):
        src, stt = (r.get("source") or "").strip(), (r.get("status") or "").strip().upper()
        if src not in RESULT_SOURCES or stt not in SETTLED:
            continue
        out.append({"source": src, "placed": (r.get("date_placed") or "").strip(),
                    "event_et": (r.get("event_date_et") or "").strip(), "sport": (r.get("sport") or "").strip().upper(),
                    "game": (r.get("game") or "").strip(), "bet": (r.get("bet") or "").strip(),
                    "book": (r.get("book") or "").strip(), "price": (r.get("price") or "").strip(), "status": stt})
    return out


ALL_PATH = "holds/tracker_all_settled.json"


def all_settled(body):
    """Dec 16 (certified-CLV match): EVERY settled row of Muse's export, all sources - odds taken and result only (no stake,
    payout or profit), so the nightly certified-CLV export can flag fills missing from her tracker and vice versa."""
    out = []
    for r in parse(body):
        stt = (r.get("status") or "").strip().upper()
        if stt not in SETTLED:
            continue
        out.append({"source": (r.get("source") or "").strip(), "placed": (r.get("date_placed") or "").strip(),
                    "event_et": (r.get("event_date_et") or "").strip(), "sport": (r.get("sport") or "").strip().upper(),
                    "game": (r.get("game") or "").strip(), "bet": (r.get("bet") or "").strip(),
                    "book": (r.get("book") or "").strip(), "price": (r.get("price") or "").strip(), "status": stt})
    return out


def pending(body):
    """(open rows, total rows). Raises ValueError when the CSV is not the tracker export."""
    rows = parse(body)
    out, seen = [], set()
    for r in rows:
        stt = (r.get("status") or "").strip().upper()
        if stt in SETTLED + CLOSED:     # Dec 18: a BLANK status is an open bet too - the Dec 17 export had 13 (bot fills and
            continue           # hand-placed bets) that were neither held for the bot nor settled
        h = {"sport": (r.get("sport") or "").strip().upper(), "game": (r.get("game") or "").strip(),
             "bet": (r.get("bet") or "").strip(), "book": (r.get("book") or "").strip(),
             "event_et": (r.get("event_date_et") or "").strip(), "placed": (r.get("date_placed") or "").strip(),
             "status": stt or "BLANK"}
        k = tuple(h.values())
        if h["game"] and h["bet"] and k not in seen:
            seen.add(k)
            out.append(h)
    return out, len(rows)


def gh(*args, data=None):
    r = subprocess.run(["gh", "api", *args], input=data, capture_output=True, text=True)
    return r.returncode, r.stdout


def current(path=PATH):
    rc, out = gh(f"repos/{REPO}/contents/{path}", "-H", "Cache-Control: no-cache")
    if rc != 0:
        return None, None
    d = json.loads(out)
    return json.loads(base64.b64decode(d["content"]).decode()), d.get("sha")


def push(docs, msg):
    """Commit the files ({path: doc}) to the runner repo with git (the contents-write API is blocked through the proxy).
    Shallow clone in a scratch dir, rebase-and-retry: the bot commits to that repo all day."""
    import os
    import tempfile
    d = tempfile.mkdtemp(prefix="nr_")
    run = lambda *c: subprocess.run(list(c), cwd=d, capture_output=True, text=True).returncode == 0
    if not run("git", "clone", "-q", "--depth", "1", f"https://github.com/{REPO}", "."):
        return False
    run("git", "config", "user.name", "tracker-holds")
    run("git", "config", "user.email", "tracker-holds@users.noreply.github.com")
    for path, doc in docs.items():
        os.makedirs(os.path.join(d, os.path.dirname(path)), exist_ok=True)
        with open(os.path.join(d, path), "w") as fh:
            json.dump(doc, fh, indent=1, sort_keys=True)
        run("git", "add", path)
    if subprocess.run(["git", "diff", "--cached", "--quiet"], cwd=d).returncode == 0:
        return True
    run("git", "commit", "-q", "-m", msg)
    for _ in range(5):
        if run("git", "push", "-q", "origin", "HEAD:main"):
            return True
        run("git", "pull", "-q", "--rebase", "--depth", "1", "origin", "main")
    return False


def main():
    a = sys.argv[1:]
    sent = a[a.index("--sent") + 1] if "--sent" in a else None
    body, sent = load(a[0], sent)
    if not sent:
        sys.exit("refused: no sent time for the export")
    sent = datetime.fromisoformat(sent.replace("Z", "+00:00")).astimezone(timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ")
    try:
        rows, n = pending(body)
        res = results(body)
    except ValueError as e:
        sys.exit(f"refused: {e}")
    now = datetime.now(timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ")
    doc = {"export_sent_utc": sent, "written_utc": now,
           "source": "Muse tracker export, open rows - PENDING or blank status (games and sides only)", "rows": rows}
    rdoc = {"export_sent_utc": sent, "written_utc": now,
            "source": "Muse tracker export, SETTLED rows of " + ", ".join(RESULT_SOURCES)
                      + " (odds taken and result; no stakes, payouts or profit)", "rows": res}
    print(f"tracker export {sent}: {n} rows, {len(rows)} open, {len(res)} settled manual-lane rows")
    if "--dry" in a:
        return
    old, _ = current()
    if old and str(old.get("export_sent_utc") or "") > sent:
        sys.exit(f"refused: stored export {old['export_sent_utc']} is newer than {sent}")
    adoc = {"export_sent_utc": sent, "written_utc": now, "source": "Muse tracker export, ALL settled rows (odds and result "
            "only; no stakes, payouts or profit)", "rows": all_settled(body)}
    if not push({PATH: doc, RESULTS_PATH: rdoc, ALL_PATH: adoc},
                f"tracker holds: {len(rows)} open, {len(res)} settled (export {sent})"):
        sys.exit("FAILED: holds file not written")
    chk, _ = current()
    rchk, _ = current(RESULTS_PATH)
    achk, _ = current(ALL_PATH)
    ok = (bool(achk) and len(achk.get("rows") or []) == len(adoc["rows"])
          and bool(chk) and chk.get("export_sent_utc") == sent and len(chk.get("rows") or []) == len(rows)
          and bool(rchk) and rchk.get("export_sent_utc") == sent and len(rchk.get("rows") or []) == len(res))
    print("written and read back" if ok else "FAILED: read-back did not match")
    sys.exit(0 if ok else 1)


if __name__ == "__main__":
    main()
