"""Research-only export for independent research (Peter, Dec 17).

Priorities, in his order:
  1. NBA and NCAAB spreads, November-December        (stored price history, every book)
  2. NBA and NFL totals, November-December
  3. Minute-by-minute basketball odds                (odds-minutes archive)
  4. Kalshi basketball order-book snapshots          (accum-day / accum-kalshi-hist archives)
First: resolve the undated basketball fixtures.

Preserves every book, timestamp, line, price and quoted depth ("limit" / exchange metadata / raw book reads) exactly
as stored. Market ids with no entry in clv/markets.json are NOT dropped - they go to their own file.

Private download only: every output is uploaded to a release in the PRIVATE repo faros4life/novig-runner. Nothing is
committed to the public repo. No API is called except GitHub (reading the existing archives, writing the release):
no OddsPapi, no venue, no spend. No credentials, account data, stakes or trading permissions are in any output; raw
book lines are refused if they carry anything that looks like an auth header.

PUBLIC LOG = COUNTS ONLY.
"""
import csv
import gzip
import hashlib
import io
import json
import os
import shutil
import subprocess
import sys
import tarfile
from collections import Counter, defaultdict

SRC = "faros4life/novig-runner"
REL = os.environ.get("RX_RELEASE", "research-export-20261217")
OUT = "rx_out"
TMP = "rx_tmp"
STAGES = set((os.environ.get("RX_STAGES") or "fixtures,history,minutes,kalshi").split(","))
SPLIT = 1800 * 2**20
MONTHS = ("2026-11", "2026-12")
SPORT = {"1100": "basketball", "1400": "nfl", "1402": "ncaaf", "1500": "nhl"}
BAD = ("authorization", "bearer ", "api_key", "apikey", "x-api-key", "signature", "passphrase", "secret")
C = Counter()


def gh(*a, check=True):
    env = dict(os.environ, GH_TOKEN=os.environ.get("REGISTRY_TOKEN", ""))
    r = subprocess.run(["gh", *a], env=env, capture_output=True, text=True)
    if check and r.returncode:
        raise RuntimeError(f"gh {a[0]} {a[1] if len(a) > 1 else ''} failed ({r.returncode}): {(r.stderr or '')[:160]}")
    return r


def fetch(tag, name, dst):
    gh("release", "download", tag, "-R", SRC, "-p", name, "-D", dst, "--clobber")
    return os.path.join(dst, name)


def assets(tag):
    r = gh("api", f"repos/{SRC}/releases/tags/{tag}", "-q", ".assets[]|.name", check=False)
    return [x for x in r.stdout.split() if x]


def tags(prefix):
    r = gh("api", f"repos/{SRC}/releases?per_page=100", "-q", ".[].tag_name", check=False)
    return sorted(t for t in r.stdout.split() if t.startswith(prefix))


# ----------------------------------------------------------------------------------------------- fixtures
def fixture_table():
    """{fid: {lg,start,n1,n2,src}} from every fixture list this repo holds: the live ones (fair_replay.fixtures,
    which also decrypts the CLV / exlag / slowhr state with TRACKER_PASSPHRASE) and the union of every committed
    version of oddspapi/fixtures*.json."""
    fx = {}
    try:
        import fair_replay as fr
        for k, v in fr.fixtures().items():
            fx[k] = dict(v, src="fixture list")
    except Exception as e:
        print(f"live fixture lists unreadable ({type(e).__name__})")
    try:
        for k, v in json.load(open("research/fixtures_history_union.json"))["fixtures"].items():
            fx.setdefault(k, dict(v, src="fixture list (git history)"))
    except Exception as e:
        print(f"history union unreadable ({type(e).__name__})")
    return fx


# ----------------------------------------------------------------------------------------------- history
def market_map():
    return {k: v for k, v in json.load(open("clv/markets.json"))["m"].items()}


