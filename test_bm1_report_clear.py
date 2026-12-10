"""Dec 10 (Peter, on the Nashville -270 BM1 fill whose Telegram read "not on file" three times: "MAKE TELEGRAM CLEAR").
The run's ledger row reaches the registry after the fill, so the header falls back to the BM1 trigger (Hard Rock's
price, Pinnacle fair at the trigger) and the bot's order price from the journal row, each labelled. OFFLINE."""
import os
import sys

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
import executor as ex

OK, BAD = [], []


def ok(name, cond, got=""):
    (OK if cond else BAD).append(name)
    print(("PASS  " if cond else "FAIL  ") + name + ("" if cond else f"   got: {got}"))


BASE = "NHL|Nashville Predators @ Vancouver Canucks|side|Nashville Predators"
X = {"label": "NHL Nashville Predators @ Vancouver Canucks | Nashville Predators ML -270", "avg_price": "0.73"}
FLAG = {"utc": "2026-12-10T14:21:26Z", "league": "NHL", "game": "Nashville Predators @ Vancouver Canucks",
        "market": "moneyline", "side": "Nashville Predators", "line": None, "hr_price": -303, "fair_price": -263,
        "status": "to_bot", "start_utc": "2026-12-11T02:10:00Z"}
LATER = dict(FLAG, utc="2026-12-10T15:00:00Z", hr_price=-320, fair_price=-290)
JOURNAL = {"key": "bm1|" + BASE, "source": "bm1", "journal": True, "start_utc": "2026-12-11T02:10:00Z",
           "live_order": {"book": "novig", "limit": -270, "status": "placed"}}

ok("flag key resolves", ex.bm1_flag_for(BASE, [FLAG]) == FLAG)
ok("the FIRST trigger is the play's (a later flag on the same side is the same play)",
   ex.bm1_flag_for(BASE, [LATER, FLAG]) == FLAG)
h = ex.bm1_report_head(X, "NOVIG FILLED", 36100, BASE, rows=[JOURNAL], flags=[LATER, FLAG]).splitlines()
ok("line 1: the BOT FILLED heading", h[0] == ex.BM1_HEAD["filled"], h[0])
ok("BET says what it is and that he has nothing to do",
   h[1] == "BET: Nashville Predators ML at -270 on Novig - THE BOT HAS IT, nothing for you to do", h[1])
ok("GAME and the ET start", h[2] == "GAME: NHL Nashville Predators @ Vancouver Canucks, starts 9:10 PM ET Thu", h[2])
ok("ALERT from the trigger, labelled", h[3] == "ALERT PRICE: Nashville Predators ML -303 (Hard Rock, at the trigger)", h[3])
ok("FAIR from the trigger, labelled", h[4] == "FAIR PRICE: -263 (Pinnacle no-vig at the trigger)", h[4])
ok("BEST from the bot's own order, labelled", h[5] == "BEST AVAILABLE: -270 Novig (the bot's order limit - it fills at this or better)", h[5])
ok("STATUS last", h[6] == "STATUS: BOT FILLED on Novig", h[6])
ok("the four price lines keep their order",
   [x.split(":")[0] for x in h[3:]] == ["ALERT PRICE", "FAIR PRICE", "BEST AVAILABLE", "STATUS"])

LEDGER = dict(JOURNAL, key=BASE, journal=False, bm1_alert=-300, bm1_fair=-265, bm1_best=[-270, "Novig"])
h2 = ex.bm1_report_head(X, "NOVIG FILLED", 36100, BASE, rows=[JOURNAL, LEDGER], flags=[FLAG]).splitlines()
ok("the run's ledger row still wins when it is there",
   "ALERT PRICE: Nashville Predators ML -300 (Hard Rock)" in h2 and "FAIR PRICE: -265 (Pinnacle no-vig at the decision)" in h2
   and "BEST AVAILABLE: -270 Novig (after fees, at the decision)" in h2, h2)
h3 = ex.bm1_report_head(X, "NOVIG FILLED", 36100, BASE, rows=[], flags=[]).splitlines()
ok("nothing on file anywhere -> 'not on file', never guessed",
   "ALERT PRICE: not on file" in h3 and "FAIR PRICE: not on file" in h3 and "BEST AVAILABLE: not on file" in h3, h3)
sp = ex.bm1_report_head({"label": "NFL A @ B | San Francisco 49ers +1.5 -100"}, "NOVIG NO FILL", 0, "x", rows=[], flags=[])
ok("a spread keeps its number, loses only the price", "BET: San Francisco 49ers +1.5 - nothing was bet" in sp, sp)
SRC = open("executor.py", encoding="utf-8").read()
# Dec 10 (Peter: "I WANT FILL 1ST" / "MOST IMPORTANT INFO 1ST ALWAYS")
FL = ex.novig_fill_line(X, 36100, 36100, 263.53, 0.73)
ok("the fill line: what, price, risk and to-win",
   FL == "FILLED IN FULL: Nashville Predators ML at -270 on Novig - risk $263.53 to win $97.47", FL)
ok("a part fill says PART", ex.novig_fill_line(X, 10000, 36100, 73.0, 0.73).startswith("FILLED PART: "))
hf = ex.bm1_report_head(X, "NOVIG FILLED", 36100, BASE, rows=[JOURNAL], flags=[FLAG], fill_line=FL).splitlines()
ok("BM1: the fill is line 2, right under the status heading", hf[0] == ex.BM1_HEAD["filled"] and hf[1] == FL, hf[:2])
ok("BM1: then GAME, then the four price lines in order",
   hf[2].startswith("GAME: ") and [x.split(":")[0] for x in hf[3:]] == ["ALERT PRICE", "FAIR PRICE", "BEST AVAILABLE", "STATUS"], hf)
NR = __import__("inspect").getsource(ex.novig_reports)
ok("other lanes: the fill is the FIRST line, with the lane tag", 'msg = f"{_ltag} {_fill}\\n" + msg' in NR)
ok("BM1 gets the fill line in its header", "bm1_report_head(x, head, fq, _base, fill_line=_fill)" in NR)
ok("the contracts detail stays in the body", 'msg += (f"\\n{fq:,} of {q:,} contracts"' in NR)
ok("an open BM1 take says it rests to 5 min before the start", "BM1 take: the rest rests at this price until 5 min" in SRC)

print(f"\n{len(OK)} passed, {len(BAD)} failed")
sys.exit(1 if BAD else 0)
