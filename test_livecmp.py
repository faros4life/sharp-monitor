"""Dec 10 (Peter: "GO", item 1): the live-vs-backtest BM1 flag comparison - matching and the three buckets. OFFLINE."""
import io
import json
import os
import sys
import contextlib
import tempfile

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
import hr_lag_verify as hv
import liquidity_monitor as lmm

OK, BAD = [], []


def ok(name, cond, got=""):
    (OK if cond else BAD).append(name)
    print(("PASS  " if cond else "FAIL  ") + name + ("" if cond else f"   got: {got}"))


FX = {"g1": {"lg": "NFL", "n1": "New England Patriots", "n2": "Minnesota Vikings", "start": "2026-12-11T01:15:00Z"},
      "g2": {"lg": "NHL", "n1": "New Jersey Devils", "n2": "Detroit Red Wings", "start": "2026-12-10T00:00:00Z"},
      "g3": {"lg": "NBA", "n1": "Boston Celtics", "n2": "New York Knicks", "start": "2026-12-09T00:30:00Z"}}
L1 = {"league": "NFL", "game": "Minnesota Vikings @ New England Patriots", "market": "total", "side": "OVER",
      "start_utc": "2026-12-11T01:15:00Z", "utc": "2026-12-10T02:53:24Z", "status": "to_bot"}
L2 = {"league": "NHL", "game": "Detroit Red Wings @ New Jersey Devils", "market": "moneyline", "side": "Detroit Red Wings",
      "start_utc": "2026-12-10T00:00:00Z", "utc": "2026-12-09T22:14:42Z", "status": "to_bot"}
ok("a total maps to (game, totals, Over)", hv.livecmp_match(L1, FX, lmm.toks) == ("g1", "totals", "Over"))
ok("a moneyline maps to the team's side", hv.livecmp_match(L2, FX, lmm.toks) == ("g2", "moneyline", "2"))
ok("another day's game does not match",
   hv.livecmp_match(dict(L1, start_utc="2026-12-14T01:15:00Z"), FX, lmm.toks) is None)

R = lambda fid, mkt, sd, mv, lg: {"fixture": fid, "market": mkt, "side": sd, "move_utc": mv, "league": lg, "board": "same"}
rows = [R("g2", "moneyline", "2", "2026-12-09T22:12:00Z", "NHL"),        # both
        R("g2", "moneyline", "2", "2026-12-09T22:40:00Z", "NHL"),        # same direction later: one play
        R("g3", "totals", "Under", "2026-12-08T23:00:00Z", "NBA"),       # backtest only
        dict(R("g3", "totals", "Over", "2026-12-08T22:00:00Z", "NBA"), board="other")]   # not BM1's population
pop = [(None, "g2", FX["g2"]), (None, "g3", FX["g3"])]
with tempfile.NamedTemporaryFile("w", suffix=".jsonl", delete=False) as fh:
    fh.write(json.dumps(L1) + "\n" + json.dumps(L2) + "\n")
os.environ["BM_PLAYS"] = fh.name
buf = io.StringIO()
with contextlib.redirect_stdout(buf):
    hv.livecmp_report(rows, FX, pop)
out = buf.getvalue()
ok("counts: 1 both, 1 backtest only, 0 live only",
   "BOTH flagged: 1 | backtest only (live missed): 1 | live only (backtest would not): 0" in out, out)
ok("an unfinished game's live flag is set aside, not counted as live only", "1 on games not replayed (unfinished)" in out, out)
ok("timing: live minus backtest bet time (22:14:42 vs 22:13:00 = +1.7 min)", "median +1.7" in out, out)
ok("the BOTH line names the game and side", "NHL Detroit Red Wings @ New Jersey Devils | moneyline Detroit Red Wings" in out, out)
os.unlink(fh.name)
print(f"\n{len(OK)} passed, {len(BAD)} failed")
sys.exit(1 if BAD else 0)
