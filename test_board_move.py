"""BM1 board+move pilot (Dec 6): trigger, guards and keys. OFFLINE - no network, no pushes."""
import os
import sys
from datetime import datetime, timedelta, timezone

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
import board_move as bm

OK, BAD = [], []


def ck(name, got, want):
    (OK if got == want else BAD).append(name)
    print(("  PASS " if got == want else "  FAIL ") + f"{name}: got {got!r} want {want!r}")


T = datetime(2026, 12, 6, 18, 0, tzinfo=timezone.utc)
EV = {"id": "e1", "home_team": "Detroit Pistons", "away_team": "Boston Celtics",
      "commence_time": "2026-12-07T00:30:00Z"}
NHL = {"id": "h1", "home_team": "New York Rangers", "away_team": "Colorado Avalanche",
       "commence_time": "2026-12-07T00:00:00Z"}


def dec_for(p):          # a two-way price pair with no vig that gives p% to side A
    return 100 / p, 100 / (100 - p)


def tot(book_p, line=221.5):
    o, u = dec_for(book_p)
    return {("total", line): {"p": book_p, "Over": o, "Under": u}}


def board(side="OVER", ago_h=3, market="total", game="Boston vs Detroit: Total Points", lg="NBA"):
    return {"league": lg, "market": market, "side": side, "game": game, "start_utc": "2026-12-07T00:30:00Z",
            "alerted_utc": bm.iso(T - timedelta(hours=ago_h)), "book": "kalshi"}


HIST = {("total", 221.5): [(T - timedelta(minutes=m), 50.0) for m in (25, 15, 5)]}

# 1 no-vig and odds
ck("novig even", round(bm.novig(1.909, 1.909), 2), 50.0)
ck("novig refuses a one-sided quote", bm.novig(1.9, None), None)
ck("american -110", bm.am(1.909), -110)
ck("american +130", bm.am(2.30), 130)

# 2 parsing: featured + alternate totals, h2h
ev = dict(EV, bookmakers=[{"key": "pinnacle", "markets": [
    {"key": "totals", "outcomes": [{"name": "Over", "price": 1.95, "point": 221.5},
                                   {"name": "Under", "price": 1.95, "point": 221.5}]},
    {"key": "alternate_totals", "outcomes": [{"name": "Over", "price": 2.2, "point": 223.5},
                                             {"name": "Under", "price": 1.7, "point": 223.5}]}]}])
pe = bm.parse_event(ev)
ck("parse: featured and alternate lines", sorted(k[1] for k in pe["pinnacle"]), [221.5, 223.5])
evh = dict(NHL, bookmakers=[{"key": "hardrockbet", "markets": [{"key": "h2h", "outcomes": [
    {"name": "New York Rangers", "price": 1.8}, {"name": "Colorado Avalanche", "price": 2.05}]}]}])
ck("parse: moneyline keyed to home", round(bm.parse_event(evh)["hardrockbet"][("moneyline",)]["p"], 1), 53.2)

# 3 the move: from the 30-minute low/high, the current snapshot excluded from the window
ck("move up 2 pts", bm.detect(HIST[("total", 221.5)], T, 52.0)[:2], (1, 50.0))
ck("move down 2 pts", bm.detect(HIST[("total", 221.5)], T, 48.0)[:2], (-1, 50.0))
ck("1.4 pts is no move", bm.detect(HIST[("total", 221.5)], T, 51.4), None)
ck("older than 30 minutes is outside the window",
   bm.detect([(T - timedelta(minutes=31), 50.0)], T, 52.0), None)

# 4 the full trigger
snap = {"pinnacle": tot(52.0), "hardrockbet": tot(49.0)}
got = bm.check(EV, "NBA", snap, HIST, [board()], T, set())
ck("Board OVER + Pinnacle up 2 + HR 3 behind -> one OVER play", [(g[1], g[2]["bet"]) for g in got],
   [("OVER", "Over 221.5 (+104)")])
