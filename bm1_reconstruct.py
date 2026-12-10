#!/usr/bin/env python3
"""BM1 RECONSTRUCTION ON THE LIVE FEED (Peter, Dec 10 2026: "Reconstruct BM1 using the actual live feed's observed
timestamps and prices. I want to know what was genuinely detectable and executable in real time.")

What it does, all read-only:
  1. LIVE REPLAY. Every minute the BM1 watcher archived (bm1-odds-<run> artifacts: Pinnacle + Hard Rock as The Odds API
     returned them, with receive times) is replayed through the watcher's OWN trigger code (board_move.check), run by
     run, with only the Board alerts that existed at that minute. That is what the live feed could detect.
  2. BACKTEST. The corrected OddsPapi backtest's flags for the same games (hr_lag_verify livecmp, dumped to JSON).
  3. COMPARE, game by game with canonical team ids (board_match_verify): flagged by both (and the live delay), by the
     backtest only (with the exact reason the live feed missed it), by the live feed only.
  4. GRADE the live-detectable triggers at the price the live feed showed (Hard Rock's, the alert price), with economic
     CLV against Pinnacle's last pre-game price in the same feed, by market, chronological halves, fair-or-better vs
     alert-or-better, and BM1 config (v1 before Dec 10 11:39 AM ET, v2 after: NHL totals paper).
Public log: games, sides, times, results, units, ROI and CLV percentages - no stakes, no dollar figures.
"""
import glob
import gzip
import json
import os
import subprocess
import sys
from bisect import bisect_left, bisect_right
from collections import Counter, defaultdict
from datetime import datetime, timedelta, timezone

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
import board_match_verify as bv
import board_move as bm

REPO = os.environ.get("GITHUB_REPOSITORY", "faros4life/sharp-monitor")
FROM = datetime.fromisoformat(os.environ.get("REC_FROM", "") or "2026-12-06T05:53:00+00:00")
HR_OUTAGE = (datetime(2026, 12, 7, 1, 11, tzinfo=timezone.utc), datetime(2026, 12, 9, 15, 22, tzinfo=timezone.utc))
SPORT_LG = {v: k for k, v in bm.SPORT.items()}


def tp(s):
    try:
        return datetime.fromisoformat(str(s).replace("Z", "+00:00")) if s else None
    except ValueError:
        return None


def iso(t):
    return t.strftime("%Y-%m-%dT%H:%M:%SZ")


# ----------------------------------------------------------------------------------------------- data
def watcher_runs():
    """[(run id, started, ended)] for board-move runs since FROM, oldest first."""
    out, page = [], 1
    while True:
        q = (f"repos/{REPO}/actions/workflows/board-move.yml/runs?created=>={(FROM - timedelta(hours=6)).strftime('%Y-%m-%d')}"
             f"&per_page=100&page={page}")
        r = subprocess.run(["gh", "api", q, "--jq", ".workflow_runs[] | [.id, .run_started_at, .updated_at, .status] | @tsv"],
                           capture_output=True, text=True)
        rows = [x.split("\t") for x in r.stdout.splitlines() if x.strip()]
        out += [(a, tp(b), tp(c)) for a, b, c, st in rows if st == "completed" and tp(b) and tp(c)]
        if len(rows) < 100:
            break
        page += 1
    return sorted(out, key=lambda x: x[1])


def load_run(rid):
    """[(receive time, league, event)] from one run's archive, oldest first; [] when the artifact is gone or empty."""
    d = f"art/{rid}"
    if not os.path.isdir(d):
        os.makedirs(d, exist_ok=True)
        subprocess.run(["gh", "run", "download", str(rid), "-R", REPO, "-n", f"bm1-odds-{rid}", "-D", d],
                       capture_output=True, text=True)
    out = []
    for f in glob.glob(f"{d}/**/bm1_*.json.gz", recursive=True):
        try:
            doc = json.load(gzip.open(f, "rt"))
        except Exception:
            continue
        key = str(doc.get("sport") or "")
        lg = next((lg for sk, lg in SPORT_LG.items() if f"bm1_{sk}_" in key), None)
        t = tp(doc.get("recv_utc"))
        if not lg or not t:
            continue
        for ev in doc.get("events") or []:
            out.append((t, lg, ev))
    return sorted(out, key=lambda x: x[0])


