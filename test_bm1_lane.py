"""BM1 bot lane (Peter, Dec 6 2026): Board + Move triggers bet at Pinnacle fair or better on the bot's books, the
remainder resting on Novig; with the bot switch on, no manual alert. OFFLINE - no network, no orders."""
import json
import os
import sys
import tempfile
from datetime import datetime, timedelta, timezone

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
import executor as ex
import board_move as bm

OK, BAD = [], []


def ok(name, cond, got=""):
    (OK if cond else BAD).append(name)
    print(("PASS  " if cond else "FAIL  ") + name + ("" if cond else f"   got: {got}"))


SRC = open("executor.py", encoding="utf-8").read()
BSRC = open("board_move.py", encoding="utf-8").read()
NOW = datetime(2026, 12, 6, 16, 0, tzinfo=timezone.utc)
FLAG = {"utc": "2026-12-06T15:52:20Z", "league": "NFL", "game": "Cincinnati Bengals @ Cleveland Browns",
        "start_utc": "2026-12-06T18:00:00Z", "market": "total", "side": "UNDER", "line": 40.0,
        "bet": "Under 40 (-115)", "hr_dec": 1.87, "hr_price": -115, "fair_dec": 1.9019, "fair_price": -111,
        "status": "to_bot", "gd": ["b447", "total", "UNDER"]}
ML = dict(FLAG, game="Colorado Avalanche @ New York Rangers", league="NHL", market="moneyline",
          side="New York Rangers", line=None, fair_price=105, gd=["h1", "moneyline", "New York Rangers"])

# 1 the bet is written at the FAIR price, so the shared price gate takes nothing worse
ok("total bet at fair", ex.bm1_bet(FLAG) == "Under 40 (-111)", ex.bm1_bet(FLAG))
ok("moneyline bet at fair", ex.bm1_bet(ML) == "New York Rangers ML (+105)", ex.bm1_bet(ML))
ok("a side that is neither team is never guessed", ex.bm1_bet(dict(ML, side="Boston Bruins")) is None)
ok("no fair price -> no bet", ex.bm1_bet(dict(FLAG, fair_price=None)) is None)

# 2 which flags are priced
sel = lambda rows, live, now=NOW: ex.bm1_select(rows, now, live=live)[0]
ok("switch on: a handed-off flag is priced", len(sel([FLAG], True)) == 1)
ok("switch on: a pushed (manual) flag is NOT the bot's", sel([dict(FLAG, status="pushed")], True) == [])
ok("switch off: pushed and below-fair flags are priced dry", len(sel([dict(FLAG, status="pushed"),
                                                                      dict(FLAG, status="below_fair")], False)) == 2)
for st in ("held_same_side", "held_other_side", "holds_unreadable", "cap", "switch_off"):
    ok(f"never priced: {st}", sel([dict(FLAG, status=st)], True) == [] and sel([dict(FLAG, status=st)], False) == [])
ok("a stale flag (16 min) is not priced", sel([FLAG], True, NOW + timedelta(minutes=9)) == [])
ok("a started game is not priced", sel([FLAG], True, datetime(2026, 12, 6, 18, 1, tzinfo=timezone.utc)) == [])

# 3 the play dict the shared path receives
tmp = tempfile.NamedTemporaryFile("w", suffix=".jsonl", delete=False)
tmp.write(json.dumps(FLAG) + "\n" + json.dumps(dict(FLAG)) + "\n")
tmp.close()
ex.BM1_FEED = tmp.name
_live = ex.BM1_LIVE
ex.BM1_LIVE = True
_fn = ex.bm1_fair_now
ex.bm1_fair_now = lambda x: (None, "test: Pinnacle not read")   # falls back to the flag's own fair, labelled
plays = ex.bm1_plays(NOW)
ex.BM1_LIVE = _live
ok("one play per game-direction", len(plays) == 1, len(plays))
p = plays[0] if plays else {}
ok("source and key prefix are bm1", p.get("source") == "bm1" and str(p.get("play_key", "")).startswith("bm1|"))
# Dec 7 (Peter, 8:23 AM): the take threshold is the Hard Rock ALERT price, the floor; fair is shown and tracked
ok("the take threshold is the Hard Rock alert price (-115), not fair", (p.get("bm1_entry") or {}).get("price_after_fee") == -115)
ok("the bet text carries the alert price", p.get("bet") == "Under 40 (-115)", p.get("bet"))
ok("both prices ride on the play", p.get("bm1_hr_price") == -115 and p.get("bm1_fair") == -111
   and "not readable now" in str(p.get("bm1_fair_src")), (p.get("bm1_fair"), p.get("bm1_fair_src")))
