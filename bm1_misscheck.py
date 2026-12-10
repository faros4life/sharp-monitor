#!/usr/bin/env python3
"""Why did the live BM1 watcher miss triggers the backtest flagged? (Dec 10, Peter: "GO", item 1 follow-up.)

The live-vs-backtest comparison (hr_lag_verify PART=livecmp) found 9 backtest triggers while the watcher could see Hard
Rock; live caught 4 on time, Detroit 5.5 h late, and missed 4. This replays the watcher's OWN minute data (the bm1-odds
artifacts it archived) through its OWN check pieces (board_move.parse_event / detect / board_ok) around each missed
trigger, and says which condition failed live: not watched, no Hard Rock quote at the moving line, Pinnacle's move under
1.5 in this feed, Hard Rock not 1.5 behind, or no Board alert within 24 h. Read-only; prints games, sides, times and
point gaps (no prices). Runs in Actions (artifact download needs the GitHub token)."""
import glob
import gzip
import json
import os
import subprocess
import sys
from datetime import datetime, timedelta, timezone

import board_move as bm

REPO = os.environ.get("GITHUB_REPOSITORY", "faros4life/sharp-monitor")
# (league, away words, home words, market, side, backtest bet time UTC) - from the livecmp run of Dec 10
TARGETS = [
    ("NBA", "Lakers", "Thunder", "total", "UNDER", "2026-12-06T15:48:00Z"),
    ("NFL", "49ers", "Giants", "total", "UNDER", "2026-12-06T18:00:00Z"),
    ("NFL", "Panthers", "Vikings", "total", "OVER", "2026-12-06T21:18:00Z"),
    ("NHL", "Predators", "Blues", "moneyline", "Nashville Predators", "2026-12-06T21:40:00Z"),
    ("NHL", "Red Wings", "Devils", "moneyline", "Detroit Red Wings", "2026-12-09T16:49:00Z"),
    # controls the live watcher DID catch on time - the same replay must find them
    ("NHL", "Sharks", "Kings", "moneyline", "San Jose Sharks", "2026-12-10T00:29:00Z"),
    ("NFL", "Texans", "Steelers", "total", "UNDER", "2026-12-07T01:08:00Z"),
]
PAD = timedelta(minutes=45)


def tp(s):
    try:
        return datetime.fromisoformat(str(s).replace("Z", "+00:00"))
    except Exception:
        return None


def runs_covering(t):
    """board-move runs whose life covers t (the watcher keeps its 30-minute history in memory, per run)."""
    day = t.strftime("%Y-%m-%d")
    q = f"repos/{REPO}/actions/workflows/board-move.yml/runs?created={(t - timedelta(hours=7)).strftime('%Y-%m-%dT%H:%M:%SZ')}..{t.strftime('%Y-%m-%dT%H:%M:%SZ')}&per_page=100"
    out = subprocess.run(["gh", "api", q, "--jq", ".workflow_runs[] | [.id, .run_started_at, .updated_at] | @tsv"],
                         capture_output=True, text=True).stdout
    res = []
    for line in out.splitlines():
        rid, a, b = line.split("\t")
        if tp(a) and tp(b) and tp(a) <= t <= tp(b):
            res.append((rid, tp(a), tp(b)))
    return res


def load_snaps(rid):
    d = f"art/{rid}"
    if not os.path.isdir(d):
        os.makedirs(d, exist_ok=True)
        subprocess.run(["gh", "run", "download", rid, "-R", REPO, "-n", f"bm1-odds-{rid}", "-D", d],
                       capture_output=True, text=True)
    snaps = {}
    for f in glob.glob(f"{d}/**/bm1_*.json.gz", recursive=True):
        try:
            doc = json.load(gzip.open(f, "rt"))
        except Exception:
            continue
        t = tp(doc.get("recv_utc"))
        for ev in doc.get("events") or []:
            snaps.setdefault(ev.get("id"), []).append((t, ev))
    for k in snaps:
        snaps[k].sort(key=lambda x: x[0])
    return snaps


def board_alerts():
    rows = []
    for p in ("liquidity/history.jsonl", "liquidity-extra/history.jsonl"):
        try:
            rows += [json.loads(l) for l in open(p) if l.strip()]
        except Exception:
            pass
    try:
        rows += json.load(open("liquidity/alerts.json")).get("alerts", [])
    except Exception:
        pass
    return rows


def _p2(a, b):
    return None if not a or not b else 100 * (1 / a) / (1 / a + 1 / b)