def history(fx):
    m = json.loads(open(fetch("fr-history", "manifest.json", TMP)).read())
    mk = market_map()
    want = {n: p for n, p in m["files"].items() if n[2:6] in ("1100", "1400")}
    parts = sorted({p for p in want.values()})
    print(f"history: {len(want)} files in scope (basketball + NFL) across {len(parts)} of {len(m['parts'])} parts")
    span = defaultdict(lambda: [None, None])          # fid -> [first tick, last tick] over every book
    pin_last = {}                                      # fid -> last ACTIVE Pinnacle tick (pre-close)
    fdir = os.path.join(TMP, "fx")
    os.makedirs(fdir, exist_ok=True)
    hdr = ["fixture_id", "book", "market_id", "market_type", "line", "outcome_id", "outcome", "player_key", "tick_utc",
           "price_decimal", "limit", "active", "exchange_meta"]
    for pi, part in enumerate(parts, 1):
        tp = fetch("fr-history", part, TMP)
        with tarfile.open(tp) as tf:
            for mem in tf:
                nm = os.path.basename(mem.name)
                if nm not in want or not mem.isfile():
                    continue
                fid, book = nm.split("__")
                book = book.replace(".json.gz", "")
                try:
                    d = json.load(gzip.open(io.BytesIO(tf.extractfile(mem).read())))
                except Exception:
                    C["history file unreadable"] += 1
                    continue
                bufs = {}
                for mid, mdat in (d.get("markets") or {}).items():
                    info = mk.get(mid)
                    typ = info[1] if info else "unmapped"
                    line = info[2] if info else ""
                    outs = info[3] if info else {}
                    sp = fid[2:6]
                    if typ == "spreads" and sp == "1100":
                        kind = "spreads"
                    elif typ == "totals":
                        kind = "totals"
                    elif typ == "unmapped":
                        kind = "unmapped"
                    else:
                        continue          # moneylines and other sport/market pairs are outside this export
                    for oid, o in (mdat.get("outcomes") or {}).items():
                        for pk, ticks in (o.get("players") or {}).items():
                            for t in ticks or []:
                                ts = t.get("createdAt") or ""
                                s = span[fid]
                                s[0] = ts if not s[0] or ts < s[0] else s[0]
                                s[1] = ts if not s[1] or ts > s[1] else s[1]
                                if book == "pinnacle" and t.get("active") and ts > pin_last.get(fid, ""):
                                    pin_last[fid] = ts
                                em = t.get("exchangeMeta")
                                if kind not in bufs:
                                    bufs[kind] = io.StringIO()
                                csv.writer(bufs[kind]).writerow(
                                    [fid, book, mid, typ, line, oid, outs.get(oid, ""), pk, ts, t.get("price"),
                                     t.get("limit"), t.get("active"),
                                     json.dumps(em, separators=(",", ":")) if em is not None else ""])
                                C[f"ticks {kind}"] += 1
                for kind, b in bufs.items():
                    with gzip.open(os.path.join(fdir, f"{fid}__{kind}.csv.gz"), "at") as g:
                        g.write(b.getvalue())
                C["history files read"] += 1
        os.remove(tp)
        print(f"  part {pi}/{len(parts)} done; files read so far {C['history files read']}", flush=True)

    # resolve every fixture: fixture list first, else the stored ticks (last active Pinnacle tick ~ the close)
    rows, chosen = [], defaultdict(list)
    fids = sorted({n.split("__")[0] for n in want})
    for fid in fids:
        f = fx.get(fid) or {}
        sp = SPORT.get(fid[2:6], fid[2:6])
        start, src = (f.get("start") or ""), f.get("src") or ""
        if not start:
            start = pin_last.get(fid) or span[fid][1] or ""
            src = "ticks: last active Pinnacle tick" if fid in pin_last else ("ticks: last tick any book" if start else "")
        lg = f.get("lg") or ("NFL" if sp == "nfl" else "")
        C[f"fixtures {sp} dated by {src.split(':')[0] or 'NOTHING'}"] += 1
        inc = []
        if start[:7] in MONTHS:
            if sp == "basketball":
                chosen["basketball_spreads"].append(fid)
                inc.append("basketball_spreads")
                if lg != "NCAAB":            # NBA, and any basketball game whose league is not on a fixture list
                    chosen["basketball_totals_nba_or_unresolved"].append(fid)
                    inc.append("basketball_totals")
                chosen["basketball_unmapped_markets"].append(fid)
            elif sp == "nfl":
                chosen["nfl_totals"].append(fid)
                inc.append("nfl_totals")
                chosen["nfl_unmapped_markets"].append(fid)
        rows.append([fid, sp, lg, start, src, f.get("n1") or "", f.get("n2") or "", span[fid][0] or "",
                     span[fid][1] or "", ";".join(inc)])
    os.makedirs(OUT, exist_ok=True)
    with open(os.path.join(OUT, "fixtures_research.csv"), "w", newline="") as g:
        w = csv.writer(g)
        w.writerow(["fixture_id", "sport", "league", "start_utc", "date_source", "team1", "team2", "first_tick_utc",
                    "last_tick_utc", "included_in"])
        w.writerows(rows)
    kind_of = {"basketball_spreads": "spreads", "basketball_totals_nba_or_unresolved": "totals",
               "nfl_totals": "totals", "basketball_unmapped_markets": "unmapped", "nfl_unmapped_markets": "unmapped"}
    for name, fl in chosen.items():
        k = kind_of[name]
        n, out, size = 1, None, 0
        def opn(i):
            p = os.path.join(OUT, f"{name}_novdec_p{i}.csv.gz")
            o = open(p, "wb")
            o.write(gzip.compress((",".join(hdr) + "\n").encode()))
            return o
        out = opn(n)
        for fid in fl:
            src = os.path.join(fdir, f"{fid}__{k}.csv.gz")
            if not os.path.exists(src):
                continue
            sz = os.path.getsize(src)
            if size and size + sz > SPLIT:
                out.close(); n += 1; out = opn(n); size = 0
            with open(src, "rb") as s:
                shutil.copyfileobj(s, out)        # concatenated gzip members are one valid gzip stream
            size += sz
        out.close()
        C[f"games in {name}"] = len(fl)