ok("a bid sits at the better of fair and the alert (-111 here)", ex.bm1_bid_am(p) == -111, ex.bm1_bid_am(p))
ex.bm1_fair_now = lambda x: (-120, 1.8333)
_p2 = ex.bm1_plays(NOW)
ok("fair is read NOW from Pinnacle when it can be", _p2 and _p2[0].get("bm1_fair") == -120
   and "Pinnacle no-vig," in _p2[0].get("bm1_fair_src", ""), _p2[:1])
ok("...and fair moving against us never lowers the floor: the bid stays at the alert -115",
   _p2 and ex.bm1_bid_am(_p2[0]) == -115 and (_p2[0].get("bm1_entry") or {}).get("price_after_fee") == -115)
ex.bm1_fair_now = _fn
# tiers: a fill at or above fair vs one between the alert and fair
ok("tier: a fill at fair is FAIR_OR_BETTER", ex.bm1_tier(ex._am_dec(-111), p) == "FAIR_OR_BETTER")
ok("tier: a fill at -113 (worse than fair -111, better than alert -115) is ALERT_OR_BETTER",
   ex.bm1_tier(ex._am_dec(-113), p) == "ALERT_OR_BETTER")
ok("american/decimal round trip", all(ex._dec_am(ex._am_dec(a)) == a for a in (-115, -111, -105, 100, 105, 240)))
# best available: exact line only, after fees, best price wins
_r = {"books": {"novig": {"status": "ok", "exact_line": True, "best_price_american": -114},
                "prophetx": {"status": "ok", "exact_line": True, "best_price_american": -109},
                "kalshi": {"status": "ok", "exact_line": False, "best_price_american": 120},
                "polymarket_us": {"status": "not checked"}}}
ok("BEST AVAILABLE: the best exact-line after-fee price and its venue", ex.bm1_best(_r) == (-109, "ProphetX"), ex.bm1_best(_r))
_blk = ex.bm1_block(p, _r, "TEST")
ok("every BM1 alert leads with ALERT / FAIR / BEST AVAILABLE / STATUS",
   [x.split(":")[0] for x in _blk] == ["ALERT PRICE", "FAIR PRICE", "BEST AVAILABLE", "STATUS"]
   and "-115" in _blk[0] and "-111" in _blk[1] and "-109 ProphetX" in _blk[2], _blk)
ok("the alert line is the flag's line", (p.get("bm1_entry") or {}).get("point") == 40.0)
ok("derive_key reads it like any total", ex.derive_key(p) == "NFL|Cincinnati Bengals @ Cleveland Browns|total|UNDER",
   ex.derive_key(p))
os.unlink(tmp.name)

# 4 the gate: same fail-closed rules as 12K
_mode = ex._unit_ledger_mode
ex._unit_ledger_mode = lambda: "on"
ex.BM1.update(risk=0.0, keys=set(), known=False)
ok("unknown exposure refuses", ex.bm1_gate(100)[0] is False)
ex.BM1["known"] = True
ok("a first play passes", ex.bm1_gate(100)[0] is True)
ex.BM1["keys"] = {f"k{i}" for i in range(10)}
ok("the 11th play today is refused (10 a day)", ex.bm1_gate(100, "new")[0] is False)
ex.BM1.update(keys=set(), risk=1250.0)
ok("the daily risk limit refuses", ex.bm1_gate(100)[0] is False)
ex.BM1["risk"] = 0.0
ok("zero risk refuses", ex.bm1_gate(0)[0] is False)
ex._unit_ledger_mode = lambda: "shadow"
ok("the shared ledger must be enforced", ex.bm1_gate(100)[0] is False)
ex._unit_ledger_mode = _mode
ex.BM1.update(risk=0.0, keys=set(), known=False)

