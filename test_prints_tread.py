#!/usr/bin/env python3
"""prints_paper per-ticker read point (Dec 23): a ticker already read resumes from its own last read, not from a
stale global carry_since; the executed record is not saved when the state write fails (no double-counted prints)."""
import sys, types
from datetime import datetime, timezone
import prints_paper as pp

ok = fail = 0


def check(name, cond):
    global ok, fail
    ok, fail = ok + bool(cond), fail + (not cond)
    print(("PASS " if cond else "FAIL ") + name)


NOW = 1798000000.0
store, puts, fail_state = {}, [], [False]
reg = types.ModuleType("registry")
reg.read_json = lambda p, timeout=15: (store[p], None) if p in store else (None, "http 404")


def put_json(p, obj, message=""):
    puts.append(p)
    if p == pp.STATE and fail_state[0]:
        return False
    store[p] = obj
    return True


reg.put_json = put_json
sys.modules["registry"] = reg
calls = {}
mk = lambda t, v: {"ticker": t, "volume": v}
pp.kalshi_markets = lambda now_s: [("NBA", "game", {"title": "A at B"}, mk("OLD", 9)), ("NBA", "game", {"title": "A at B"}, mk("NEW", 9))]
pp.kstart = lambda m: NOW + 86400
pp.kalshi_trades = lambda t, min_ts: calls.__setitem__(t, min_ts) or []
pp.novig_poll = lambda *a: (0, 0, 0, 0, 0, 0)
pp.depth_alerts = lambda: []
pp.lm.now_utc = lambda: datetime.fromtimestamp(NOW, timezone.utc)

stale = NOW - 10 * 3600
store[pp.STATE] = {"last_ts": NOW - 600, "carry_since": stale, "forward_start": "2026-12-21",
                   "vol": {"OLD": 1, "NEW": 1}, "tread": {"OLD": NOW - 600}}
store[pp.SIGNALS] = {}
rc = pp.poll()
check("run ok", rc == 0)
check("ticker with its own read point resumes there, not at the 10h-old carry", calls["OLD"] == NOW - 600 - 120)
check("never-read ticker still starts from the global carry window", calls["NEW"] == stale - 120)
check("both tickers' read points saved", store[pp.STATE]["tread"] == {"OLD": NOW, "NEW": NOW})
check("carry cleared when nothing was left unread", store[pp.STATE]["carry_since"] is None)
check("executed record saved with a good state write", pp.EXECUTED in puts)

puts.clear(); fail_state[0] = True; NOW += 600
rc = pp.poll()
check("failed state write -> exit 1", rc == 1)
check("failed state write -> executed record NOT saved", pp.EXECUTED not in puts)
# Dec 24: `seen` is bounded per ticker by the next read point (state.json hit 41 MB and its write failed for 3.5 h)
seen_in = []
real_pt = pp.process_trades
def spy(tr, lg, kind, ev, mk_, signals, now_s, seen):
    for tid, t in tr:
        if tid not in seen:
            seen[tid] = int(t)
            seen_in.append(tid)
    return 0, 0
pp.process_trades = spy
fail_state[0] = False; NOW += 600
iso = lambda t: datetime.fromtimestamp(t, timezone.utc).isoformat()
tape = {"OLD": [("a-old", NOW - 3000), ("a-edge", NOW - 200), ("a-new", NOW - 30)], "NEW": []}
pp.kalshi_trades = lambda t, min_ts: [x for x in tape[t] if x[1] >= min_ts]
store[pp.STATE]["seen"] = {"legacy": NOW - 3600}
store[pp.STATE]["vol"] = {"OLD": 1, "NEW": 1}
rc = pp.poll()
ts_ = store[pp.STATE]["tseen"]
check("seen run ok", rc == 0)
check("only trades at/after now-300 kept for the ticker", ts_.get("OLD") == {"a-edge": int(NOW - 200), "a-new": int(NOW - 30)})
check("empty ticker map not stored", "NEW" not in ts_)
check("legacy flat seen takes no new ids", store[pp.STATE]["seen"] == {"legacy": NOW - 3600})
seen_in.clear(); tape["OLD"].append(("legacy", NOW - 10)); tape["OLD"].append(("b-new", NOW + 400))
store[pp.STATE]["vol"] = {"OLD": 1, "NEW": 1}
NOW += 600
rc = pp.poll()
check("overlap re-read adds only the genuinely new trade", seen_in == ["b-new"])
check("ids before the read point dropped next run", store[pp.STATE]["tseen"].get("OLD") == {"b-new": int(NOW - 600 + 400)})
pp.process_trades = real_pt
print(f"PASS {ok} FAIL {fail}")
sys.exit(1 if fail else 0)