ck("row carries game-direction and behind", (got[0][2]["gd"], got[0][2]["behind_pts"]), (["e1", "total", "OVER"], 3.0))
ck("Board on the OTHER side -> nothing", bm.check(EV, "NBA", snap, HIST, [board("UNDER")], T, set()), [])
ck("Board older than 24 h -> nothing", bm.check(EV, "NBA", snap, HIST, [board(ago_h=25)], T, set()), [])
ck("Board alert AFTER now -> nothing", bm.check(EV, "NBA", snap, HIST, [board(ago_h=-1)], T, set()), [])
ck("Hard Rock only 1 pt behind -> nothing",
   bm.check(EV, "NBA", {"pinnacle": tot(52.0), "hardrockbet": tot(51.0)}, HIST, [board()], T, set()), [])
ck("Hard Rock not on that line -> nothing",
   bm.check(EV, "NBA", {"pinnacle": tot(52.0), "hardrockbet": tot(49.0, 222.5)}, HIST, [board()], T, set()), [])
ck("already played this game-direction -> nothing",
   bm.check(EV, "NBA", snap, HIST, [board()], T, {("e1", "total", "OVER")}), [])
# 4b Dec 17: passive paper - Board + Pinnacle move met, ONLY the Hard Rock lag failed -> a paper row, never a play
near = []
ck("HR 1 pt behind: no play", bm.check(EV, "NBA", {"pinnacle": tot(52.0), "hardrockbet": tot(51.0)}, HIST, [dict(board(), price_american=-105)], T, set(), near), [])
ck("...but one no-HR-lag paper row", [(n["status"], n["side"], n["hr_lag_pts"], n["line"]) for n in near],
   [("paper_no_hr_lag", "OVER", 1.0, 221.5)])
ck("...with fair, Hard Rock price and the Board venue's after-fee price", all(near[0].get(k) is not None for k in
   ("fair_dec", "hr_dec", "pin_p", "board_net_dec", "board_utc")), True)
near2 = []
bm.check(EV, "NBA", {"pinnacle": tot(52.0), "hardrockbet": tot(49.0, 222.5)}, HIST, [board()], T, set(), near2)
ck("Hard Rock not on the line: paper row with lag unknown", [(n["hr_lag_pts"], n["hr_dec"]) for n in near2], [(None, None)])
near3 = []
bm.check(EV, "NBA", snap, HIST, [board()], T, set(), near3)
ck("a real BM1 trigger is never also a paper row", near3, [])
near4 = []
bm.check(EV, "NBA", {"pinnacle": tot(52.0), "hardrockbet": tot(51.0)}, HIST, [board("UNDER")], T, set(), near4)
ck("no Board money: no paper row", near4, [])
near5 = []
bm.check(EV, "NBA", {"pinnacle": tot(52.0), "hardrockbet": tot(51.0)}, HIST, [board()], T, set(), near5, {("e1", "total", "OVER")})
ck("already logged game-direction: no second paper row", near5, [])
late = dict(EV, commence_time=bm.iso(T - timedelta(minutes=1)))
ck("after the start -> nothing (pre-game only)", bm.check(late, "NBA", snap, HIST, [board()], T, set()), [])
ck("a different game's board alert does not count",
   bm.check(EV, "NBA", snap, HIST, [board(game="Lakers vs Suns: Total Points")], T, set()), [])

# 5 NHL moneyline yes, NBA moneyline no (frozen markets)
o1, o2 = dec_for(56.0)
hist_ml = {("moneyline",): [(T - timedelta(minutes=10), 54.0)]}
snap_ml = {"pinnacle": {("moneyline",): {"p": 56.0, "home": o1, "away": o2}},
           "hardrockbet": {("moneyline",): {"p": 53.0, "home": 100 / 53, "away": 100 / 47}}}
b_ml = board("Rangers", market="moneyline", game="Colorado Avalanche @ New York Rangers", lg="NHL")
b_ml["start_utc"] = NHL["commence_time"]
g_ml = bm.check(NHL, "NHL", snap_ml, hist_ml, [b_ml], T, set())
ck("NHL moneyline: Board on the home team + Pinnacle up + HR behind", [g[2]["bet"] for g in g_ml],
   ["New York Rangers ML (-113)"])
nba_ev = dict(EV, id="e2")
ck("NBA moneyline is not a BM1 market",
   bm.check(nba_ev, "NBA", snap_ml, hist_ml, [dict(b_ml, league="NBA", game="Boston @ Detroit", side="Detroit")], T,
            set()), [])