# 5 wiring in the executor
ok("unit $100 to win", ex.BM1_UNIT == 100.0 and ex.unit_for("bm1") == 100.0)
ok("ON by Peter's ruling (Dec 6 11:50; again Dec 7 7:25 AM 'I want it in') in both workflows",
   "EXEC_BM1_LIVE: ${{ vars.EXEC_BM1_LIVE || 'on' }}" in open(".github/workflows/executor-dry-run.yml").read()
   and "EXEC_BM1_LIVE: ${{ vars.EXEC_BM1_LIVE || 'on' }}" in open(".github/workflows/board-move.yml").read())
ok("the code default is still OFF (a run without the workflow places nothing)",
   'BM1_LIVE = (os.environ.get("EXEC_BM1_LIVE") or "off")' in SRC)
ok("cap 10 and risk 1300 by default", ex.BM1_MAX_PLAYS == 10 and ex.BM1_DAILY_RISK == 1300.0)
ok("exactly ONE dispatch branch", SRC.count('elif p.get("source") == "bm1":') == 1)
i = SRC.index('elif p.get("source") == "bm1":')
br = SRC[i:SRC.index("elif p.get(\"source\") == \"dogs\":", i)]
for need, label in (('p.get("bm1_entry")', "reads its own entry"), ("BM1_LIVE else", "its own switch"),
                    ("manual_hold(lk)", "manual holds"), ("opp_bet(lk, k)", "first side stays"),
                    ("bm1_gate(lr, lk)", "its own gate"), ("live_stake(lc[\"shown\"], BM1_UNIT)", "its own unit"),
                    ('"lane": "bm1"', "labels the lane"), ("trigger_first(r, ent)", "trigger venue first")):
    ok(f"branch: {label}", need in br)
ok("candidates join the shared path", "+ k12plays + bm1plays + l2plays" in SRC)
ok("price floor covers it (alert line or better)", '"ncs", "dogs", "12k", "bm1"):' in SRC)
ok("exposure is read from the ledger", 'row.get("source") == "bm1"' in SRC and 'BM1["known"] = True' in SRC)
ok("LANE_STATE / LANE_NAME / prefix", ex.LANE_STATE.get("bm1") == "BM1" and ex.LANE_NAME.get("bm1") == "BM1"
   and "bm1|" in ex.LANE_PREFIXES)
ok("the resting claim gate knows it", '"12k": k12_gate, "bm1": bm1_gate}' in SRC)
j = SRC.index("def rest_bid(")
rb = SRC[j:SRC.index("\ndef ", j + 10)]
ok("rest: BM1 skips every book but Novig inside the venue loop",
   '_novig_only = (r.get("live") or {}).get("lane") == "bm1"' in rb and 'if _novig_only and b != "novig":' in rb)

# 6 the watcher hand-off
ok("watcher reads the bot switch", 'BOT = (os.environ.get("EXEC_BM1_LIVE")' in BSRC
   and "EXEC_BM1_LIVE: ${{ vars.EXEC_BM1_LIVE || 'on' }}" in open(".github/workflows/board-move.yml").read())
k = BSRC.index("elif BOT:")
ok("bot hand-off comes after the holds and before the manual alert path",
   BSRC.index('row["status"] = "held_other_side"') < k < BSRC.index("elif not LIVE:") < BSRC.index("push(row)\n"))
ok("hand-off status is to_bot and wakes the executor", 'else "to_bot"' in BSRC and "wake_executor()" in BSRC)
rows = [{"status": "pushed", "utc": "2026-12-06T15:00:00Z"}] * 6 + [{"status": "to_bot", "utc": "2026-12-06T15:00:00Z"}] * 4
ok("the 10 a day counts alerts AND bot hand-offs", bm.pushes_today(rows, NOW) == 10)

# 7 Peter, Dec 6 11:56: "alert me no matter what but make it clear when I need to manual play"
sent = []
_push = ex.push
ex.push = lambda title, body, mirror=True: sent.append((title, body)) or True
pm = dict(p, bm1_hr_price=-110, bm1_fair=-111, bm1_hr_playable=True)
ex.bm1_alert(pm, "manual")
# Dec 7 (Peter, MANDATORY TELEGRAM CLARITY): the four headings, and the four price lines on every alert
ok("MANUAL alert: green ACTION REQUIRED heading, says plainly he must place it",
   sent and sent[-1][0].startswith("\U0001F7E2 MANUAL PLAY \u2014 ACTION REQUIRED:")
   and "YOU NEED TO PLACE THIS. The bot is NOT betting it." in sent[-1][1] and "Hard Rock -110" in sent[-1][0], sent[-1:])
