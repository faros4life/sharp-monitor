"""Dec 10 (Peter, 12:17 PM): BM1's 30-play ROI WARNING - 30 distinct SETTLED plays (bot fills + confirmed manual bets),
actual stakes, payouts and fees from the tracker, ROI = net realized / settled risked, paper NHL totals, unfilled and
pending excluded, ONE warning below -10% with record, net, units, ROI and economic CLV, never an automatic shutdown.
OFFLINE - nothing is sent or placed."""
import io
import json
import os
import sys
import tempfile
from contextlib import redirect_stdout
from datetime import datetime, timedelta, timezone

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
import board_move as bm

OK, BAD = [], []


def ok(name, cond, got=""):
    (OK if cond else BAD).append(name)
    print(("PASS  " if cond else "FAIL  ") + name + ("" if cond else f"   got: {got}"))


T0 = datetime(2026, 12, 6, 18, 0, tzinfo=timezone.utc)
Z = lambda t: t.strftime("%Y-%m-%dT%H:%M:%SZ")
TEAMS = [("Buffalo Bills", "New England Patriots"), ("Miami Dolphins", "Denver Broncos"),
         ("Detroit Red Wings", "New Jersey Devils"), ("Nashville Predators", "Vancouver Canucks")]


def flag(i, market="total", side="OVER", status="to_bot", league="NFL"):
    a, h = TEAMS[i % len(TEAMS)]
    st = T0 + timedelta(days=i)
    return {"gd": [f"ev{i}", market, side], "game": f"{a} @ {h}", "league": league, "market": market, "side": side,
            "line": 44.5 if market == "total" else None, "start_utc": Z(st), "utc": Z(st - timedelta(hours=3)),
            "status": status}


def row(i, f, book="Novig", source="bot", stake=100.0, result="W", profit=None, bet=None, **kw):
    if profit is None and result:
        profit = {"W": 90.0, "L": -stake, "P": 0.0}[result]
    return dict({"id": f"r{i}-{book}-{stake}", "book": book, "source": source, "league": f["league"], "game": f["game"],
                 "bet": bet or (f"Over 44.5 (-110)" if f["market"] == "total" else f"{f['side']} (+150)"),
                 "stake": stake, "result": result, "profit": profit, "game_start": f["start_utc"]}, **kw)


def place(f, venue="novig", source="bot", net_dec=1.9):
    return {"action": "placed", "gd": f["gd"], "venue": venue, "source": source, "net_dec": net_dec}


# ---------------------------------------------------------------- matching the money to the play
f0 = flag(0)
ok("a bot play takes the bot's own rows on its book", len(bm.roi_rows_for(f0, place(f0), [row(0, f0)])) == 1)
ok("...not Peter's rows on the same game", bm.roi_rows_for(f0, place(f0), [row(0, f0, source="Peter")]) == [])
ok("...not another book's rows", bm.roi_rows_for(f0, place(f0), [row(0, f0, book="Kalshi")]) == [])
ok("...not the other side", bm.roi_rows_for(f0, place(f0), [row(0, f0, bet="Under 44.5 (-110)")]) == [])
ok("...not a duplicate note", bm.roi_rows_for(f0, place(f0), [row(0, f0, dup_of="x")]) == [])
ok("...not the same teams on another day",
   bm.roi_rows_for(f0, place(f0), [row(0, f0, game_start=Z(T0 + timedelta(days=3)))]) == [])
fm = place(f0, venue="hardrock", source="Peter")
ok("a manual play takes Peter's Hard Rock rows", len(bm.roi_rows_for(f0, fm, [row(0, f0, book="Hard Rock",
                                                                                   source="Peter (Hard Rock note)")])) == 1)
f2 = flag(2, market="moneyline", side="Detroit Red Wings", league="NHL")
ok("a moneyline play matches its team", len(bm.roi_rows_for(f2, place(f2), [row(2, f2, bet="Detroit Red Wings")])) == 1)
ok("...not the other team", bm.roi_rows_for(f2, place(f2), [row(2, f2, bet="New Jersey Devils")]) == [])
ok("...and a NO on the other team is our team", len(bm.roi_rows_for(f2, place(f2), [row(2, f2, bet="New Jersey Devils",
                                                                                          flip=True)])) == 1)