# 6 duplicate-exposure guard keyed like executor.derive_key
row = got[0][2]
ck("guard: same side held", bm.hold_status(row, {"NBA|Boston Celtics @ Detroit Pistons|total|OVER": "duplicate"}),
   "same")
ck("guard: other side held", bm.hold_status(row, {"NBA|Boston Celtics @ Detroit Pistons|total|UNDER": "duplicate",
                                                  "NBA|Boston Celtics @ Detroit Pistons|total|OVER": "conflict"}),
   "other")
ck("guard: nothing held", bm.hold_status(row, {}), None)
try:
    import executor as ex
    held = {}
    ex._apply_manual({"sport": "NBA", "game": "Boston Celtics @ Detroit Pistons", "bet": "Over 220.5 (-110)",
                      "book": "Hard Rock"}, held)
    ck("guard keys match the executor's own manual-hold keys", bm.hold_status(row, held), "same")
    held = {}
    ex._apply_manual({"sport": "NHL", "game": "Colorado Avalanche @ New York Rangers",
                      "bet": "Colorado Avalanche ML (+120)", "book": "Hard Rock"}, held)
    ck("guard: NHL moneyline on the other team is 'other'", bm.hold_status(g_ml[0][2], held), "other")
except ImportError as e:
    ck(f"executor importable for the key check ({e})", False, True)

# 7 daily cap counts pushed rows on the ET day only
rows = [{"status": "pushed", "utc": bm.iso(T)}] * 10 + [{"status": "switch_off", "utc": bm.iso(T)}]
ck("cap: 10 pushed today", bm.pushes_today(rows, T), 10)
ck("cap: yesterday's pushes do not count", bm.pushes_today([{"status": "pushed", "utc": bm.iso(T - timedelta(days=1))}], T), 0)

# 8 Dec 6 adds: fair price, CLV, tripwire, to-win scoring
fr = got[0][2]
ck("fair: row carries Pinnacle's fair for the side", (fr["fair_price"], round(fr["fair_dec"], 3)),
   (bm.am(100 / fr["pin_p"]), round(100 / fr["pin_p"], 3)))
ck("side_p: Under takes 100 - P(Over)", bm.side_p(52.0, ("total", 44.5), "UNDER", "x"), 48.0)
ck("side_p: away ML takes 100 - P(home)", bm.side_p(60.0, ("moneyline",), "Boston Celtics", "Detroit Pistons"), 40.0)
ck("clv: 1.98 vs close 50.74% = +0.47%", round(bm.clv(1.98, 50.74), 2), 0.47)
ck("clv: missing close is unknown, not zero", bm.clv(1.98, None), None)
ck("tripwire: 14 priced plays never fire", bm.tripwire([-9.0] * 14)[0], False)
ck("tripwire: 15 at -3.5% fire", bm.tripwire([-3.5] * 15)[0], True)
ck("tripwire: 15 at -2.9% hold", bm.tripwire([-2.9] * 15)[0], False)
ck("tripwire: unknown closes don't count toward 15", bm.tripwire([-5.0] * 14 + [None] * 5)[0], False)
txt, worse = bm.fair_line({"fair_price": -103, "fair_dec": 1.9709, "hr_dec": 2.0})
ck("fair line text + Hard Rock better than fair", (txt, worse), ("-103 (1.97x)", False))
ck("Hard Rock worse than fair is flagged", bm.fair_line({"fair_price": -103, "fair_dec": 1.9709, "hr_dec": 1.952})[1], True)
ck("score: to-win units, W at 2.0 and L at 2.0 = 0 net", bm.score([(2.0, "W"), (2.0, "L")]).split(" ROI")[0],
   "graded 2 1-1-0 net +0.00u on 2.00u risked")
ck("score: a loss at -200 risks 2u", bm.score([(1.5, "L")]).split(" ROI")[0], "graded 1 0-1-0 net -2.00u on 2.00u risked")
ck("score: ungraded plays left out", bm.score([(1.9, None)]), "graded 0")

