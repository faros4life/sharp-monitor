"""Dec 12 (Peter: "Muse tracker needs to be updated always" / "You have to update it"): Claude's own Bet Tracker
publishes Peter's open bets for the bot's hold check, read alongside Muse's export (a union - only ever adds holds)."""
import positions as P
import tracker_build as T

FAIL = []


def ok(name, cond, extra=""):
    print(("PASS  " if cond else "FAIL  ") + name + (f"  [{extra}]" if (extra and not cond) else ""))
    if not cond:
        FAIL.append(name)


bets = [{"bet": "Carolina Hurricanes -1.5", "game": "Boston Bruins @ Carolina Hurricanes", "book": "Novig",
         "game_start": "2026-12-13T18:00:00Z", "source": "Peter", "stake": 75},
        {"bet": "Under 139.5", "teams": ["Seton Hall", "Rutgers"], "book": "Hard Rock",
         "game_start": "2026-12-13T01:00:00Z", "source": "HR1"},
        {"bet": "Baltimore Ravens -2.5", "game": "Tampa Bay Buccaneers @ Baltimore Ravens", "book": "Novig",
         "game_start": "2026-12-13T18:00:00Z", "source": "bot"},
        {"bet": "", "game": "x", "source": "Peter"}]
rows = T.open_hold_rows(bets)
ok("Peter's open bets are listed, the bot's own fills are not", sorted(r["bet"] for r in rows)
   == ["Carolina Hurricanes -1.5", "Under 139.5"], rows)
ok("games and sides only: no stake, price or payout in a row",
   all(set(r) == {"bet", "game", "event_et", "book", "source"} for r in rows), rows)
ok("event date in ET (a 1:00 UTC start is the previous ET day)",
   [r["event_et"] for r in rows if r["bet"] == "Under 139.5"] == ["2026-12-12"], rows)

# positions: union with Muse's export, never replacing it
_docs = {"holds/tracker_pending.json": {"export_sent_utc": "2026-12-12T00:27:55Z",
                                       "rows": [{"bet": "Philadelphia Eagles -2.5", "game": "Indianapolis Colts @ Philadelphia Eagles",
                                                 "event_et": "2026-12-13", "book": "Novig"}]},
         "holds/claude_open.json": {"written_utc": "2026-12-13T04:30:00Z", "rows": rows}}
import registry
registry.read_json = lambda path, timeout=15: ((_docs.get(path), None) if path in _docs else (None, "missing"))
got = P.tracker_positions()
ok("the bot's hold check now sees Muse's rows AND Claude's", sorted(g["label"] for g in got)
   == ["Carolina Hurricanes -1.5", "Philadelphia Eagles -2.5", "Under 139.5"], got)
_docs.pop("holds/claude_open.json")
got2 = P.tracker_positions()
ok("an unreadable Claude file adds nothing; Muse's export still governs", [g["label"] for g in got2]
   == ["Philadelphia Eagles -2.5"], got2)
_docs.pop("holds/tracker_pending.json")
ok("Muse's file unreadable -> the check is unknown (None) exactly as before", P.tracker_positions() is None)
print(f"\n{'ALL PASS' if not FAIL else 'FAILED: ' + str(FAIL)}")
raise SystemExit(1 if FAIL else 0)