def board_alerts():
    rows = []
    for p in ("liquidity/history.jsonl",):
        try:
            rows += [json.loads(l) for l in open(p) if l.strip()]
        except Exception:
            pass
    try:
        d = json.load(open(bm.FEED))
        rows += d if isinstance(d, list) else (d.get("alerts") or [])
    except Exception:
        pass
    seen, out = set(), []
    for a in rows:
        k = (a.get("key"), a.get("alerted_utc"))
        if a.get("league") in bm.SPORT and a.get("market") in ("total", "moneyline") and tp(a.get("alerted_utc")) \
                and k not in seen:
            seen.add(k)
            out.append(a)
    return out


class Board:
    """Board alerts by league, sorted by time, so each minute sees only the alerts of the 24 hours before it."""
    def __init__(self, alerts):
        self.by = defaultdict(list)
        for a in alerts:
            self.by[a["league"]].append((tp(a["alerted_utc"]), a))
        for v in self.by.values():
            v.sort(key=lambda x: x[0])
        self.ts = {lg: [t for t, _ in v] for lg, v in self.by.items()}

    def window(self, lg, t):
        ts = self.ts.get(lg) or []
        i, j = bisect_left(ts, t - bm.BOARD_BACK), bisect_right(ts, t)
        return [a for _, a in self.by[lg][i:j]]


# ----------------------------------------------------------------------------------------------- 1. live replay
def replay(runs, board):
    """Every trigger the live feed produced, through board_move.check exactly as the watcher runs it, run by run (each
    run keeps its own 30-minute history, as the watcher does). Also returns the archive index for the miss analysis."""
    played, trig, index, closes, ev_teams = set(), [], defaultdict(list), {}, {}
    for rid, ra, rb in runs:
        snaps = load_run(rid)
        if not snaps:
            continue
        hist = {}
        for t, lg, ev in snaps:
            eid = ev.get("id")
            snap = bm.parse_event(ev)
            # Dec 10 (instrument fix): until Dec 9 15:22 UTC the watcher asked for Hard Rock as "hardrockbet_fl", and the
            # archive keeps the key it was given - the first reconstruction read those minutes as "no Hard Rock" and
            # could not reproduce the Dec 6 flags the watcher actually made from them.
            if not snap.get(bm.HR) and snap.get("hardrockbet_fl"):
                snap[bm.HR] = snap["hardrockbet_fl"]
            index[eid].append((t, lg, rid, {"pin": bool(snap.get("pinnacle")),
                                            "hr": bool(snap.get(bm.HR) or snap.get("hardrockbet"))}))
            if eid not in ev_teams:
                ev_teams[eid] = (lg, frozenset([bv.team_id(lg, ev.get("away_team")), bv.team_id(lg, ev.get("home_team"))]),
                                 tp(ev.get("commence_time")))
            h = {k[1:]: v for k, v in hist.items() if k[0] == eid}
            for key, side, row in bm.check(ev, lg, snap, h, board.window(lg, t), t, played):
                played.add(tuple(row["gd"]))
                row["run"] = rid
                row["config"] = bm.config_epoch(row["utc"])
                row["paper"] = (lg, row["market"]) in bm.PAUSED and row["config"] == "v2"
                trig.append(row)
            st = tp(ev.get("commence_time"))
            for k, e in (snap.get("pinnacle") or {}).items():
                hk = (eid,) + k
                hist.setdefault(hk, []).append((t, e["p"]))
                hist[hk] = [x for x in hist[hk] if x[0] >= t - bm.WIN - timedelta(minutes=5)]
                if st and t < st and e.get("p") is not None:
                    closes[(eid,) + k] = (t, e["p"])        # last pre-game Pinnacle no-vig in the live feed
    return trig, index, closes, ev_teams