# 9 Peter's gate (Dec 6 11:26): push only when Hard Rock is at fair or better
ck("gate: Hard Rock -115 vs fair -111 is NOT pushed", bm.playable({"hr_dec": 1.8696, "fair_dec": 1.9019}), False)
ck("gate: Hard Rock +100 vs fair -103 is pushed", bm.playable({"hr_dec": 2.0, "fair_dec": 1.9747}), True)
ck("gate: exactly fair is pushed", bm.playable({"hr_dec": 1.95, "fair_dec": 1.95}), True)
ck("gate: no fair on the row is not pushed", bm.playable({"hr_dec": 2.0}), False)
src = open("board_move.py").read()
ck("gate: run() records below_fair before the cap and the push",
   src.index('row["status"] = "below_fair"') < src.rindex('row["status"] = "cap"') < src.index("push(row)\n"), True)
# (Dec 6: the bot hand-off has its own cap line earlier in run(); the manual path's cap is the LAST one)
u = {"market": "total", "side": "UNDER", "game": "A @ B"}
ck("an Under shows the Under's own % (100 - P(Over))", round(bm.side_pct(u, 47.42), 2), 52.58)
ck("an away ML shows the away team's %", bm.side_pct({"market": "moneyline", "side": "A", "game": "A @ B"}, 60.0), 40.0)

# 10 Dec 6: MMA minute capture (research only)
src = open("board_move.py").read()
ck("MMA: one call a minute for all events, Pinnacle + Hard Rock, fight winner", all(x in src for x in (
    'odds_get(f"/sports/{MMA_KEY}/odds", {"bookmakers": f"pinnacle,{HR}", "markets": "h2h"',
    'sm.archive_snapshot(f"bm1_{MMA_KEY}", iso(now), dm or [])')), True)
ck("Dec 9: BM1 asks the feed for Hard Rock as 'hardrockbet' (the key that returns prices)", bm.HR, "hardrockbet")
ck("Dec 9: the status file carries the last window's both-books line count (an empty Hard Rock feed is visible)",
   '"last_5min": dict(LAST_WIN)' in src and "lines_both_books=seen[\"shared_lines\"]" in src, True)
ck("MMA: on by default, BM_MMA=off turns it off", bm.MMA_CAPTURE and bm.MMA_KEY == "mma_mixed_martial_arts", True)
ck("MMA: a capture error never stops the watcher", "mma[\"errors\"] += 1" in src, True)

# 11 Dec 6: the bot's BM1 fills count toward the 30-play review
fr = {"league": "NFL", "game": "Houston Texans @ Pittsburgh Steelers", "market": "total", "side": "UNDER", "line": 38.5,
      "bet": "Under 38.5 (-154)", "gd": ["e9", "total", "UNDER"], "fair_dec": 1.7051}
ok_take = {"source": "bm1", "key": "NFL|Houston Texans @ Pittsburgh Steelers|total|UNDER", "decided_utc": "2026-12-07T01:11:30Z",
           "live_order": {"status": "placed", "filled_stake": 100.0, "book": "novig"}, "live_px_price_after_fee": -140}
ok_rest = dict(ok_take, live_order=None, live_rest={"status": "placed", "filled_stake": 50.0, "book": "novig"},
               alert_price_after_fee=-142, live_px_price_after_fee=None)
unfilled = dict(ok_take, live_order={"status": "placed", "filled_stake": 0, "book": "novig"})
other = dict(ok_take, source="12k")
bp = bm.bot_placements([ok_take], [fr])
ck("bot take: placed at its after-fee fill price", (len(bp), round(bp[0]["net_dec"], 4), bp[0]["source"]),
   (1, round(1 + 100 / 140, 4), "bot"))
ck("bot take at -140 vs fair -142 is qualifying", bp[0]["qualifying"], True)
ck("filled Novig bid: placed at the alert number (fair)", round(bm.bot_placements([ok_rest], [fr])[0]["net_dec"], 4),
   round(1 + 100 / 142, 4))
ck("an unfilled order is not a placed play", bm.bot_placements([unfilled], [fr]), [])
# Dec 10: a Novig TAKE filled at the home PC - the fill is only in the fills store, under the order's client id
nv_take = dict(ok_take, live_order={"status": "placed", "order_id": "cid-77", "filled_stake": None, "book": "novig"})
ck("Novig take filled per the fills store (client id) counts as placed",
   len(bm.bot_placements([nv_take], [fr], {"v1": {"client_id": "cid-77", "state": "FILLED"}})), 1)
ck("...and an unfilled one (no fill record) still does not",
   bm.bot_placements([nv_take], [fr], {"v1": {"client_id": "cid-77", "state": "CANCELLED"}}), [])
