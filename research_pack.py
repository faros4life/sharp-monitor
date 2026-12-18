"""Research pack: a compact, analysis-ready cut of the Dec 17 research export (Peter, Dec 18: "Prioritize research
data access for GPT and Muse. We need to investigate new opportunities immediately.").

The Dec 17 export (private release research-export-20261217) is ~9.6 GB of raw ticks - too large for GPT or Muse to
load. This builds small files from it, at no API cost:

  pack_checkpoints.csv.gz   one row per game x book x market x checkpoint (open, T-24h ... T-10m, close): the book's
                            main line at that moment (the line whose two prices are closest to even) and both prices,
                            quoted limit, and how many lines the book had live.
  pack_results.csv          final scores from ESPN's free public scoreboard (the source model_lab already uses),
                            matched to fixture ids; match status per game.
  pack_kalshi_trades.csv    per Kalshi basketball ticker: trades, contracts, notional, VWAP, first/last trade.
  pack_kalshi_big.csv       every single Kalshi basketball print of $5,000+ notional.
  pack_fixtures.csv         the fixture table (copied).
  README_pack.md            column dictionary.

Reads only the private release; writes a new private release (research-pack-20261218) in faros4life/novig-runner and
emails the small files to EMAIL_TO. No OddsPapi, no venue, no paid call. No stakes, accounts or credentials.
PUBLIC LOG = COUNTS ONLY.
"""
import csv
import gzip
import io
import json
import os
import re
import subprocess
import sys
import urllib.request
from collections import Counter, defaultdict
from datetime import date, datetime, timedelta, timezone

SRC = "faros4life/novig-runner"
IN_REL = "research-export-20261217"
REL = os.environ.get("PACK_RELEASE", "research-pack-20261218")
OUT, TMP = "pack_out", "pack_tmp"
C = Counter()
CHECK = [("T-24h", 1440), ("T-12h", 720), ("T-6h", 360), ("T-3h", 180), ("T-1h", 60), ("T-30m", 30), ("T-10m", 10),
         ("close", 0)]
BIG = 5000.0
ESPN = {"NBA": "basketball/nba", "NCAAB": "basketball/mens-college-basketball", "NFL": "football/nfl"}
EXTRA = {"NCAAB": "&groups=50"}


def gh(*a, check=True):
    env = dict(os.environ, GH_TOKEN=os.environ.get("REGISTRY_TOKEN", ""))
    r = subprocess.run(["gh", *a], env=env, capture_output=True, text=True)
    if check and r.returncode:
        raise RuntimeError(f"gh {a[0]} failed ({r.returncode}): {(r.stderr or '')[:160]}")
    return r


def fetch(name):
    gh("release", "download", IN_REL, "-R", SRC, "-p", name, "-D", TMP, "--clobber")
    return os.path.join(TMP, name)


def ts(s):
    return datetime.fromisoformat(s.replace("Z", "+00:00"))


