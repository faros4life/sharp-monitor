#!/usr/bin/env python3
"""Dec 7: Peter's manual Cowboys +7 ("Dallas Cowboys @ Seattle Seahawks") did not block DOGS Cowboys +6.5 or 12K
Seahawks -7 ("Dallas Cowboys at Seattle Seahawks") because the manual-hold lookup was exact-key only.
manual_hold() keeps the exact match and adds the team-name match every other cross-lane guard uses. Offline."""
import sys

import executor as ex

OK, BAD = [], []


def ck(name, got, want):
    (OK if got == want else BAD).append(name)
    print(("  ok   " if got == want else "  FAIL ") + name + ("" if got == want else f": got {got!r} want {want!r}"))


ex.MANUAL_HELD.clear()
ex._apply_manual({"bet": "Dallas Cowboys +7 (-115)", "game": "Dallas Cowboys @ Seattle Seahawks", "sport": "NFL",
                  "book": "Hard Rock"}, ex.MANUAL_HELD)
ex._apply_manual({"bet": "Under 236.5 (-110)", "game": "Miami Heat @ Indiana Pacers", "sport": "NBA",
                  "book": "Hard Rock"}, ex.MANUAL_HELD)
K = lambda sport, game, bet: ex.derive_key({"sport": sport, "game": game, "bet": bet})   # noqa: E731

ck("DOGS Cowboys +6.5 on 'A at B' spelling: DUPLICATE of Peter's Cowboys +7 (was missed)",
   ex.manual_hold(K("NFL", "Dallas Cowboys at Seattle Seahawks", "Dallas Cowboys +6.5 (+103)")), "duplicate")
ck("12K Seahawks -7 on 'A at B': CONFLICT with Peter's own Cowboys +7 (was missed)",
   ex.manual_hold(K("NFL", "Dallas Cowboys at Seattle Seahawks", "Seattle Seahawks -7 (+105)")), "conflict")
ck("Cowboys moneyline is the same side: duplicate",
   ex.manual_hold(K("NFL", "Dallas Cowboys at Seattle Seahawks", "Dallas Cowboys ML (+240)")), "duplicate")
ck("exact spelling still matches exactly as before",
   ex.manual_hold(K("NFL", "Dallas Cowboys @ Seattle Seahawks", "Dallas Cowboys +7 (-115)")), "duplicate")
ck("Kalshi short names ('Miami vs Indiana') total Under: duplicate",
   ex.manual_hold(K("NBA", "Miami vs Indiana", "Under 235.5 (-105)")), "duplicate")
ck("...and the Over is a conflict",
   ex.manual_hold(K("NBA", "Miami vs Indiana", "Over 235.5 (-105)")), "conflict")
ck("a different game is never matched",
   ex.manual_hold(K("NFL", "Dallas Cowboys at Philadelphia Eagles", "Dallas Cowboys +3 (-110)")), None)
ck("a different league is never matched",
   ex.manual_hold(K("NCAAF", "Dallas Cowboys at Seattle Seahawks", "Dallas Cowboys +6.5 (+103)")), None)
ck("no key: no hold", ex.manual_hold(None), None)
src = open("executor.py").read()
ck("every lane asks manual_hold(), none uses the exact lookup", ("in MANUAL_HELD" in src.split("def manual_hold")[1].split("def _apply_manual")[1]), False)
print(f"\n{len(OK)} passed, {len(BAD)} failed")
sys.exit(1 if BAD else 0)
