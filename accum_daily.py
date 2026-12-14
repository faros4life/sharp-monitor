#!/usr/bin/env python3
"""ACCUMULATION daily job (Peter, Dec 11: verified backups; raw books kept 90 days; trade prints and summaries kept
indefinitely; "The collector reports its own coverage daily: markets and intervals captured versus expected").

For every finished UTC day that still has an accum-run-YYYYMMDD release (normally yesterday):
  1. download every run file of that day (books from the two monitor runs, Novig trade prints);
  2. merge them per kind into one file (gzip members concatenated - a valid gzip stream) and READ IT BACK to the last
     line (a cut file fails here);
  3. store the merged files in the primary release accum-day-YYYYMM and an AES-256-GCM encrypted copy in the backup
     release accum-backup-YYYYMM (frstore's cipher and key), then download BOTH back and compare sha256 (the backup
     after decrypting) - only a verified day deletes its run release;
  4. write summary-YYYYMMDD.json (kept forever): per exchange, reads, distinct markets and URLs, first/last capture;
     per Novig market, prints and quantity by outcome;
  5. coverage: monitor runs that finished that day vs book files captured (main and extra), Novig collector runs vs
     runs that stored prints; below COVERAGE_ALERT on any of them -> an ntfy alert, never silent.
Then retention: books-*.jsonl.gz day files older than 90 days are deleted from BOTH releases; trades and summaries
stay. Counts and bytes only in the log."""
import glob
import gzip
import hashlib
import json
import os
import shutil
import subprocess
import tempfile
import urllib.request
from collections import Counter, defaultdict
from datetime import datetime, timedelta, timezone

import accum_store as st
import frstore as fs

RETAIN_BOOK_DAYS = int(os.environ.get("ACCUM_RETAIN_DAYS", "") or "90")
COVERAGE_ALERT = float(os.environ.get("ACCUM_COVERAGE_ALERT", "") or "0.9")
REPO = os.environ.get("GITHUB_REPOSITORY", "faros4life/sharp-monitor")


def sha(p):
    h = hashlib.sha256()
    with open(p, "rb") as f:
        for b in iter(lambda: f.read(2**20), b""):
            h.update(b)
    return h.hexdigest()


def lines(p):
    n = 0
    with gzip.open(p, "rt") as f:
        for _ in f:
            n += 1
    return n


def runs_on(day, wf):
    """Finished runs of a workflow on a UTC day -> Counter of conclusions."""
    r = subprocess.run(["gh", "run", "list", "-R", REPO, "-w", wf, "--created", day.strftime("%Y-%m-%d"),
                        "--limit", "1000", "--json", "conclusion"], capture_output=True, text=True,
                       env=dict(os.environ, GH_TOKEN=os.environ.get("GH_TOKEN", "")))
    try:
        return Counter(x.get("conclusion") or "running" for x in json.loads(r.stdout or "[]"))
    except ValueError:
        return Counter()


def ntfy(title, msg):
    t = os.environ.get("NTFY_TOPIC", "")
    if not t:
        print("no NTFY_TOPIC - alert printed only")
        return
    try:
        req = urllib.request.Request(f"https://ntfy.sh/{t}", data=msg.encode(), headers={"Title": title, "Tags": "warning"})
        urllib.request.urlopen(req, timeout=15).read()
    except Exception as x:
        print(f"ntfy failed ({type(x).__name__})")


def summarize(merged):
    s = {"exchanges": {}, "novig_markets": {}}
    for kind, p in merged.items():
        if not p:
            continue
        with gzip.open(p, "rt") as f:
            for line in f:
                try:
                    r = json.loads(line)
                except ValueError:
                    continue
                if r.get("kind") == "book_read":
                    e = s["exchanges"].setdefault(r.get("ex"), {"reads": 0, "urls": set(), "first": None, "last": None})
                    e["reads"] += 1
                    e["urls"].add(r.get("url", "").split("?")[0])
                    c = r.get("cap_utc")
                    e["first"] = min(e["first"] or c, c)
                    e["last"] = max(e["last"] or c, c)
                elif r.get("kind") == "trade" and r.get("ex") == "novig":
                    m = s["novig_markets"].setdefault(r.get("marketId"), {"prints": 0, "qty_by_outcome": defaultdict(float)})
                    m["prints"] += 1
                    raw = r.get("raw") or {}
                    try:
                        m["qty_by_outcome"][str(raw.get("outcomeId"))] += float(raw.get("qty") or 0)
                    except (TypeError, ValueError):
                        pass
    for e in s["exchanges"].values():
        e["distinct_urls"] = len(e.pop("urls"))
    for m in s["novig_markets"].values():
        m["qty_by_outcome"] = dict(m["qty_by_outcome"])
    return s


