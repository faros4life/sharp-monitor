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
plays = ex.bm1_plays(NOW)
ex.BM1_LIVE = _live
ok("one play per game-direction", len(plays) == 1, len(plays))
p = plays[0] if plays else {}
ok("source and key prefix are bm1", p.get("source") == "bm1" and str(p.get("play_key", "")).startswith("bm1|"))
ok("the alert number is Pinnacle's fair", (p.get("bm1_entry") or {}).get("price_after_fee") == -111)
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
                    ("MANUAL_HELD", "manual holds"), ("opp_bet(lk, k)", "first side stays"),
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
ok("MANUAL alert says plainly he must place it", sent and sent[-1][0].startswith("[BM1] MANUAL PLAY - YOU BET IT:")
   and "YOU NEED TO PLACE THIS. The bot is NOT betting it." in sent[-1][1] and "Hard Rock -110" in sent[-1][0], sent[-1:])
ok("...with the minimum and the walk-away rule", "minimum -111 (Pinnacle fair)" in sent[-1][1]
   and "walk away" in sent[-1][1])
ex.bm1_alert(dict(pm, bm1_hr_price=-115), "none", "Novig does not list line 40")
ok("NO PLAY alert says nothing to do, and why", sent[-1][0].startswith("[BM1] NO PLAY - nothing for you to do:")
   and "Why: Novig does not list line 40." in sent[-1][1], sent[-1:])
ex.push = _push
ok("the bot's own LIVE PLAY alert says nothing to do", '"BOT IS BETTING THIS - nothing for you to do."' in SRC)
ok("the bot's resting alert says nothing to do and names Novig only",
   '"BOT IS BIDDING ON NOVIG AT FAIR - nothing for you to do."' in SRC
   and 'books = tuple(b for b in (books or ()) if b == "novig")' in SRC)
br2 = SRC[SRC.index('elif p.get("source") == "bm1":'):SRC.index('elif p.get("source") == "dogs":')]
ok("manual hand-off: no bot book at fair AND Hard Rock at fair -> no Novig bid, alert once",
   'p.get("bm1_hr_playable")' in br2 and '"bm1_manual": True' in br2 and 'bm1_once("m", p)' in br2)
ok("a play handed to Peter is never bet by the bot later", "bm1_manual_sent(p)" in br2)
ok("a manual hand-off cannot rest (rest_wanted needs the exact no-book reason)",
   '"why": ["BM1: no bot book at fair, Hard Rock is - MANUAL PLAY sent to Peter"]' in br2)
ok("NO PLAY is sent once for ANY outcome with nothing placed, bid or handed to Peter (transient refusals retry)",
   'bm1_once("n", p)' in SRC and "_transient" in SRC and '"held:"' in SRC)
# Dec 6 12:39 (Peter: "I didn't get a telegram"): Lane 1's earlier alert on the same game+side hid BM1's hand-off
ok("BM1 is deduped under its OWN key, not the game+side another lane handled",
   ex.handled_keys(p) == {p["play_key"]}, ex.handled_keys(p))
_l1 = {"source": "board", "play_key": "board|X", "sport": "NFL", "game": p["game"], "bet": "Under 40 (-110)"}
ok("...while the other lanes keep the shared game+side key", len(ex.handled_keys(_l1)) == 2)
ok("tokens are per play and per kind", ex.bm1_tok("m", p) != ex.bm1_tok("n", p) and ex.bm1_tok("m", p).startswith("xbm1m"))

# 8 Peter, Dec 6 12:23: a close one like today's Bengals (Hard Rock -115 vs fair -111) must auto-bid, not be missed
import px_live
_pl = px_live.LIVE
px_live.LIVE = True
bp = dict(p, bm1_hr_price=-115, bm1_fair=-111, bm1_hr_playable=False)
rb = {"play": bp, "verdict": "SKIP", "reason": "price: best -115 worse than the alert -111", "books": {"novig": {}},
      "live": {"go": False, "lane": "bm1", "why": ["price: best -115 worse than the alert -111"]}}
ok("Bengals case: no bot book at fair -> the bot rests a Novig bid at fair", ex.rest_wanted(rb) is True)
ok("...and it is not a manual play (Hard Rock is below fair)", bp["bm1_hr_playable"] is False)
ok("...sized $111 to win $100 at -111", ex.live_stake(-111, ex.BM1_UNIT) == (111.0, 100.0))
px_live.LIVE = _pl

print(f"\n{len(OK)} passed, {len(BAD)} failed")
sys.exit(1 if BAD else 0)