# ----------------------------------------------------------------------------------------------- 2-3. compare
def gkey(lg, game, market, side):
    """Canonical (league, team pair, ET date of start is added by the caller, market, side id)."""
    a, h = bv.split_game(game)
    ids = frozenset([bv.team_id(lg, a), bv.team_id(lg, h)])
    sd = side if market == "total" else bv.team_id(lg, side)
    return (lg, ids, market, sd)


def bt_key(r):
    lg = r.get("lg") or r.get("league")
    if r.get("market") == "totals":
        mk, sd = "total", (str(r.get("side")).upper() if str(r.get("side")).upper() in ("OVER", "UNDER") else None)
    else:
        mk, sd = "moneyline", bv.team_id(lg, r.get("n1") if str(r.get("side")) == "1" else r.get("n2"))
    return (lg, frozenset([bv.team_id(lg, r.get("n1")), bv.team_id(lg, r.get("n2"))]), mk, sd)


def same_game(t1, t2):
    return t1 and t2 and abs((t1 - t2).total_seconds()) <= 6 * 3600


def compare(bt_rows, trig):
    lv = defaultdict(list)
    for x in trig:
        k = gkey(x["league"], x["game"], x["market"], x["side"])
        if None not in k and None not in k[1]:
            lv[k].append(x)
    both, bonly, used = [], [], set()
    for r in bt_rows:
        k = bt_key(r)
        if None in k or None in k[1]:
            continue
        hit = next((x for x in lv.get(k, []) if same_game(tp(x["start_utc"]), tp(r.get("start")))), None)
        if hit:
            both.append((k, r, hit))
            used.add(id(hit))
        else:
            bonly.append((k, r))
    lonly = [(k, x) for k, xs in lv.items() for x in xs if id(x) not in used]
    return both, bonly, lonly


def miss_reason(k, b, index, runs, ev_teams, trig_any):
    """Why a backtest trigger is not in the live feed's triggers. Checked in order; the first that applies."""
    t = tp(b.get("move_utc")) + timedelta(seconds=60)
    if t < FROM:
        return "before BM1 went live"
    alive = [r for r in runs if r[1] <= t <= r[2]]
    if not alive:
        return "watcher not running at that minute"
    eids = [eid for eid, tm in ev_teams.items() if tm[0] == k[0] and tm[1] == k[1] and same_game(tm[2], tp(b.get("start")))]
    if not eids:
        return "game never on the live watch list (no Board match live, beyond 36 h, or the 20-game cap)"
    seq = [x for e in eids for x in index[e] if abs((x[0] - t).total_seconds()) <= 45 * 60]
    if not seq:
        return "game not polled within 45 min of the backtest trigger"
    if not any(len(x) > 3 and x[3]["hr"] for x in seq):
        return ("Hard Rock feed key outage (no Hard Rock prices in the live feed)" if HR_OUTAGE[0] <= t <= HR_OUTAGE[1]
                else "Hard Rock not quoting this game in the live feed at that time")
    if trig_any.get((k[0], k[1], k[2])):
        return "live flagged the OTHER side of this market first (one flag per game-direction)"
    return "the live feed's Pinnacle move or Hard Rock lag did not reach 1.5 points (feed timing/values differ)"


