"""Dec 10: lead_bet LB_EXFIRST - an exchange moves first and Pinnacle has not followed yet (paper research only)."""
import os
import sys
from datetime import datetime, timedelta, timezone

os.environ["LB_EXFIRST"] = "1"
os.environ["LB_TARGET"] = "hr"
import lead_bet as lb
import fair_replay as fr

OK, BAD = [], []


def ok(name, cond):
    (OK if cond else BAD).append(name)
    print(("ok   " if cond else "FAIL ") + name)


T0 = datetime(2026, 12, 1, 18, 0, tzinfo=timezone.utc)
START = T0 + timedelta(hours=6)


def iso(t):
    return t.strftime("%Y-%m-%dT%H:%M:%S.000Z")


def two_sided(p_over_pts):
    """[(minute, p_over %)] -> {Over: ticks, Under: ticks} at a 4% hold"""
    ov, un = [], []
    for m, p in p_over_pts:
        po, pu = p / 100 * 1.02, (1 - p / 100) * 1.02
        ov.append({"createdAt": iso(T0 + timedelta(minutes=m)), "price": round(1 / po, 4)})
        un.append({"createdAt": iso(T0 + timedelta(minutes=m)), "price": round(1 / pu, 4)})
    return {"o1": {"players": {"0": ov}}, "o2": {"players": {"0": un}}}


def hist(pin, nov, hr):
    bk = {"pinnacle": pin, "novig.us": nov, "hardrockbet": hr}
    return {"bookmakers": {b: {"markets": {"m1": {"outcomes": v}}} for b, v in bk.items()}}


MK = {"m1": (fr.SID["NBA"], "totals", 220.5, {"o1": "Over", "o2": "Under"})}
F = {"n1": "Boston Celtics", "n2": "New York Knicks", "lg": "NBA", "start": iso(START)}

# 1) Novig moves 2 pts toward Over, Pinnacle flat, Hard Rock flat -> one Hard Rock Over bet
h = hist(two_sided([(0, 50), (60, 50)]), two_sided([(0, 50), (5, 52), (40, 52)]), two_sided([(0, 50), (60, 50)]))
b, _ = lb.game("f1", F, "NBA", h, MK, START)
ok("exchange moves first, Pinnacle flat: one bet", len(b) == 1)
ok("  on the side the exchange moved to (Over)", bool(b) and b[0]["side"] == "Over")
ok("  at Hard Rock", bool(b) and b[0]["venue"] == "hardrockbet")
ok("  leader recorded as Novig, move size 2 pts", bool(b) and b[0]["leader"] == "novig.us" and abs(b[0]["lead_pts"] - 2) < 0.01)
ok("  Pinnacle follow-through recorded (held: 0)", bool(b) and b[0].get("pin_follow_30m") == 0)

# 2) Pinnacle already moved 1 pt the same way by the trigger -> no bet (that is the Pinnacle-first tests' ground)
h = hist(two_sided([(0, 50), (3, 51), (60, 51)]), two_sided([(0, 50), (5, 52), (40, 52)]), two_sided([(0, 50), (60, 50)]))
b, _ = lb.game("f1", F, "NBA", h, MK, START)
ok("Pinnacle already following: no bet", b == [])

# 3) Hard Rock already moved with the exchange -> nothing stale, no bet
h = hist(two_sided([(0, 50), (60, 50)]), two_sided([(0, 50), (5, 52), (40, 52)]), two_sided([(0, 50), (4, 51), (60, 51)]))
b, _ = lb.game("f1", F, "NBA", h, MK, START)
ok("Hard Rock already moved: no bet", b == [])

# 4) exchange move under 1.5 pts -> no bet
h = hist(two_sided([(0, 50), (60, 50)]), two_sided([(0, 50), (5, 51.2), (40, 51.2)]), two_sided([(0, 50), (60, 50)]))
b, _ = lb.game("f1", F, "NBA", h, MK, START)
ok("exchange move below 1.5 pts: no bet", b == [])

# 5) the move lands after the bet window closes (start) -> no bet; pre-game only
late = START - timedelta(seconds=30)
h = hist(two_sided([(0, 50), (60, 50)]), two_sided([(0, 50), ((late - T0).total_seconds() / 60, 53)]), two_sided([(0, 50), (60, 50)]))
b, _ = lb.game("f1", F, "NBA", h, MK, START)
ok("move inside the last minute before start: no bet (pre-game only)", b == [])

# 6) first trigger only: a second Novig move the same way later is not a second bet
h = hist(two_sided([(0, 50), (300, 50)]), two_sided([(0, 50), (5, 52), (120, 50), (125, 52.5)]), two_sided([(0, 50), (300, 50)]))
b, _ = lb.game("f1", F, "NBA", h, MK, START)
ok("one bet per game+market+side", len([x for x in b if x["side"] == "Over"]) == 1)

print(f"\n{len(OK)} passed, {len(BAD)} failed")
sys.exit(1 if BAD else 0)