# Dec 7 (Peter): fill tiers - FAIR OR BETTER apart from BELOW FAIR BUT ALERT OR BETTER
ck("tier from the flag's fair on an older row: -140 vs fair -142 is FAIR_OR_BETTER", bp[0]["tier"], "FAIR_OR_BETTER")
ck("tier against the fair the bot decided on: -140 vs fair -135 is ALERT_OR_BETTER",
   bm.bot_placements([dict(ok_take, bm1_fair=-135)], [fr])[0]["tier"], "ALERT_OR_BETTER")
ck("the executor's own tier wins when recorded", bm.bot_placements([dict(ok_take, bm1_tier="ALERT_OR_BETTER")], [fr])[0]["tier"],
   "ALERT_OR_BETTER")
ck("a filled bid is placed at the bid it rested at (max of fair and alert)",
   round(bm.bot_placements([dict(ok_rest, bm1_bid=-138)], [fr])[0]["net_dec"], 4), round(1 + 100 / 138, 4))
import io as _io, contextlib as _cx
_rows = [dict(fr, utc="2026-12-07T00:00:00Z", status="to_bot", hr_dec=1.70, gd=["e9", "total", "UNDER"]),
         dict(fr, utc="2026-12-07T01:00:00Z", status="to_bot", hr_dec=1.95, gd=["e8", "total", "OVER"]),
         dict(fr, utc="2026-12-07T02:00:00Z", status="held_same_side", hr_dec=1.95, gd=["e7", "total", "OVER"])]
_placed = {"e9|total|UNDER": {"source": "bot", "tier": "FAIR_OR_BETTER", "net_dec": 1.714}}
_buf = _io.StringIO()
with _cx.redirect_stdout(_buf):
    bm.pricing_split(_rows, _placed, {"e9|total|UNDER": "W", "e8|total|OVER": "L"},
                     {"e9|total|UNDER": {"p_side": 60.0}, "e8|total|OVER": {"p_side": 50.0}})
_o = _buf.getvalue()
ck("pricing split: the four groups and the missed signals are printed",
   all(x in _o for x in ("BOT FILLS - FAIR OR BETTER: 1 plays", "BOT FILLS - BELOW FAIR, ALERT OR BETTER: 0 plays",
                         "MANUAL HARD ROCK PLAYS: 0 plays", "EVERY VALID SIGNAL at its alert price (filled or not): 2 plays",
                         "SIGNALS NOT PLAYED (missed) at the alert price: 1 plays")), True)
ck("pricing split: economic CLV, market CLV, beat-close % and both halves",
   all(x in _o for x in ("economic CLV +2.84%", "market-movement CLV +2.31%", "beat close 100%", "first half", "second half")), True)
ck("another lane's order is ignored", bm.bot_placements([other], [fr]), [])
ck("flag key matches the executor's derive_key", bm.flag_key(fr), "NFL|Houston Texans @ Pittsburgh Steelers|total|UNDER")
ck("grade() merges bot placements first", "merge_bot_placements(rows)" in open("board_move.py").read(), True)
nv_rest = dict(ok_take, live_order=None, live_rest={"status": "placed", "filled_stake": None, "book": "novig",
                                                     "order_id": "CID9"}, alert_price_after_fee=-142)
ck("a Novig bid with no fill on its row and none in the fills store is not placed", bm.bot_placements([nv_rest], [fr], {}), [])
ck("a Novig bid the fills store reads FILLED (by client id) is placed at fair",
   round(bm.bot_placements([nv_rest], [fr], {"V9": {"client_id": "CID9", "state": "FILLED"}})[0]["net_dec"], 4),
   round(1 + 100 / 142, 4))
ck("... and a NO_FILL there is not", bm.bot_placements([nv_rest], [fr], {"V9": {"client_id": "CID9", "state": "NO_FILL"}}), [])

# Dec 7: a running watcher laid its start-of-run placed log over main and deleted Peter's manual plays (twice)
import tempfile
_d = tempfile.mkdtemp()
_f = os.path.join(_d, "placed.jsonl")
open(_f, "w").write('{"a": 1}\n{"m": 2}\n')                    # upstream: play 1 + a manual play added mid-run
ck("placed log: a stale copy does not delete upstream's manual play", bm.merge_lines(_f, '{"a": 1}\n'), '{"a": 1}\n{"m": 2}\n')
ck("placed log: the watcher's own new line is kept after upstream's",
   bm.merge_lines(_f, '{"a": 1}\n{"b": 3}\n'), '{"a": 1}\n{"m": 2}\n{"b": 3}\n')
