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
print(f"{P} passed, {F} failed")
sys.exit(1 if F else 0)