# ---------------------------------------------------------------- the review
def build(n, results, stakes=None):
    rows, placed, bets = [], {}, []
    for i in range(n):
        f = flag(i)
        f["gd"] = [f"ev{i}", "total", "OVER"]
        rows.append(f)
        placed[bm.gkey(f)] = place(f, net_dec=1.9)
        st = (stakes or {}).get(i, 100.0)
        bets.append(row(i, f, stake=st, result=results[i], profit={"W": 0.9 * st, "L": -st, "P": 0.0}[results[i]]
                        if results[i] else None))
    return rows, placed, bets


res = ["W"] * 13 + ["L"] * 17                 # 13 x +90 - 17 x 100 = -530 on 3000 -> -17.7%
rows, placed, bets = build(30, res)
close = {bm.gkey(r): {"p_side": 50.0} for r in rows}
rv = bm.roi_review(rows, placed, bets, close)
ok("30 distinct settled plays", rv["settled"] == 30, rv["settled"])
ok("ROI = net realized / settled risked (-530 / 3000)", abs(rv["roi"] - (-530 / 3000)) < 1e-9, rv["roi"])
ok("record from each play's own settled result", (rv["W"], rv["L"], rv["P"]) == (13, 17, 0))
ok("units at the $100 unit", abs(rv["units"] - (-5.3)) < 1e-9, rv["units"])
ok("economic CLV = price taken x Pinnacle close - 1 (1.9 x 0.50 - 1 = -5%)", abs(rv["clv"] - (-5.0)) < 1e-9, rv["clv"])

rows2, placed2, bets2 = build(30, res)
bets2.append(row(0, rows2[0], stake=50.0, result="W", profit=45.0, id="second-fill"))   # a second fill, same play
rv2 = bm.roi_review(rows2, placed2, bets2, {})
ok("two fills on one play = ONE play, both stakes and payouts counted", rv2["settled"] == 30
   and abs(rv2["risked"] - 3050) < 1e-9 and abs(rv2["net"] - (-485)) < 1e-9, (rv2["settled"], rv2["risked"], rv2["net"]))

rows3, placed3, bets3 = build(30, res[:29] + [None])
rv3 = bm.roi_review(rows3, placed3, bets3, {})
ok("a pending bet is left out (29 settled, 1 pending)", rv3["settled"] == 29 and rv3["pending"] == 1, rv3)
rows4, placed4, bets4 = build(30, res)
rows4[5]["status"] = "paused_paper"
ok("a paper NHL-totals flag never counts", bm.roi_review(rows4, placed4, bets4, {})["settled"] == 29)
rows5, placed5, bets5 = build(30, res)
bets5 = bets5[1:]                                       # play 0: no tracker row (unfilled / not found)
rv5 = bm.roi_review(rows5, placed5, bets5, {})
ok("a play with no money row (unfilled or not found) is left out and counted", rv5["settled"] == 29
   and rv5["unmatched"] == 1, rv5)
rows6, placed6, bets6 = build(30, res)
bets6[3]["source"] = "Peter (Hard Rock note, est. stake)"
placed6[bm.gkey(rows6[3])].update(source="Peter", venue="novig")
rv6 = bm.roi_review(rows6, placed6, bets6, {})
ok("an ESTIMATED stake is not an actual stake: left out and counted", rv6["settled"] == 29 and rv6["estimated"] == 1, rv6)


# ---------------------------------------------------------------- the warning: once, below -10% only, never a stop
class Sent(list):
    def __call__(self, title, body, **kw):
        self.append((title, body, kw))


