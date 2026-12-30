"""Dec 29 (Peter: "Yes"): NHL total gap paper rules, and registry.put_json waiting between tries. No network."""
import io, os, sys, contextlib
from datetime import datetime, timedelta, timezone
ROOT = os.path.join(os.path.dirname(os.path.abspath(__file__)), ".."); sys.path.insert(0, ROOT); os.chdir(ROOT)
import nhl_gap_paper as n, ev_screen as e, sharp_monitor as sm, registry as rg
P = F = 0
def ok(name, c, x=""):
    global P, F
    P += bool(c); F += not c
    if not c: print("FAIL", name, x)
now = datetime(2026, 12, 30, 15, tzinfo=timezone.utc)
def game(lead=8, lg="NHL", under=(6.5, -117), pin=6.0, **k):
    return {"lg": lg, "away": "Devils", "home": "Mammoth", "start": (now + timedelta(hours=lead)).strftime("%Y-%m-%dT%H:%M:%SZ"),
            "books": {"pinnacle": {"t": {"Over": [pin, -105], "Under": [pin, 105 if k.get("same") is None else -105]}}, "novig": {"t": {"Under": list(under)}}, "hardrockbet": {"t": {"Under": [6.5, 150]}}}}
# Peter's Dec 28 screenshot: Pinnacle fair 6 +105, Novig Under 6.5 -120 showed +4.2% before Novig's fee
f = 1 / 2.05 + n.moved(6, 6.5)
ok("matches the screen's half-goal conversion", abs((f * (1 + 100 / 120) - 1) * 100 - 4.2) < .1, f)
ok("moving down is the same size as the screen's table", abs(n.moved(6, 5.5) - n.moved(6, 6.5)) < 1e-9)
q = n.quotes(game())
ok("exchange only (no Hard Rock), after Novig's fee", len(q) == 1 and q[0][3] == "novig" and abs(q[0][5] - round(sm.net(-117, "novig", "NHL"), 1)) < 1e-9, q)
ok("same number as Pinnacle is not a gap", not n.quotes(game(under=(6.0, 130))))
ok("other sports ignored", not n.quotes(game(lg="NBA")))
s = {}; new = n.scan({"games": [game()]}, s, now)
ok("signal in the 4-12h window", len(new) == 1 and new[0]["pin_line"] == 6.0 and new[0]["ev"] >= .02, new)
ok("one per game", not n.scan({"games": [game(under=(6.5, 100))]}, s, now))
ok("outside 4-12h ignored", not n.scan({"games": [game(3.9), game(12.1)]}, {}, now))
ok("under 2% ignored", not n.scan({"games": [game(under=(6.5, -135))]}, {}, now))
g = game(); g["start"] = new[0]["start_utc"]
ok("second reading", n.second_reading({"games": [g]}, s, now + timedelta(minutes=5)) == 1 and new[0]["second"]["price"] == -117)
src = open("nhl_gap_paper.py").read()
ok("no order or message code", not any(w in src for w in ("import executor", "telegram", "ntfy", "book_live", "px_live")) )
# saves
calls, waits = [], []
rg.enabled = lambda: True; rg.time = type("T", (), {"sleep": staticmethod(waits.append), "time": staticmethod(lambda: 0)})
def script(puts):
    it = iter(puts); calls.clear(); waits.clear()
    rg._call = lambda m, u, b=None, **k: (calls.append(m), (200, {"sha": f"s{len(calls)}"}) if m == "GET" else (next(it), {}))[1]
script([409, 409, 409, 409, 200]); ok("keeps trying past three conflicts", rg.put_json("paper/x.json", {}) and len(waits) == 4 and all(w > 0 for w in waits))
script([200]); ok("no wait when the first try works", rg.put_json("paper/x.json", {}) and not waits)
script([409] * 6); b = io.StringIO()
with contextlib.redirect_stdout(b): r = rg.put_json("paper/x.json", {"secret": "v"})
ok("still False when never confirmed; says the codes, not the content", r is False and "write 409" in b.getvalue() and "secret" not in b.getvalue(), b.getvalue())
ok("total wait stays short", sum(waits) <= 12)
ok("the order registry is still refused", rg.put_json(rg.PATH, {}) is False)
print(f"{P} passed, {F} failed"); sys.exit(1 if F else 0)