ok("...with book, bet, minimum (the alert price) and the $100-to-win size",
   all(x in sent[-1][1] for x in ("BOOK: Hard Rock", "BET: Under 40", "MINIMUM PRICE: -110 (the alert price)",
                                  "SIZE: $110.00 to win $100.00", "NO BET")), sent[-1:])
ok("...and the four price lines", all(x in sent[-1][1] for x in ("ALERT PRICE:", "FAIR PRICE:", "BEST AVAILABLE:", "STATUS:")))
ex.bm1_alert(dict(pm, bm1_hr_price=-115), "none", "Novig does not list line 40")
ok("NO PLAY alert: red DO NOT BET heading, and the reason", sent[-1][0].startswith("\U0001F534 NO PLAY \u2014 DO NOT BET:")
   and "REASON: Novig does not list line 40" in sent[-1][1] and "ALERT PRICE:" in sent[-1][1], sent[-1:])
ex.bm1_alert(pm, "held", "USER STOP is active")
ok("a held play is told too (red, DO NOT BET, with the reason and that it may still change)",
   sent[-1][0].startswith("\U0001F534 NO PLAY \u2014 DO NOT BET:") and "REASON: USER STOP is active" in sent[-1][1]
   and "sends a new alert if that changes" in sent[-1][1], sent[-1:])
ex.push = _push
ok("the bot's own LIVE PLAY alert says nothing to do", '"BOT IS BETTING THIS - nothing for you to do."' in SRC)
ok("the bot's resting alert says nothing to do and names Novig only",
   '"BOT IS BIDDING ON NOVIG - nothing for you to do."' in SRC
   and 'books = tuple(b for b in (books or ()) if b == "novig")' in SRC)
br2 = SRC[SRC.index('elif p.get("source") == "bm1":'):SRC.index('elif p.get("source") == "dogs":')]
# Dec 7 (Peter: "Manual play at alert price"): only Hard Rock qualifies -> manual, whatever Hard Rock is vs fair
ok("manual hand-off: no bot book at the alert price or better -> manual play, no Novig bid, alert once",
   'p.get("bm1_hr_playable")' not in br2 and '"bm1_manual": True' in br2 and 'bm1_once("m", p)' in br2)
ok("manual hand-off needs proof no bot order exists (the order store was read this run), else fail closed",
   'if not BM1.get("known"):' in br2 and "it could double a bot order" in br2)
ok("a play handed to Peter is never bet by the bot later", "bm1_manual_sent(p)" in br2)
ok("a manual hand-off cannot rest (rest_wanted needs the exact no-book reason)",
   '"why": ["BM1: no bot book at the alert price or better - MANUAL PLAY sent to Peter"]' in br2
   and ex.rest_wanted({"play": p, "verdict": "SKIP", "reason": "price: x", "books": {"novig": {}},
                       "live": {"go": False, "lane": "bm1", "bm1_manual": True,
                                "why": ["BM1: no bot book at the alert price or better - MANUAL PLAY sent to Peter"]}}) is False)
ok("NO PLAY is sent once for ANY outcome with nothing placed, bid or handed to Peter (transient refusals retry)",
   'bm1_once("n", p)' in SRC and "_transient" in SRC and '"held:"' in SRC)
# Dec 6 12:39 (Peter: "I didn't get a telegram"): Lane 1's earlier alert on the same game+side hid BM1's hand-off
ok("BM1 is deduped under its OWN key, not the game+side another lane handled",
   ex.handled_keys(p) == {p["play_key"]}, ex.handled_keys(p))
_l1 = {"source": "board", "play_key": "board|X", "sport": "NFL", "game": p["game"], "bet": "Under 40 (-110)"}
ok("...while the other lanes keep the shared game+side key", len(ex.handled_keys(_l1)) == 2)
ok("tokens are per play and per kind", ex.bm1_tok("m", p) != ex.bm1_tok("n", p) and ex.bm1_tok("m", p).startswith("xbm1m"))