def feedcmp(eid, snaps, lg, aw, hw, market, side, t):
    """Item 1, which feed is right (Dec 10): the same minutes in both feeds - Pinnacle's move and Hard Rock's lag at the
    trigger, and when each feed last saw Hard Rock change. Times and point sizes only, no prices."""
    import clv_ledger as cl
    import fair_replay as fr
    import hist_cache as hc
    fx = fr.fixtures()
    fid = next((k for k, f in fx.items() if f.get("lg") == lg and cl.tp(f.get("start"))
                and abs((cl.tp(f["start"]) - t).total_seconds()) < 18 * 3600
                and bm.words(aw) & (bm.words(f.get("n1")) | bm.words(f.get("n2")))
                and bm.words(hw) & (bm.words(f.get("n1")) | bm.words(f.get("n2")))), None)
    if not fid:
        print("  FEEDS: no OddsPapi fixture for this game")
        return
    f = fx[fid]
    h = hc.get_hist(fid, ["pinnacle", "hardrockbet"], cl.tp(f["start"]))
    if isinstance(h, dict) and h.get("_error"):
        print(f"  FEEDS: OddsPapi history unavailable ({h.get('_error')})")
        return
    mk = json.load(open(cl.MKFILE))["m"]
    pin, hrb = cl.book_markets(h, "pinnacle") or {}, cl.book_markets(h, "hardrockbet") or {}
    home_is_1 = bool(bm.words(hw) & bm.words(f.get("n1")))
    mins = [t - timedelta(minutes=m) for m in range(40, -11, -1)]

    def papi(book, mid, oa, ob):
        sa = fr.Ser(fr.series(((book.get(mid) or {}).get("outcomes") or {}).get(oa) or {}))
        sb = fr.Ser(fr.series(((book.get(mid) or {}).get("outcomes") or {}).get(ob) or {}))
        out = {}
        for m in mins:
            a, b = sa.at(m), sb.at(m)
            out[m] = _p2(a[1], b[1]) if a and b else None
        return out

    cands = []
    for mid, (sid, typ, hcap, outs) in mk.items():
        if sid != fr.SID[lg] or mid not in pin:
            continue
        nm = {v: k for k, v in outs.items()}
        if market == "total" and typ == "totals" and "Over" in nm:
            cands.append((("total", float(hcap)), mid, nm["Over"], nm["Under"]))
        if market == "moneyline" and typ == "moneyline" and "1" in nm and "2" in nm:
            a, b = (nm["1"], nm["2"]) if home_is_1 else (nm["2"], nm["1"])   # P(home), as the live parser keys it
            cands.append((("moneyline",), mid, a, b))
    live = {}
    for tt, ev in snaps.get(eid, []):
        live[tt.replace(second=0, microsecond=0)] = bm.parse_event(ev)
    best = None
    for key, mid, a, b in cands:
        pp, hp = papi(pin, mid, a, b), papi(hrb, mid, a, b)
        w = [pp[m] for m in mins if t - timedelta(minutes=30) <= m < t and pp[m] is not None]
        if pp.get(t) is None or not w:
            continue
        mv = max(pp[t] - min(w), max(w) - pp[t])
        if best is None or mv > best[0]:
            best = (mv, key, pp, hp)
    if not best:
        print("  FEEDS: OddsPapi has no Pinnacle quote on this market at the trigger")
        return
    mv, key, pp, hp = best

    def lv(book, m):
        s_ = live.get(m.replace(second=0, microsecond=0)) or {}
        e = (s_.get(book) or {}).get(key) if book == "pinnacle" else \
            ((s_.get(bm.HR) or s_.get("hardrockbet_fl") or {}).get(key))
        return None if not e else e.get("p")
    lp = {m: lv("pinnacle", m) for m in mins}
    lh = {m: lv("hr", m) for m in mins}
    wl = [lp[m] for m in mins if t - timedelta(minutes=30) <= m < t and lp[m] is not None]
    lmv = None if lp.get(t) is None or not wl else max(lp[t] - min(wl), max(wl) - lp[t])
    sgn = 1 if (pp[t] - min(w for w in [pp[m] for m in mins if t - timedelta(minutes=30) <= m < t] if w is not None)) >= \
        (max(w for w in [pp[m] for m in mins if t - timedelta(minutes=30) <= m < t] if w is not None) - pp[t]) else -1

    def beh(pmap, hmap):
        return None if pmap.get(t) is None or hmap.get(t) is None else (pmap[t] - hmap[t]) * sgn

    def last_change(m_):
        prev, last = None, None
        for m in mins:
            if m > t + timedelta(minutes=10):
                break
            v = m_.get(m)
            if v is not None and prev is not None and abs(v - prev) >= 0.5:
                last = m
            if v is not None:
                prev = v
        return last
    f_ = lambda x: "-" if x is None else f"{x:.2f}"
    g_ = lambda x: "none in window" if x is None else x.strftime("%H:%MZ")
    print(f"  FEEDS at line {key[1:] or 'ML'} (the line OddsPapi's Pinnacle moved most):")
    print(f"    Pinnacle move into the trigger minute: OddsPapi {f_(mv)} pts | live feed {f_(lmv)} pts")
    print(f"    Hard Rock behind Pinnacle at the trigger: OddsPapi {f_(beh(pp, hp))} | live feed {f_(beh(lp, lh))}")
    print(f"    last Hard Rock change (0.5+ pts) up to +10 min: OddsPapi {g_(last_change(hp))} | live feed {g_(last_change(lh))}")
    print(f"    last Pinnacle change (0.5+ pts) up to +10 min: OddsPapi {g_(last_change(pp))} | live feed {g_(last_change(lp))}")


