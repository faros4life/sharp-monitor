#!/usr/bin/env python3
"""ACCUMULATION daily job (Peter, Dec 11: verified backups; raw books kept 90 days; trade prints and summaries kept
indefinitely; "The collector reports its own coverage daily: markets and intervals captured versus expected").

For every finished UTC day that still has an accum-run-YYYYMMDD release (normally yesterday):
  1. download every run file of that day (books from the two monitor runs, Novig trade prints);
  2. merge them per kind into one file (gzip members concatenated - a valid gzip stream) and READ IT BACK to the last
     line (a cut file fails here); a day over ACCUM_PART_BYTES (1.5 GB) is split into -p1, -p2 ... parts, since GitHub
     refuses a release asset of 2 GiB or more (Dec 12's books were ~3.4 GB and every upload failed with HTTP 422);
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
PART_MAX = int(float(os.environ.get("ACCUM_PART_BYTES", "") or "1.5e9"))   # GitHub's release-asset limit is 2 GiB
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


def plan_parts(sizes, cap):
    """Group run files (in order) into parts whose summed size stays under cap. Dec 14: Dec 12's merged books file was
    ~3.4 GB and GitHub refuses any release asset of 2 GiB or more (HTTP 422 on upload), so a full day can never be
    stored as one file. A single file larger than cap still gets a part of its own. Pure."""
    parts, cur, tot = [], [], 0
    for i, n in enumerate(sizes):
        if cur and tot + n > cap:
            parts.append(cur)
            cur, tot = [], 0
        cur.append(i)
        tot += n
    if cur:
        parts.append(cur)
    return parts


def part_name(kind, day, k, n):
    """One part keeps the old name (books-YYYYMMDD.jsonl.gz); several are -p1, -p2 ... (retention reads n[6:14])."""
    return f"{kind}-{day:%Y%m%d}.jsonl.gz" if n == 1 else f"{kind}-{day:%Y%m%d}-p{k}.jsonl.gz"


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
            continue
        ps = sorted(ps)
        plan = plan_parts([os.path.getsize(p) for p in ps], PART_MAX)
        outs, n_lines = [], 0
        for k, idx in enumerate(plan, 1):
            out = os.path.join(td, part_name(kind, day, k, len(plan)))
            with open(out, "wb") as fo:
                for i in idx:
                    with open(ps[i], "rb") as fi:
                        shutil.copyfileobj(fi, fo)
            n_in = sum(lines(ps[i]) for i in idx)
            n_out = lines(out)
            if n_in != n_out:
                raise RuntimeError(f"{kind} {day} part {k}: merged {n_out} lines, run files hold {n_in}")
            for i in idx:
                os.remove(ps[i])   # counted into the part; the run release still holds it until the day verifies
            outs.append(out)
            n_lines += n_out
        merged[kind] = outs
        info[kind] = {"files": len(ps), "parts": len(outs), "lines": n_lines,
                      "bytes": sum(os.path.getsize(o) for o in outs),
                      "sha256": {os.path.basename(o): sha(o) for o in outs}}
    summ = summarize({f"{k}#{i}": p for k, ps in merged.items() for i, p in enumerate(ps)})
    summ.update(day=f"{day:%Y-%m-%d}", files=info)
    sp = os.path.join(td, f"summary-{day:%Y%m%d}.json")
    json.dump(summ, open(sp, "w"), separators=(",", ":"))
    month = f"{day:%Y%m}"
    up = [p for ps in merged.values() for p in ps] + [sp]
    vd = os.path.join(td, "verify")
    os.makedirs(vd, exist_ok=True)
    # store and verify both copies, one file at a time so the runner's disk holds one part's copies, not the day's
    for p in up:
        n = os.path.basename(p)
        h = sha(p)
        st.upload(st.PRIMARY_REPO, f"accum-day-{month}", p)
        fs.encrypt_file(p, p + ".enc")
        st.upload(st.BACKUP_REPO, f"accum-backup-{month}", p + ".enc")
        os.remove(p + ".enc")
        a = st.download(st.PRIMARY_REPO, f"accum-day-{month}", n, vd)
        if not a or sha(a) != h:
            raise RuntimeError(f"primary copy of {n} did not verify")
        os.remove(a)
        b = st.download(st.BACKUP_REPO, f"accum-backup-{month}", n + ".enc", vd)
        if not b:
            raise RuntimeError(f"backup copy of {n} did not download")
        dec = os.path.join(vd, n + ".dec")
        fs.decrypt_file(b, dec)
        os.remove(b)
        if sha(dec) != h:
            raise RuntimeError(f"backup copy of {n} did not verify")
        os.remove(dec)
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
                  + ", ".join(f"{k} {v['files']} files in {v['parts']} part(s) {v['lines']} lines {v['bytes'] / 1e6:.1f} MB" for k, v in summ["files"].items()))
            coverage(day, summ)
            for p in glob.glob(os.path.join(td, "*")):
                (shutil.rmtree if os.path.isdir(p) else os.remove)(p)
    retention(today)
    if failed:
        ntfy("ACCUMULATION BACKUP FAILED", "; ".join(failed) + ". Run files kept; retried tomorrow. Research only.")
        raise SystemExit(1)


if __name__ == "__main__":
    main()