# 8 Peter, Dec 6 12:23: the Bengals case (Hard Rock -115 vs fair -111) must not be missed. Dec 7 (Peter, "Manual play
# at alert price"): with no bot book at -115 or better, ONLY Hard Rock qualifies, so it is HIS manual play at -115 - the
# Dec 6 auto-bid at fair is superseded. A bid still happens where the rules make it a bid (a trigger under 40 minutes,
# a partial take's remainder, a re-post round), and it sits at the better of fair and the alert.
import px_live
_pl = px_live.LIVE
px_live.LIVE = True
bp = dict(p, bm1_hr_price=-115, bm1_fair=-111, bm1_hr_playable=False)
rb = {"play": bp, "verdict": "SKIP", "reason": "price: best -116 worse than the alert -115", "books": {"novig": {}},
      "live": {"go": False, "lane": "bm1", "why": ["price: best -116 worse than the alert -115"]}}
ok("Bengals case: the exact no-book reason the manual branch keys on (no bot book at the alert price)",
   rb["live"]["why"] == [rb["reason"]] and str(rb["reason"]).startswith("price:"))
ok("...and the manual branch no longer requires Hard Rock at fair", 'p.get("bm1_hr_playable") and' not in br2)
ok("a BM1 bid, where the rules make one, sits at fair -111 here (better than the -115 alert)",
   ex.bm1_bid_am(dict(bp, bm1_fair_dec=ex._am_dec(-111), bm1_alert_dec=ex._am_dec(-115))) == -111)
ok("...sized $111 to win $100 at -111", ex.live_stake(-111, ex.BM1_UNIT) == (111.0, 100.0))
px_live.LIVE = _pl

# 9 Dec 7 (Peter, MANDATORY TELEGRAM CLARITY): the bot's own BM1 messages carry the heading and the four lines
_p9 = dict(p, bm1_fair_dec=ex._am_dec(-111), bm1_alert_dec=ex._am_dec(-115))
_r9 = {"play": _p9, "books": _r["books"], "live": {"lane": "bm1", "book": "prophetx", "am": -109, "risk": 109.0,
                                                   "to_win": 100.0, "line": 40.0}, "entry": {"price_after_fee": -115}}
_n = ex.lane_note(_r9, "FILLED", {"filled_stake": 109.0, "avg_price": -109, "asked_stake": 109.0, "order_id": "X1"},
                  "prophetx", -109)
ok("FILLED note: robot heading first, fill price, amount and FAIR_OR_BETTER tier",
   _n.splitlines()[0].startswith("\U0001F916 BOT FILLED \u2014 DO NOT BET") and "ALERT PRICE:" in _n
   and "BEST AVAILABLE: -109 ProphetX" in _n and "(FAIR_OR_BETTER)" in _n and "fill: FULL $109.00" in _n, _n)
_n2 = ex.lane_note(_r9, "ORDER REFUSED", {"asked_stake": 109.0}, "prophetx", -109)
ok("a refused BM1 order note is NO PLAY - DO NOT BET", _n2.splitlines()[0].startswith("\U0001F534 NO PLAY"), _n2)
_sent9 = []
_tgp = ex.tg_push
ex.tg_push = lambda t, b: _sent9.append((t, b)) or (True, True)
ex.PRE_ALERTED.discard(ex.derive_key(_p9))
from datetime import datetime as _dt, timezone as _tz
ex.rest_pre_alert(dict(_r9, live=dict(_r9["live"], lane="bm1")), 111.0, _dt(2026, 12, 6, 16, 10, tzinfo=_tz.utc), ("novig",))
ex.tg_push = _tgp
ok("a BM1 bid: yellow BOT ORDER WORKING heading, Novig, at fair -111 (never below the -115 alert)",
   _sent9 and _sent9[-1][0].startswith("\U0001F7E1 BOT ORDER WORKING \u2014 DO NOT BET")
   and "STATUS: BID WORKING - Novig at -111" in _sent9[-1][1] and "ALERT PRICE: Under 40 -115" in _sent9[-1][1], _sent9[-1:])

print(f"\n{len(OK)} passed, {len(BAD)} failed")
sys.exit(1 if BAD else 0)