ck("placed log: no file upstream -> ours as is", bm.merge_lines(os.path.join(_d, "none"), '{"a": 1}\n'), '{"a": 1}\n')
ck("git_sync merges the placed log instead of overwriting it", "txt = merge_lines(f, txt)" in open("board_move.py").read(), True)

# 12 Dec 7 (Peter: "BM1 I WANT TO SEE THE ALERT NO MATTER WHAT"): every flag reaches the phone from the watcher
import types as _ty
_sent = []
_sv_sm = sys.modules.get("sharp_monitor")
sys.modules["sharp_monitor"] = _ty.SimpleNamespace(
    notify=lambda t, b, headline=None, extra_tags=None, live=None: _sent.append((t, headline, b, live)))
_r = {"utc": "2026-12-06T15:52:20Z", "league": "NFL", "game": "Cincinnati Bengals @ Cleveland Browns",
      "start_utc": "2026-12-06T18:00:00Z", "market": "total", "side": "UNDER", "line": 40.0, "bet": "Under 40 (-115)",
      "hr_dec": 1.87, "hr_price": -115, "fair_dec": 1.9019, "fair_price": -111, "pin_p_open": 50.0, "pin_p": 53.0,
      "hr_p": 51.0, "behind_pts": 2.0}
try:
    for _st in ("to_bot", "held_same_side", "held_other_side", "holds_unreadable", "cap", "below_fair"):
        _sent.clear()
        bm.push(_r, _st)
        if bm.NOTE[_st][0] == "none":   # Dec 13 (Peter): NO PLAY asks nothing of him - logged, not pushed
            ck(f"{_st}: NO PLAY is not pushed", len(_sent), 0)
            continue
        ck(f"{_st}: one phone alert, live, headline names the game and leads with the status heading",
           (len(_sent), _sent[0][3], _r["game"] in _sent[0][1], _sent[0][1].startswith(bm.HEAD[bm.NOTE[_st][0]])),
           (1, True, True, True))
        ck(f"{_st}: ALERT / FAIR / BEST AVAILABLE / STATUS lines",
           all(x in _sent[0][2] for x in ("ALERT PRICE: Under 40 -115 (Hard Rock", "FAIR PRICE: -111 (Pinnacle no-vig",
                                         "BEST AVAILABLE: Hard Rock -115", "STATUS: ")), True)
    ck("to_bot is BOT ORDER WORKING - DO NOT BET (the bot's own alert follows)", bm.NOTE["to_bot"][0], "working")
    ck("held / cap / unreadable / below fair are NO PLAY - DO NOT BET",
       {bm.NOTE[k][0] for k in ("held_same_side", "held_other_side", "holds_unreadable", "cap", "below_fair")}, {"none"})
    _sent.clear(); bm.push(_r)
    # Dec 7 (Peter): the bot-off manual push leads with the green heading and the alert price is the minimum
    ck("the manual push (bot off) is MANUAL PLAY - ACTION REQUIRED", _sent[0][0].startswith(bm.HEAD["manual"]), True)
    ck("...with book, exact line, minimum = the alert price, and the size",
       all(x in _sent[0][2] for x in ("BOOK: Hard Rock", "BET: Under 40 - line 40", "MINIMUM PRICE: -115 (the alert price)",
                                     "SIZE: target $100 net profit after fees", "ALERT PRICE:", "FAIR PRICE:")), True)
finally:
    if _sv_sm is not None:
        sys.modules["sharp_monitor"] = _sv_sm
    else:
        sys.modules.pop("sharp_monitor", None)
_src = open("board_move.py").read()
ck("run(): every NOTE status is pushed before the row is written (BM_LIVE on)",
   _src.index('if LIVE and row["status"] in NOTE:') < _src.index('append_row(row)\n                print(f"  {LANE} flag:'), True)
ck("a flag handed to the bot also alerts", "to_bot" in bm.NOTE, True)

print(f"{len(OK)} passed, {len(BAD)} failed")
sys.exit(1 if BAD else 0)
