#!/usr/bin/env python3
"""prints_paper Novig reader (Dec 20): side from the print's outcomeId, notional = qty/100 x price, taker side
unconfirmed, >= 60 min pregame, first large print per fixture+market+side, dedupe by last ts, separate from Kalshi."""
import sys
import prints_paper as pp

ok = fail = 0


def check(name, cond):
    global ok, fail
    ok, fail = ok + bool(cond), fail + (not cond)
    print(("PASS " if cond else "FAIL ") + name)


START_MS = 1797800000000
ev = {"eventId": "e1", "description": "Ottawa Senators @ Chicago Blackhawks", "league": "NHL", "startsTs": START_MS}
mk = {"marketId": "m1", "eventId": "e1", "marketType": "SPREAD", "strike": "-2.5", "startsTs": START_MS,
      "description": "CHI -2.5", "outcomes": [{"outcomeId": "oH", "name": "CHI -2.5", "side": "HOME"},
                                              {"outcomeId": "oA", "name": "OTT +2.5", "side": "AWAY"}]}
pre = START_MS - 2 * 3600 * 1000
trades = [
    {"tradeId": "t1", "takeId": "k1", "outcomeId": "oA", "price": "0.60", "qty": 500000, "ts": pre},          # 5000 x .6 = 3000 < 5000
    {"tradeId": "t2", "takeId": "k2", "outcomeId": "oA", "price": "0.60", "qty": 1000000, "ts": pre + 1000},  # 10000 x .6 = 6000 LARGE
    {"tradeId": "t3", "takeId": "k3", "outcomeId": "oA", "price": "0.61", "qty": 1000000, "ts": pre + 2000},  # large, same side -> vol60 only
    {"tradeId": "t4", "takeId": "k4", "outcomeId": "oH", "price": "0.40", "qty": 2000000, "ts": START_MS - 1800 * 1000},  # 8000 but < 60 min pregame
]
sig = {}
n, large, last = pp.process_novig(trades, "NHL", ev, mk, sig, START_MS / 1000 - 600, [pre - 1, []])
check("one new signal", n == 1 and len(sig) == 1)
check("two large prints counted (t2, t3); t4 inside 60 min excluded", large == 2)
s = next(iter(sig.values()))
k = next(iter(sig))
check("key is novig-prefixed", k.startswith("novig|"))
check("side = print's outcome (OTT = away index 0), line +2.5", s["side"] == 0 and s["line"] == 2.5)
check("notional = qty/100 x price", abs(s["notional"] - 6000) < 1e-6)
check("taker side unconfirmed flag", "unconfirmed" in s["taker_flag"] and s["taker"] is None)
check("rung 5-10k", s["rung"] == "5-10k")
check("no pregame fee: after-fee == raw", s["price_after_fee"] == s["price_raw"] == 0.6)
check("vol60 picked up t3 (6100)", abs(s["vol60"] - 6100) < 1e-6)
check("last advanced to newest ts", last[0] == START_MS - 1800 * 1000 and last[1] == ["t4"])
n2, large2, last2 = pp.process_novig(trades, "NHL", ev, mk, sig, START_MS / 1000 - 300, last)
check("re-read of the same list adds nothing", n2 == 0 and large2 == 0 and len(sig) == 1 and last2 == last)
sig2 = {}
n3, _, _ = pp.process_novig(trades, "NHL", ev, mk, sig2, START_MS / 1000, [pre + 1500, []])
check("forward only: prints at/before `last` ignored, t3 becomes the first signal", n3 == 1
      and next(iter(sig2.values()))["price_raw"] == 0.61)
tot = dict(mk, marketType="TOTAL", strike="5.5", outcomes=[{"outcomeId": "oO", "name": "Over 5.5"},
                                                           {"outcomeId": "oU", "name": "Under 5.5"}])
sig3 = {}
pp.process_novig([{"tradeId": "u", "outcomeId": "oU", "price": "0.5", "qty": 1200000, "ts": pre}], "NHL", ev, tot, sig3, 0, [0, []])
s3 = next(iter(sig3.values()))
check("total: UNDER 5.5", s3["side"] == "UNDER" and s3["line"] == 5.5)
check("ProphetX still unavailable, Novig no longer", "prophetx" in pp.UNAVAILABLE and "novig" not in pp.UNAVAILABLE)
print(f"PASS {ok} FAIL {fail}")
sys.exit(1 if fail else 0)