def run_warning(rows, placed, bets, state=None):
    d = tempfile.mkdtemp()
    bm.ROI_STATE = os.path.join(d, "roi.json")
    if state is not None:
        json.dump(state, open(bm.ROI_STATE, "w"))
    import sharp_monitor as sm
    import tracker_store
    sent, saved = Sent(), (sm.notify, tracker_store.load)
    sm.notify, tracker_store.load = sent, (lambda: {"bets": {b["id"]: b for b in bets}})
    buf = io.StringIO()
    try:
        with redirect_stdout(buf):
            bm.roi_warning(rows, placed, {}, datetime(2026, 12, 20, tzinfo=timezone.utc))
    finally:
        sm.notify, tracker_store.load = saved
    return sent, json.load(open(bm.ROI_STATE)), buf.getvalue()


sent, st, log = run_warning(rows, placed, bets)
ok("30 settled, ROI -17.7%: ONE warning sent", len(sent) == 1 and st["state"] == "WARNED", (len(sent), st))
t, body, kw = sent[0]
ok("most important first: the title carries ROI against the line", t.startswith("BM1 30-PLAY ROI WARNING: ROI -17.7% "
                                                                               "(below -10%)"), t)
ok("the warning carries record, net, units, ROI and economic CLV", all(x in body for x in (
    "Record 13-17-0", "Net -$530.00", "-5.30u", "ROI -17.7%", "Economic CLV")), body)
ok("it says the decision is Peter's and nothing was paused", "Your decision - nothing has been paused" in body)
ok("it reaches the phone on both channels", kw.get("live") is True)
ok("the log and the state file carry counts, never dollars", "$" not in log and "$" not in json.dumps(st), (log, st))
sent2, st2, _ = run_warning(rows, placed, bets, state=st)
ok("one-time: a second evaluation sends nothing", sent2 == [] and st2["sent_utc"] == st["sent_utc"], st2)
okres = ["W"] * 16 + ["L"] * 14                  # 16 x 90 - 1400 = +40 -> +1.3%
r7, p7, b7 = build(30, okres)
ok("ROI above -10% at 30: nothing sent", run_warning(r7, p7, b7)[0] == [])
r8, p8, b8 = build(29, res[:29])
ok("29 settled plays, ROI well below: not yet (needs 30)", run_warning(r8, p8, b8)[0] == [])
d = tempfile.mkdtemp()
bm.ROI_STATE = os.path.join(d, "roi.json")
import tracker_store
_s = tracker_store.load
tracker_store.load = lambda: (_ for _ in ()).throw(RuntimeError("no key"))
buf = io.StringIO()
try:
    with redirect_stdout(buf):
        bm.roi_warning(rows, placed, {}, datetime(2026, 12, 20, tzinfo=timezone.utc))
finally:
    tracker_store.load = _s
ok("tracker unreadable: says NOT EVALUATED (never a silent zero)", "NOT EVALUATED" in buf.getvalue()
   and json.load(open(bm.ROI_STATE))["state"].startswith("NOT EVALUATED"))

src = open("board_move.py").read()
rw = src[src.find("def roi_warning(rows"):src.find("def pricing_split(")]
ok("no automatic shutdown: the warning path touches no switch, cap, status or order",
   not any(x in rw for x in ("EXEC_BM1_LIVE", "PAUSED", "row[\"status\"]", "CAP", "write_status", "wake_executor")))
ok("code notes say WARNING, not stop", "stop if ROI" not in src and "30-play ROI stop" not in src
   and "WARNING, not a stop" in src)
ok("the 15-play economic CLV warning is preserved", bm.TRIP_N == 15 and bm.TRIP_CLV == -3.0
   and "Average economic CLV on" in src)
ok("grading runs the ROI warning after the CLV tripwire", src.find("roi_warning(rows, placed, close, now)")
   > src.find("CLV tripwire (economic CLV)"))
ok("the watcher job can read the tracker (secret referenced, never copied)",
   "TRACKER_PASSPHRASE: ${{ secrets.TRACKER_PASSPHRASE }}" in open(".github/workflows/board-move.yml").read())
ok("the ROI state file is published with the other BM1 files", "TRIP, ROI_STATE)" in src)

print(f"\n{len(OK)} passed, {len(BAD)} failed")
sys.exit(1 if BAD else 0)
