"""Dec 20 (Cleveland @ NY Giants): the EXECUTED record in prints_paper - every print at or over the floor before start,
summed per venue + fixture + market + side + line; seed mode counts only trades before the record began. No network."""
import os, sys
ROOT = os.path.join(os.path.dirname(os.path.abspath(__file__)), "..")
sys.path.insert(0, ROOT); os.chdir(ROOT)
import prints_paper as pp
P = F = 0
def ok(n, c):
    global P, F
    if c: P += 1
    else: F += 1; print("FAIL", n)
ST = 1_800_000_000
T = ["Cleveland", "New York G"]
pp.EXEC.update(meta={"since": ST - 10_000, "mode": None}, items={})
pp.note_exec("kalshi", "NFL", T, "g", ST, "spread", 0, 2.5, 80000, ST - 5000, "f")
pp.note_exec("kalshi", "NFL", T, "g", ST, "spread", 0, 2.5, 84000, ST - 4000, "f")
pp.note_exec("kalshi", "NFL", T, "g", ST, "spread", 0, 2.5, 4000, ST - 3000, "f")      # under the $5k floor
pp.note_exec("kalshi", "NFL", T, "g", ST, "spread", 0, 2.5, 50000, ST + 10, "f")      # in-play
pp.note_exec("kalshi", "NFL", T, "g", ST, "spread", 0, 2.5, 50000, ST - 20_000, "f")  # before the record began
x = list(pp.EXEC["items"].values())
ok("one side", len(x) == 1)
ok("summed prints over floor, pregame, since start", x[0]["usd"] == 164000 and x[0]["prints"] == 2)
pp.note_exec("kalshi", "NBA", T, "g", ST, "total", "OVER", 220.5, 3000, ST - 5000, "f")
ok("basketball floor 2,500", any(v["league"] == "NBA" for v in pp.EXEC["items"].values()))
pp.EXEC["meta"]["mode"] = "seed"
pp.note_exec("kalshi", "NFL", T, "g", ST, "spread", 0, 2.5, 50000, ST - 20_000, "f")   # seed: before since -> counts
pp.note_exec("kalshi", "NFL", T, "g", ST, "spread", 0, 2.5, 50000, ST - 5000, "f")     # seed: after since -> not again
ok("seed counts only the earlier trades", [v for v in pp.EXEC["items"].values() if v["league"] == "NFL"][0]["usd"] == 214000)

# Dec 21: Kalshi occurrence_datetime is the start + 3h
ok("kstart = occurrence - 3h", pp.kstart({"occurrence_datetime": "2026-12-22T04:15:00Z"}) == pp.ts("2026-12-22T01:15:00Z"))
sig = {"venue": "kalshi", "league": "NFL", "teams": ["Cleveland", "New York G"], "start_utc": "2026-12-21T00:00:00Z",
       "trade_ts": pp.ts("2026-12-20T20:30:00Z")}
sig["fixture"] = pp.fixture_key("NFL", sig["teams"], pp.ts(sig["start_utc"]))
sig2 = dict(sig, trade_ts=pp.ts("2026-12-20T18:00:00Z"))
sigs = {sig["fixture"] + "|spread|0|2.5": sig, sig["fixture"] + "|spread|1|-2.5": sig2}
ok("migrated", pp.fix_kalshi_starts(sigs) == 2 and all(v["start_utc"] == "2026-12-20T21:00:00Z" for v in sigs.values()))
ok("in-play print excluded", any(v.get("excluded") for v in sigs.values() if v["trade_ts"] == sig["trade_ts"]))
ok("3h-pregame print kept", not any(v.get("excluded") for v in sigs.values() if v["trade_ts"] == sig2["trade_ts"]))
ok("re-keyed to the real start", all(k.startswith(pp.fixture_key("NFL", sig["teams"], pp.ts("2026-12-20T21:00:00Z"))) for k in sigs))
ok("migration runs once", pp.fix_kalshi_starts(sigs) == 0)
print(f"{P} passed, {F} failed")
sys.exit(1 if F else 0)