# ----------------------------------------------------------------------------------------------- 4. grade
def grade(trig, closes):
    import sharp_monitor as sm
    out = []
    for x in trig:
        e = {"game": x["game"], "sport": x["league"], "start": x["start_utc"],
             "kind": "tot" if x["market"] == "total" else "ml",
             "side": ("Over" if x["side"] == "OVER" else "Under") if x["market"] == "total" else x["side"],
             "pt": x["line"] if x["line"] is not None else 0}
        try:
            g = sm.find_game(e)
            s = sm.settle(e, g) if g else None
        except Exception:
            s = None
        res = s[0] if s else None
        key = ("total", float(x["line"])) if x["market"] == "total" else ("moneyline",)
        c = closes.get((x["event_id"],) + key)
        a_, h_ = x["game"].split(" @ ", 1)
        pc = bm.side_p(c[1], key, x["side"], h_) if c else None
        out.append(dict(x, result=res, econ_clv=bm.clv(x["hr_dec"], pc) if pc is not None else None,
                        mkt_clv=bm.clv(x["fair_dec"], pc) if pc is not None else None,
                        tier="FAIR_OR_BETTER" if x["hr_dec"] >= x["fair_dec"] - 1e-9 else "ALERT_ONLY (below fair)"))
    return out


def stats(xs):
    """Flat 1u risk at the alert price and BM1's to-win sizing; economic and market-movement CLV; counts only."""
    g = [x for x in xs if x.get("result") in ("W", "L", "P")]
    if not g:
        return f"n {len(xs)}, graded 0"
    W, L, P = (sum(1 for x in g if x["result"] == c) for c in "WLP")
    u = sum((x["hr_dec"] - 1) if x["result"] == "W" else (-1 if x["result"] == "L" else 0) for x in g)
    tw = [(1.0 if x["result"] == "W" else (-1 / (x["hr_dec"] - 1) if x["result"] == "L" else 0.0), 1 / (x["hr_dec"] - 1))
          for x in g]
    net, risk = sum(a for a, _ in tw), sum(b for _, b in tw)
    ec = [x["econ_clv"] for x in g if x.get("econ_clv") is not None]
    mc = [x["mkt_clv"] for x in g if x.get("mkt_clv") is not None]
    return (f"n {len(xs)} ({len({x['event_id'] for x in xs})} games), graded {len(g)}: {W}-{L}-{P}, flat {u:+.2f}u "
            f"(ROI {100 * u / len(g):+.1f}%), to-win sizing ROI {100 * net / risk:+.1f}%; economic CLV "
            f"{(f'{sum(ec) / len(ec):+.2f}%' if ec else '-')} (n {len(ec)}), market-movement CLV "
            f"{(f'{sum(mc) / len(mc):+.2f}%' if mc else '-')}")


