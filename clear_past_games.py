#!/usr/bin/env python3
"""Daily: clear reservation legs for games that have started, and persist the 4-day window.
Counts only in the log. Peter, Nov 29."""
import sys
import registry
r = registry.clear_past_games()
if r is None:
    print("clear past games: registry unreadable or write failed - nothing changed")
    sys.exit(1)
print(f"clear past games: legs dropped {r['dropped']}, stamped (start unknown) {r['stamped']}, kept {r['kept']}")
