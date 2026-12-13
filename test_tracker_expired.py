"""Dec 13 (Peter: "Make sure all expired games are not pending if they past"): an open row whose game started more than
6 hours ago is UNGRADED, not pending - out of the open lists and the holds, never dropped and never given a result."""
from datetime import datetime, timezone

import tracker_build as T

FAIL = []


def ok(name, cond, extra=""):
    print(("PASS  " if cond else "FAIL  ") + name + (f"  [{extra}]" if (extra and not cond) else ""))
    if not cond:
        FAIL.append(name)


NOW = datetime(2026, 12, 13, 12, 0, tzinfo=timezone.utc)


def row(**kw):
    return {"open": True, "game": "A @ B", "bet": "A -1.5", "book": "Hard Rock", **kw}


bets = {
    "mn|old": row(game_start="2026-12-07T00:00:00Z", bet="EXPIRED-NOTE -1.5"),                       # drifted note on a finished game
    "mn|today": row(game_start="2026-12-13T18:00:00Z"),                     # game not started
    "mn|justended": row(game_start="2026-12-13T09:00:00Z"),                 # started 3h ago: still in play
    "mn|6h": row(game_start="2026-12-13T05:59:00Z"),                        # started 6h01m ago: over
    "px|open": row(book="ProphetX", game_start="2026-12-07T00:00:00Z"),     # the venue still lists it open
    "px|left": row(book="ProphetX", game_start="2026-12-07T00:00:00Z"),     # the venue no longer lists it
    "mn|graded": row(game_start="2026-12-07T00:00:00Z", result="W", open=False),
    "mn|dup": row(game_start="2026-12-07T00:00:00Z", dup_of="px|open"),
    "mn|nostart": row(),                                                    # no game time: nothing to judge
}
open_ids = {"mn|old", "mn|today", "mn|justended", "mn|6h", "px|open", "mn|graded", "mn|dup", "mn|nostart"}
n = T.expire_open(bets, open_ids, NOW)
ok("a finished game's note is UNGRADED and no longer open", bets["mn|old"].get("expired") and not bets["mn|old"]["open"])
ok("a game not yet started stays open", bets["mn|today"]["open"] and not bets["mn|today"].get("expired"))
ok("a game 3h in stays open", bets["mn|justended"]["open"])
ok("a game 6h+ past is expired", bets["mn|6h"].get("expired") and not bets["mn|6h"]["open"])
ok("a venue that still lists the bet open is the authority: untouched", bets["px|open"]["open"] and not bets["px|open"].get("expired"))
ok("a venue row it no longer lists is expired too", bets["px|left"].get("expired"))
ok("a graded row is never touched and keeps its result", bets["mn|graded"]["result"] == "W" and not bets["mn|graded"].get("expired"))
ok("a duplicate is left to its link", not bets["mn|dup"].get("expired"))
ok("no game time: not expired, still open", bets["mn|nostart"]["open"] and not bets["mn|nostart"].get("expired"))
ok("the count is what was newly expired", n == 3, n)
ok("running again changes nothing", T.expire_open(bets, open_ids, NOW) == 0)
ok("an expired row gains no result or profit", "result" not in bets["mn|old"] and "profit" not in bets["mn|old"])

# the holds the bot reads exclude them (they are no longer open lists)
held = T.open_hold_rows([b for b in bets.values() if b.get("open") and not b.get("dup_of")])
ok("expired rows are not in the bot's holds", all(r["bet"] != "EXPIRED-NOTE -1.5" for r in held), held)
ok("a venue-open row on an old game is still held", any(r["book"] == "ProphetX" for r in held), held)

if FAIL:
    raise SystemExit(f"{len(FAIL)} FAILED: {FAIL}")
print("all pass")