def do_day(day, td):
    tag = f"accum-run-{day:%Y%m%d}"
    names = [a["name"] for a in st.assets(st.PRIMARY_REPO, tag)]
    if not names:
        return None
    d = os.path.join(td, tag)
    os.makedirs(d, exist_ok=True)
    got = [st.download(st.PRIMARY_REPO, tag, n, d) for n in names]
    if any(g is None for g in got):
        raise RuntimeError(f"{tag}: {sum(g is None for g in got)} of {len(got)} run files did not download")
    groups = {"books": [p for p in got if os.path.basename(p).startswith("books-")],
              "novig-trades": [p for p in got if os.path.basename(p).startswith("novig-trades-")]}
    merged, info = {}, {}
    for kind, ps in groups.items():
        if not ps:
            merged[kind] = None
            continue
        out = os.path.join(td, f"{kind}-{day:%Y%m%d}.jsonl.gz")
        with open(out, "wb") as fo:
            for p in sorted(ps):
                with open(p, "rb") as fi:
                    shutil.copyfileobj(fi, fo)
        n_in = sum(lines(p) for p in ps)
        n_out = lines(out)
        if n_in != n_out:
            raise RuntimeError(f"{kind} {day}: merged {n_out} lines, run files hold {n_in}")
        merged[kind] = out
        info[kind] = {"files": len(ps), "lines": n_out, "bytes": os.path.getsize(out), "sha256": sha(out)}
    summ = summarize(merged)
    summ.update(day=f"{day:%Y-%m-%d}", files=info)
    sp = os.path.join(td, f"summary-{day:%Y%m%d}.json")
    json.dump(summ, open(sp, "w"), separators=(",", ":"))
    month = f"{day:%Y%m}"
    up = [p for p in list(merged.values()) + [sp] if p]
    for p in up:
        st.upload(st.PRIMARY_REPO, f"accum-day-{month}", p)
        fs.encrypt_file(p, p + ".enc")
        st.upload(st.BACKUP_REPO, f"accum-backup-{month}", p + ".enc")
    # verify both copies before the run release may go
    vd = os.path.join(td, "verify")
    os.makedirs(vd, exist_ok=True)
    for p in up:
        n = os.path.basename(p)
        a = st.download(st.PRIMARY_REPO, f"accum-day-{month}", n, vd)
        b = st.download(st.BACKUP_REPO, f"accum-backup-{month}", n + ".enc", vd)
        if not a or sha(a) != sha(p):
            raise RuntimeError(f"primary copy of {n} did not verify")
        dec = os.path.join(vd, n + ".dec")
        fs.decrypt_file(b, dec)
        if sha(dec) != sha(p):
            raise RuntimeError(f"backup copy of {n} did not verify")
    st.delete_release(st.PRIMARY_REPO, tag)
    return summ


def coverage(day, summ):
    mon, ext, trd = runs_on(day, "liquidity-monitor.yml"), runs_on(day, "liquidity-extra.yml"), runs_on(day, "accum-trades.yml")
    files = (summ or {}).get("files") or {}
    books = (files.get("books") or {}).get("files", 0)
    exp_books = mon.get("success", 0) + ext.get("success", 0)
    rows = [("order-book captures vs finished monitor runs", books, exp_books),
            ("Novig collector runs that succeeded vs started", trd.get("success", 0), sum(trd.values()))]
    bad = []
    for lab, have, want in rows:
        share = have / want if want else 1.0
        print(f"  COVERAGE {day:%Y-%m-%d}: {lab}: {have}/{want} ({100 * share:.0f}%)")
        if want and share < COVERAGE_ALERT:
            bad.append(f"{lab} {have}/{want}")
    ex = (summ or {}).get("exchanges") or {}
    print("  per exchange: " + "; ".join(f"{k} reads {v['reads']}, markets {v['distinct_urls']}" for k, v in sorted(ex.items())))
    print(f"  Novig markets with prints: {len((summ or {}).get('novig_markets') or {})}")
    if bad:
        ntfy("ACCUMULATION CAPTURE INCOMPLETE", f"{day:%Y-%m-%d}: " + "; ".join(bad) + ". Research capture only - "
             "no betting impact.")
    return bad


def retention(today):
    cut = today - timedelta(days=RETAIN_BOOK_DAYS)
    gone = 0
    for m in range(0, 6):
        mon = (cut.replace(day=1) - timedelta(days=31 * m)).strftime("%Y%m")
        for repo, tag, suf in ((st.PRIMARY_REPO, f"accum-day-{mon}", ""), (st.BACKUP_REPO, f"accum-backup-{mon}", ".enc")):
            for a in st.assets(repo, tag):
                n = a["name"]
                if not n.startswith("books-"):
                    continue
                try:
                    d = datetime.strptime(n[6:14], "%Y%m%d").date()
                except ValueError:
                    continue
                if d < cut and fs._gh(repo, "release", "delete-asset", tag, n, "--yes", check=False).returncode == 0:
                    gone += 1
    print(f"  RETENTION: raw book days older than {RETAIN_BOOK_DAYS} days removed: {gone} file(s); trades and summaries kept")


def main():
    today = datetime.now(timezone.utc).date()
    days = [today - timedelta(days=k) for k in range(int(os.environ.get("ACCUM_LOOKBACK_DAYS", "") or "4"), 0, -1)]
    failed = []
    with tempfile.TemporaryDirectory() as td:
        for day in days:
            try:
                summ = do_day(day, td)
            except Exception as x:
                failed.append(f"{day:%Y-%m-%d}: {str(x)[:140]}")
                # Dec 14: the message, not just the class - Dec 13's failure printed "(RuntimeError)" and nothing else,
                # so the log could not say which step failed. Counts, tags and file names only (frstore._gh never
                # carries a token and truncates stderr).
                print(f"  DAY {day:%Y-%m-%d} NOT STORED ({type(x).__name__}: {str(x)[:200]}) - run files kept for the next attempt")
                continue
            if summ is None:
                continue
            print(f"  DAY {day:%Y-%m-%d} stored and verified on both copies: "
                  + ", ".join(f"{k} {v['files']} files {v['lines']} lines {v['bytes'] / 1e6:.1f} MB" for k, v in summ["files"].items()))
            coverage(day, summ)
            for p in glob.glob(os.path.join(td, "*")):
                (shutil.rmtree if os.path.isdir(p) else os.remove)(p)
    retention(today)
    if failed:
        ntfy("ACCUMULATION BACKUP FAILED", "; ".join(failed) + ". Run files kept; retried tomorrow. Research only.")
        raise SystemExit(1)


if __name__ == "__main__":
    main()