# ----------------------------------------------------------------------------------------------- minutes
def minutes():
    m = json.loads(open(fetch("odds-minutes", "manifest.json", TMP)).read())
    os.makedirs(OUT, exist_ok=True)
    op = os.path.join(OUT, "basketball_minute_odds.tar")
    with tarfile.open(op, "w") as out:
        for part in sorted(p["name"] for p in m["parts"]):
            tp = fetch("odds-minutes", part, TMP)
            with tarfile.open(tp) as tf:
                for mem in tf:
                    if mem.isfile() and os.path.basename(mem.name).startswith("basketball_"):
                        out.addfile(mem, tf.extractfile(mem))
                        C["minute files basketball"] += 1
            os.remove(tp)
    print(f"minutes: {C['minute files basketball']} basketball snapshot files")


# ----------------------------------------------------------------------------------------------- kalshi
BB = ("KXNBA", "KXNCAAMB", "KXNCAAB", "KXNCAAWB")


def kalshi():
    os.makedirs(OUT, exist_ok=True)
    srcs = [(t, a) for t in tags("accum-day-") for a in assets(t) if a.endswith(".jsonl.gz")]
    srcs += [(t, a) for t in tags("accum-kalshi-hist") for a in assets(t) if a.endswith(".jsonl.gz")]
    print(f"kalshi: {len(srcs)} archive files to filter")
    n, size = 1, 0
    def opn(i):
        return gzip.open(os.path.join(OUT, f"kalshi_basketball_books_p{i}.jsonl.gz"), "wt")
    out = opn(n)
    for tag, a in srcs:
        p = fetch(tag, a, TMP)
        with gzip.open(p, "rt", errors="replace") as f:
            for ln in f:
                if '"kalshi"' not in ln or not any(b in ln for b in BB):
                    continue
                low = ln.lower()
                if any(b in low for b in BAD):
                    C["kalshi lines refused (auth-like text)"] += 1
                    continue
                out.write(ln)
                size += len(ln)
                C["kalshi basketball lines"] += 1
                if size > 4 * SPLIT:            # conservative text-to-gz ratio: keeps each file under the 2 GiB asset cap
                    out.close(); n += 1; out = opn(n); size = 0
        os.remove(p)
        C["kalshi archive files read"] += 1
    out.close()


# ----------------------------------------------------------------------------------------------- publish
def publish():
    files = sorted(os.listdir(OUT))
    man = []
    for f in files:
        p = os.path.join(OUT, f)
        h = hashlib.sha256()
        with open(p, "rb") as s:
            for b in iter(lambda: s.read(16 * 2**20), b""):
                h.update(b)
        man.append({"name": f, "bytes": os.path.getsize(p), "sha256": h.hexdigest()})
    mname = "MANIFEST_" + "_".join(sorted(STAGES)) + ".json"   # one per job; jobs run in parallel
    json.dump({"release": REL, "stages": sorted(STAGES), "files": man, "counts": dict(C)},
              open(os.path.join(OUT, mname), "w"), indent=1)
    if gh("release", "view", REL, "-R", SRC, check=False).returncode:   # normally created by the prepare job
        gh("release", "create", REL, "-R", SRC, "--title", "Research export (research fields only)", "--latest=false",
           "--notes", "Research-only export for independent research. Private repo. No credentials, stakes or account data.")
    for f in files + [mname]:
        gh("release", "upload", REL, "-R", SRC, os.path.join(OUT, f), "--clobber")
    print(f"published {len(files) + 1} files to the private release")


def main():
    os.makedirs(TMP, exist_ok=True)
    fx = fixture_table()
    hist = json.loads(open(fetch("fr-history", "manifest.json", TMP)).read())
    ids = {n.split("__")[0] for n in hist["files"]}
    bb = [i for i in ids if i.startswith("id1100")]
    print(f"fixtures: {len(fx)} known; basketball in history {len(bb)}, dated by a fixture list {sum(1 for i in bb if (fx.get(i) or {}).get('start'))}")
    if "history" in STAGES:
        history(fx)
    if "minutes" in STAGES:
        minutes()
    if "kalshi" in STAGES:
        kalshi()
    if os.environ.get("RX_PUBLISH", "1") == "1":
        publish()
    for k, v in sorted(C.items()):
        print(f"{v:>12} {k}")
    return 0


if __name__ == "__main__":
    sys.exit(main())
