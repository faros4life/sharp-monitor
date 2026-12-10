"""Dec 10: liquidity moves.json rolls finished moves into per-day archive files once a day (repo size)."""
import json, os, sys, tempfile
from datetime import datetime, timezone
import liquidity_monitor as lm

OK, BAD = [], []
def ok(n, c): (OK if c else BAD).append(n); print(("ok   " if c else "FAIL ") + n)

N = datetime(2026, 12, 10, 20, 0, tzinfo=timezone.utc)
def mv(day, res, k, hh="15"):
    return {"key": f"k{k}", "alerted_utc": f"{day}T{hh}:00:00Z", "book": "kalshi", "dir": "up", "result": res, "date": day}
moves = [mv("2026-12-01", "W", 1), mv("2026-12-01", None, 2),     # old: settled, and stale-unsettled (past 4 days)
         mv("2026-12-06", "L", 3), mv("2026-12-06", None, 4, "23"),  # 3d21h back: settled would roll; unsettled is not yet stale
         mv("2026-12-08", "W", 5), mv("2026-12-10", None, 6)]     # inside 3 days: hot
with tempfile.TemporaryDirectory() as d:
    st = {}
    keep = lm.roll_moves(list(moves), N, st, out_dir=d)
    keys = {m["key"] for m in keep}
    ok("settled move older than 3 days is archived", "k1" not in keys and "k3" not in keys)
    ok("stale unsettled move (past the settle window) is archived", "k2" not in keys)
    ok("unsettled move still inside the settle window stays hot", "k4" in keys)
    ok("moves from the last 3 days stay hot", {"k5", "k6"} <= keys)
    a = json.load(open(os.path.join(d, "moves_archive", "2026-12-01.json")))["moves"]
    ok("archive day file holds its moves, nothing lost", {m["key"] for m in a} == {"k1", "k2"})
    ok("roll happens once a day", lm.roll_moves(list(moves), N, st, out_dir=d) == moves)
    st2 = {}
    lm.roll_moves(list(moves), N, st2, out_dir=d)
    a2 = json.load(open(os.path.join(d, "moves_archive", "2026-12-01.json")))["moves"]
    ok("re-rolling the same moves does not duplicate them", len(a2) == 2)
    ok("results are untouched", {m["key"]: m["result"] for m in a2} == {"k1": "W", "k2": None})
print(f"\n{len(OK)} passed, {len(BAD)} failed"); sys.exit(1 if BAD else 0)