def main():
    alerts = board_alerts()
    print(f"bm1_misscheck: {len(TARGETS)} triggers; board alerts loaded {len(alerts)}")
    for lg, aw, hw, market, side, ts in TARGETS:
        t = tp(ts)
        print(f"\n== {lg} {aw} @ {hw} | {market} {side} | backtest bet {ts}")
        runs = runs_covering(t)
        if not runs:
            print("  NOT WATCHED: no watcher run was alive at that minute")
            continue
        eid = None
        for rid, ra, rb in runs:            # overlapping runs: the one whose archive holds the game
            snaps = load_snaps(rid)
            eid = next((k for k, v in snaps.items()
                        if v and bm.words(aw) & bm.words(v[0][1].get("away_team"))
                        and bm.words(hw) & bm.words(v[0][1].get("home_team"))), None)
            print(f"  watcher run {rid} alive {ra:%H:%MZ}-{rb:%H:%MZ}: {len(snaps)} games archived, this game "
                  f"{'IN' if eid else 'NOT in'} its archive; history began {(t - ra).total_seconds() / 60:.0f} min before")
            if eid:
                break
        if not eid:
            names = sorted({f"{v[0][1].get('away_team')} @ {v[0][1].get('home_team')}" for v in snaps.values() if v})
            print(f"  NOT IN THE WATCH LIST. Games it watched: {names[:20]}")
            continue
        seq = [(tt, ev) for tt, ev in snaps[eid] if t - PAD <= tt <= t + timedelta(minutes=15)]
        print(f"  snapshots of the game within -45/+15 min: {len(seq)}")
        hist, verdicts, best = {}, set(), None
        for tt, ev in sorted(snaps[eid], key=lambda x: x[0]):
            if tt > t + timedelta(minutes=15):
                break
            snap = bm.parse_event(ev)
            pin = snap.get("pinnacle") or {}
            hr = snap.get(bm.HR) or snap.get("hardrockbet") or snap.get("hardrockbet_fl") or {}
            if tt >= t - PAD:
                for key, e in pin.items():
                    if key[0] != market:
                        continue
                    mv = bm.detect(hist.get(key) or [], tt, e["p"])
                    size = None
                    w = [(a, p) for a, p in (hist.get(key) or []) if tt - bm.WIN <= a < tt and p is not None]
                    if w and e["p"] is not None:
                        size = max(e["p"] - min(p for _, p in w), max(p for _, p in w) - e["p"])
                    h = hr.get(key)
                    beh = None
                    if mv and h and h.get("p") is not None:
                        beh = (e["p"] - h["p"]) * mv[0]
                    sd = bm.side_of(key, mv[0], ev) if mv else None
                    cand = (size or 0, tt, key, bool(h), beh, sd)
                    if best is None or cand[0] > best[0]:
                        best = cand
                    if not mv:
                        verdicts.add("move<1.5 in this feed")
                        continue
                    if sd != side:
                        verdicts.add("moved the OTHER way in this feed")
                        continue
                    if not h or h.get("p") is None:
                        verdicts.add("no Hard Rock quote at the moving line")
                        continue
                    if beh < bm.MIN_PTS:
                        verdicts.add(f"Hard Rock not 1.5 behind (had {beh:.2f})")
                        continue
                    b = bm.board_ok(alerts, dict(ev, id=eid), lg, market, side, tt)
                    if not b:
                        verdicts.add("no Board alert within 24 h in the feed")
                        continue
                    verdicts.add(f"WOULD TRIGGER LIVE at {tt:%H:%MZ} line {key[1:] or ''}")
            for key, e in pin.items():
                hist.setdefault(key, []).append((tt, e["p"]))
        hr_lines = sum(1 for tt, ev in seq
                       if (bm.parse_event(ev).get(bm.HR) or bm.parse_event(ev).get("hardrockbet_fl")))
        print(f"  snapshots with any Hard Rock quote: {hr_lines} of {len(seq)}")
        if best:
            print(f"  biggest live Pinnacle move on this market in the window: {best[0]:.2f} pts at {best[1]:%H:%MZ} "
                  f"(line {best[2][1:] or 'ML'}; Hard Rock quoting it: {best[3]}; behind: "
                  f"{'-' if best[4] is None else f'{best[4]:.2f}'}; side {best[5]})")
        try:
            feedcmp(eid, snaps, lg, aw, hw, market, side, t)
        except Exception as ex:
            print(f"  FEEDS: comparison failed ({type(ex).__name__}: {str(ex)[:80]})")
        trig = sorted(v for v in verdicts if v.startswith("WOULD"))
        rest = sorted({v.split(" (had")[0] for v in verdicts if not v.startswith("WOULD")})
        print("  live verdicts: " + ("; ".join(trig[:2] + rest) or "none"))


if __name__ == "__main__":
    sys.exit(main())