def iso(d):
    return d.astimezone(timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ")


# --------------------------------------------------------------------------------------------- checkpoints
def main_line(state, typ):
    """state: line -> {outcome: (price, active, limit, tick)}. Main line = both sides live, prices closest to even."""
    best, live = None, 0
    for ln, o in state.items():
        if typ == "totals":
            a, b = o.get("Over"), o.get("Under")
        else:
            a, b = o.get("1"), o.get("2")
        if not (a and b and a[1] and b[1] and a[0] and b[0] and a[0] > 1 and b[0] > 1):
            continue
        if not 0.97 <= 1 / a[0] + 1 / b[0] <= 1.15:      # one side empty (exchange 1.01 placeholders) or junk
            continue
        live += 1
        gap = abs(1 / a[0] - 1 / b[0])
        if best is None or gap < best[0]:
            best = (gap, ln, a, b)
    return best, live


def snap_game(fid, start, rows, w):
    """rows: one game's ticks (all books, one market type). Writes the checkpoint rows."""
    by = defaultdict(list)
    for r in rows:
        by[(r[1], r[3])].append(r)
    for (book, typ), rs in by.items():
        rs.sort(key=lambda r: r[8])
        first = rs[0][8]
        pts = [("open", None)] + [(n, start - timedelta(minutes=m)) for n, m in CHECK]
        state, i = {}, 0
        opened = False
        for name, at in pts:
            if at is None:              # open = the first moment both sides of some line are live
                while i < len(rs) and not opened:
                    _apply(state, rs[i]); i += 1
                    if main_line(state, typ)[0]:
                        opened = True
                at_s = rs[i - 1][8] if i else first
            else:
                lim = iso(at)
                while i < len(rs) and rs[i][8][:19] <= lim[:19]:
                    _apply(state, rs[i]); i += 1
                at_s = lim
                if lim < first:
                    C["checkpoint before book's first tick"] += 1
                    continue
            best, live = main_line(state, typ)
            if not best:
                C["checkpoint with no two-sided line"] += 1
                continue
            _, ln, a, b = best
            w.writerow([fid, book, typ, name, at_s, ln, a[0], b[0], a[2], b[2], a[3], b[3], live])
            C["checkpoint rows"] += 1


def _apply(state, r):
    # fixture_id,book,market_id,market_type,line,outcome_id,outcome,player_key,tick_utc,price_decimal,limit,active,meta
    try:
        p = float(r[9]) if r[9] not in ("", "None") else None
    except ValueError:
        p = None
    state.setdefault(r[4], {})[r[6]] = (p, r[11] == "True", r[10], r[8])


def checkpoints(fx):
    names = [a for a in gh("api", f"repos/{SRC}/releases/tags/{IN_REL}", "-q", ".assets[]|.name").stdout.split()
             if (a.startswith("basketball_spreads") or a.startswith("basketball_totals") or a.startswith("nfl_totals"))
             and a.endswith(".csv.gz")]
    out = gzip.open(os.path.join(OUT, "pack_checkpoints.csv.gz"), "wt", newline="")
    w = csv.writer(out)
    w.writerow(["fixture_id", "book", "market", "checkpoint", "at_utc", "line", "price_1_or_over", "price_2_or_under",
                "limit_1_or_over", "limit_2_or_under", "tick_1_or_over_utc", "tick_2_or_under_utc", "lines_live"])
    for nm in sorted(names):
        p = fetch(nm)
        cur, rows = None, []
        with gzip.open(p, "rt", newline="") as f:
            rd = csv.reader(f)
            for r in rd:
                if not r or r[0] == "fixture_id":
                    continue
                if r[0] != cur:
                    _flush(cur, rows, fx, w)
                    cur, rows = r[0], []
                rows.append(r)
            _flush(cur, rows, fx, w)
        os.remove(p)
        print(f"  {nm}: done (games so far {C['games checkpointed']})", flush=True)
    out.close()


def _flush(fid, rows, fx, w):
    if not fid or not rows:
        return
    st = (fx.get(fid) or {}).get("start_utc") or ""
    if not st:
        C["games with no start time (skipped)"] += 1
        return
    snap_game(fid, ts(st), rows, w)
    C["games checkpointed"] += 1


# --------------------------------------------------------------------------------------------- results
def norm(s):
    return set(t for t in re.sub(r"[^a-z0-9 ]", " ", (s or "").lower().replace("&", " ")).split()
               if t not in ("the", "of", "university", "st", "state", "u"))


def espn(lg, d0, d1):
    out, d = [], d0
    while d <= d1:
        u = (f"https://site.api.espn.com/apis/site/v2/sports/{ESPN[lg]}/scoreboard?dates={d.strftime('%Y%m%d')}"
             f"&limit=400{EXTRA.get(lg, '')}")
        try:
            js = json.loads(urllib.request.urlopen(urllib.request.Request(u, headers={"User-Agent": "Mozilla/5.0"}),
                                                   timeout=25).read().decode())
            C[f"espn reads ok {lg}"] += 1
        except Exception:
            C[f"espn reads failed {lg}"] += 1
            js = {}
        for e in js.get("events") or []:
            c = (e.get("competitions") or [{}])[0]
            t = {x.get("homeAway"): x for x in c.get("competitors") or []}
            st = ((e.get("status") or {}).get("type") or {})
            if "home" in t and "away" in t:
                out.append({"start": e.get("date") or "", "home": t["home"]["team"].get("displayName", ""),
                            "away": t["away"]["team"].get("displayName", ""), "hs": t["home"].get("score"),
                            "as": t["away"].get("score"), "done": bool(st.get("completed")),
                            "neutral": bool(c.get("neutralSite"))})
        d += timedelta(days=1)
    return out


def results(fx):
    games = defaultdict(list)
    for lg in ESPN:
        for g in espn(lg, date(2026, 10, 31), date(2026, 12, 18)):
            games[lg].append(g)
    w = csv.writer(open(os.path.join(OUT, "pack_results.csv"), "w", newline=""))
    w.writerow(["fixture_id", "league", "start_utc", "team1", "team2", "team1_score", "team2_score", "team1_is",
                "neutral", "espn_home", "espn_away", "match"])
    for fid, f in fx.items():
        st = f.get("start_utc") or ""
        if not st or st[:7] not in ("2026-11", "2026-12"):
            continue
        lg = f.get("league") or ("NFL" if f.get("sport") == "nfl" else "")
        pool = games.get(lg) if lg in games else (games["NBA"] + games["NCAAB"] if f.get("sport") == "basketball" else [])
        t1, t2, s0 = norm(f.get("team1")), norm(f.get("team2")), ts(st)
        best = None
        for g in pool or []:
            if not g["start"] or abs((ts(g["start"]) - s0).total_seconds()) > 6 * 3600:
                continue
            h, a = norm(g["home"]), norm(g["away"])
            sc1 = len(t1 & h) + len(t2 & a)
            sc2 = len(t1 & a) + len(t2 & h)
            sc, home1 = (sc1, True) if sc1 >= sc2 else (sc2, False)
            ok = (len(t1 & (h if home1 else a)) > 0) and (len(t2 & (a if home1 else h)) > 0)
            if ok and (best is None or sc > best[0]):
                best = (sc, g, home1)
        if not best:
            C[f"results unmatched {lg or f.get('sport')}"] += 1
            w.writerow([fid, lg, st, f.get("team1"), f.get("team2"), "", "", "", "", "", "", "no ESPN match"])
            continue
        _, g, home1 = best
        if not g["done"]:
            C["results matched but not final"] += 1
            stt = "matched, not final"
            s1 = s2 = ""
        else:
            C[f"results matched {lg or f.get('sport')}"] += 1
            stt = "final"
            s1, s2 = (g["hs"], g["as"]) if home1 else (g["as"], g["hs"])
        w.writerow([fid, lg, st, f.get("team1"), f.get("team2"), s1, s2, "home" if home1 else "away",
                    g["neutral"], g["home"], g["away"], stt])


# --------------------------------------------------------------------------------------------- kalshi
def kalshi():
    names = sorted(a for a in gh("api", f"repos/{SRC}/releases/tags/{IN_REL}", "-q", ".assets[]|.name").stdout.split()
                   if a.startswith("kalshi_basketball_books"))
    agg = defaultdict(lambda: {"n": 0, "c": 0.0, "usd": 0.0, "pyes": 0.0, "first": "", "last": ""})
    seen, big = set(), []
    for nm in names:
        p = fetch(nm)
        with gzip.open(p, "rt", errors="replace") as f:
            for ln in f:
                if '"kind":"trade"' not in ln:
                    C["kalshi non-trade lines (book reads, not summarised)"] += 1
                    continue
                try:
                    raw = json.loads(ln)["raw"]
                    tid = raw.get("trade_id")
                    if tid in seen:
                        C["kalshi duplicate trades dropped"] += 1
                        continue
                    seen.add(tid)
                    cnt = float(raw.get("count_fp") or raw.get("count") or 0)
                    yes = float(raw.get("yes_price_dollars") or 0)
                    side = raw.get("taker_side") or ""
                    px = yes if side == "yes" else float(raw.get("no_price_dollars") or (1 - yes))
                except Exception:
                    C["kalshi trade lines unreadable"] += 1
                    continue
                a = agg[raw.get("ticker", "")]
                t = raw.get("created_time") or ""
                a["n"] += 1; a["c"] += cnt; a["usd"] += cnt * px; a["pyes"] += cnt * yes
                a["first"] = t if not a["first"] or t < a["first"] else a["first"]
                a["last"] = t if t > a["last"] else a["last"]
                C["kalshi trades"] += 1
                if cnt * px >= BIG:
                    big.append([raw.get("ticker"), t, side, round(yes, 4), round(cnt, 2), round(cnt * px, 2)])
        os.remove(p)
    w = csv.writer(open(os.path.join(OUT, "pack_kalshi_trades.csv"), "w", newline=""))
    w.writerow(["ticker", "trades", "contracts", "notional_usd_taker_side", "vwap_yes", "first_trade_utc",
                "last_trade_utc"])
    for k, a in sorted(agg.items()):
        w.writerow([k, a["n"], round(a["c"], 2), round(a["usd"], 2), round(a["pyes"] / a["c"], 4) if a["c"] else "",
                    a["first"], a["last"]])
    w = csv.writer(open(os.path.join(OUT, "pack_kalshi_big.csv"), "w", newline=""))
    w.writerow(["ticker", "created_utc", "taker_side", "yes_price", "contracts", "notional_usd_taker_side"])
    w.writerows(sorted(big, key=lambda r: r[1]))
    C["kalshi tickers"] = len(agg)
    C["kalshi prints >= $5k"] = len(big)


README = """# Research pack (Dec 18, 2026)

Compact cut of the private research export `research-export-20261217` (faros4life/novig-runner). Research fields only:
no stakes, accounts, order ids or credentials. Times are UTC. Prices are DECIMAL odds as the book showed them
(exchanges: before any taker fee).

## pack_checkpoints.csv.gz
One row per game x book x market (spreads | totals) x checkpoint.
- checkpoint: `open` (first moment the book had a two-sided line), then T-24h, T-12h, T-6h, T-3h, T-1h, T-30m, T-10m
  before the listed start, and `close` (= at the listed start time).
- line: the book's MAIN line at that moment = the line with both sides live (and a sane two-way price, implied
  probabilities summing to 0.97-1.15) whose two prices are closest to even.
  Spreads: the line is team1's handicap (team1/team2 as in pack_fixtures.csv). Totals: the total.
- price_1_or_over / price_2_or_under: latest price on each side at or before the checkpoint (spreads: team1 / team2).
- limit_*: quoted limit or depth where the book publishes it (blank otherwise). tick_*: when that price was quoted, so
  stale quotes can be filtered. lines_live: how many two-sided lines the book had live.
- A checkpoint before the book's first tick is omitted.
- Raw ticks (every line, every tick) stay in the full export if a question needs them.

## pack_results.csv
Final scores from ESPN's public scoreboard matched by date (within 6 h) and team-name words. `match` = final |
matched, not final | no ESPN match. team1_is says whether team1 was ESPN's home team. Check a sample of matches
before relying on them; unmatched games are listed, never guessed.

## pack_kalshi_trades.csv / pack_kalshi_big.csv
Kalshi basketball trades from our archived captures (de-duplicated by trade id): per ticker totals, and every single
print of $5,000+ notional (contracts x the taker side's price). Order-book reads are in the full export only.

## pack_fixtures.csv
fixture_id, sport, league, start_utc (and how it was dated), team1, team2.

## Also available (full export, same release family)
basketball_minute_odds.tar (138 MB): every minute-by-minute odds snapshot for basketball - small enough to load whole.
"""


def publish():
    files = sorted(os.listdir(OUT))
    if gh("release", "view", REL, "-R", SRC, check=False).returncode:
        gh("release", "create", REL, "-R", SRC, "--title", "Research pack (compact, research fields only)",
           "--latest=false", "--notes", "Compact research pack built from research-export-20261217. Private repo. "
           "No credentials, stakes or account data.")
    for f in files:
        gh("release", "upload", REL, "-R", SRC, os.path.join(OUT, f), "--clobber")
    print(f"published {len(files)} files to the private release")
    if os.environ.get("GMAIL_APP_PASSWORD"):
        import smtplib
        from email import encoders
        from email.mime.base import MIMEBase
        from email.mime.multipart import MIMEMultipart
        from email.mime.text import MIMEText
        user, pw = os.environ["GMAIL_ADDRESS"], os.environ["GMAIL_APP_PASSWORD"]
        to = os.environ.get("EMAIL_TO") or user
        msg = MIMEMultipart()
        msg["Subject"] = "RESEARCH PACK: compact research data (Dec 18)"
        msg["From"], msg["To"] = user, to
        msg.attach(MIMEText(README, "plain", "utf-8"))
        tot = 0
        for f in files:
            sz = os.path.getsize(os.path.join(OUT, f))
            if tot + sz > 20 * 2**20:
                C["files too big to email (release only)"] += 1
                continue
            part = MIMEBase("application", "octet-stream")
            part.set_payload(open(os.path.join(OUT, f), "rb").read())
            encoders.encode_base64(part)
            part.add_header("Content-Disposition", "attachment", filename=f)
            msg.attach(part)
            tot += sz
        with smtplib.SMTP_SSL("smtp.gmail.com", 465, timeout=60) as s:
            s.login(user, pw)
            s.sendmail(user, [to], msg.as_string())
        print("pack emailed privately")


def main():
    os.makedirs(OUT, exist_ok=True)
    os.makedirs(TMP, exist_ok=True)
    fx = {r["fixture_id"]: r for r in csv.DictReader(open(fetch("fixtures_research.csv")))}
    with open(os.path.join(OUT, "pack_fixtures.csv"), "w", newline="") as g:
        w = csv.writer(g)
        w.writerow(["fixture_id", "sport", "league", "start_utc", "date_source", "team1", "team2"])
        for r in fx.values():
            w.writerow([r["fixture_id"], r["sport"], r["league"], r["start_utc"], r["date_source"], r["team1"], r["team2"]])
    open(os.path.join(OUT, "README_pack.md"), "w").write(README)
    steps = (os.environ.get("PACK_STEPS") or "results,kalshi,checkpoints").split(",")
    if "results" in steps:
        results(fx)
    if "kalshi" in steps:
        kalshi()
    if "checkpoints" in steps:
        checkpoints(fx)
    if os.environ.get("PACK_PUBLISH", "1") == "1":
        publish()
    for k, v in sorted(C.items()):
        print(f"{v:>12} {k}")
    return 0


if __name__ == "__main__":
    sys.exit(main())