def main():
    runs = watcher_runs()
    alerts = board_alerts()
    print(f"BM1 RECONSTRUCTION ON THE LIVE FEED - from {FROM:%b %d %H:%M} UTC; watcher runs {len(runs)}; "
          f"Board alerts {len(alerts)}")
    trig, index, closes, ev_teams = replay(runs, Board(alerts))
    have = sum(1 for r in runs if os.path.isdir(f"art/{r[0]}") and glob.glob(f"art/{r[0]}/**/*.gz", recursive=True))
    print(f"  runs with an archive: {have} of {len(runs)}; games polled {len(index)}; live-feed triggers {len(trig)}")
    g = grade(trig, closes)
    live = [x for x in g if not x["paper"]]
    print("\nLIVE-FEED TRIGGERS, graded at the price the live feed showed (Hard Rock, the alert price)")
    print(f"  ALL live markets: {stats(live)}")
    for lg, mk in (("NHL", "moneyline"), ("NBA", "total"), ("NFL", "total"), ("NHL", "total")):
        xs = [x for x in g if x["league"] == lg and x["market"] == mk]
        print(f"  {lg} {'totals' if mk == 'total' else 'moneylines'}{' (paper from Dec 10)' if (lg, mk) in bm.PAUSED else ''}: "
              f"{stats(xs)}")
    srt = sorted(live, key=lambda x: x["utc"])
    h = len(srt) // 2
    print(f"  halves (chronological): 1st {stats(srt[:h])} | 2nd {stats(srt[h:])}")
    for tier in ("FAIR_OR_BETTER", "ALERT_ONLY (below fair)"):
        print(f"  {tier}: {stats([x for x in live if x['tier'] == tier])}")
    for cfg in ("v1", "v2"):
        print(f"  config {cfg}: {stats([x for x in g if x['config'] == cfg and not x['paper']])}")
    print(f"  paper (NHL totals from Dec 10): {stats([x for x in g if x['paper']])}")

    try:
        bt_rows = json.load(open(os.environ.get("LIVECMP_DUMP", "") or "bt_flags.json"))
    except Exception:
        bt_rows = None
    if bt_rows is None:
        print("\nBACKTEST COMPARISON: no backtest dump - run hr_lag_verify (livecmp) first in the same job")
    else:
        both, bonly, lonly = compare(bt_rows, trig)
        trig_any = {gkey(x["league"], x["game"], x["market"], x["side"])[:3] for x in trig}
        trig_any = {k: True for k in trig_any}
        print(f"\nLIVE FEED vs CORRECTED OddsPapi BACKTEST (same rule, same games, one per game-direction)")
        print(f"  backtest triggers {len(bt_rows)} | BOTH {len(both)} | backtest only (live could not) {len(bonly)} | "
              f"live only {len(lonly)}")
        if both:
            for mk in sorted({k[2] + ' ' + k[0] for k, _, _ in both}):
                d = sorted((tp(l["utc"]) - (tp(b["move_utc"]) + timedelta(seconds=60))).total_seconds() / 60
                           for k, b, l in both if k[2] + ' ' + k[0] == mk)
                print(f"  live delay vs backtest, {mk}: median {d[len(d) // 2]:+.1f} min (min {d[0]:+.1f}, max {d[-1]:+.1f}, "
                      f"n {len(d)})")
        why = Counter()
        for k, b in bonly:
            r = miss_reason(k, b, index, runs, ev_teams, trig_any)
            why[r] += 1
            print(f"    MISSED LIVE: {b.get('lg')} {b.get('n2')} @ {b.get('n1')} {b.get('market')} {b.get('side')} "
                  f"(backtest {str(b.get('move_utc'))[:16]}Z, result {b.get('result')}) - {r}")
        for r, n in why.most_common():
            print(f"  reason: {r}: {n}")
        bg = [b for _, b in bonly if b.get("result") in ("W", "L", "P") and b.get("entry_dec_after_fee")]
        if bg:
            u = sum((b["entry_dec_after_fee"] - 1) if b["result"] == "W" else (-1 if b["result"] == "L" else 0) for b in bg)
            print(f"  what the missed backtest triggers did: n {len(bg)}, flat {u:+.2f}u (ROI {100 * u / len(bg):+.1f}%)")
        for k, x in lonly:
            print(f"    LIVE ONLY: {x['league']} {x['game']} {x['market']} {x['side']} ({x['utc'][:16]}Z)")

    flags = [json.loads(l) for l in open(bm.PLAYS) if l.strip()]
    fk = {tuple(f["gd"]) for f in flags}
    rk = {tuple(x["gd"]) for x in trig}
    print(f"\nREPLAY vs ACTUAL WATCHER FLAGS: actual {len(flags)}, replayed {len(trig)}, both {len(fk & rk)}, "
          f"actual only {len(fk - rk)}, replay only {len(rk - fk)}")
    for f in flags:
        if tuple(f["gd"]) not in rk:
            print(f"    actual flag not reproduced: {f['league']} {f['game']} {f['market']} {f['side']} ({f['utc'][:16]}Z)")
    for x in trig:
        if tuple(x["gd"]) not in fk:
            print(f"    replay-only trigger: {x['league']} {x['game']} {x['market']} {x['side']} ({x['utc'][:16]}Z)")
    json.dump([{k: v for k, v in x.items() if k not in ("hr_dec", "fair_dec")} for x in g],
              open("bm1_reconstruct_triggers.json", "w"))


if __name__ == "__main__":
    sys.exit(main())
