#!/usr/bin/env python3
"""One-off read-only look (Dec 13, Peter: "Check everything"): today's rows for named games, with their price fields, to
the PRIVATE store only (holds/claude_look.json). Public log: counts only. Changes nothing."""
import json
from datetime import datetime, timedelta, timezone

import tracker_build as tb
import registry

NAMES = ("Browns", "Rams", "49ers", "Lightning", "Blues", "Falcons")


def main():
    now = datetime.now(timezone.utc)
    bets = tb.dec(json.load(open(tb.STATE)))["bets"]
    out = []
    for k, b in bets.items():
        s = f"{b.get('game')} {b.get('bet')}"
        if not any(n in s for n in NAMES):
            continue
        t = tb.tparse(b.get("game_start")) or tb.tparse(b.get("placed"))
        if not t or abs((t - now).total_seconds()) > 2 * 86400:
            continue
        out.append({k2: b.get(k2) for k2 in ("id", "book", "source", "game", "bet", "odds", "price", "line", "stake", "to_win",
                    "placed", "game_start", "result", "open", "dup_of", "league", "flip")} | {"id": k[:3]})
    print(f"look: {len(out)} matching row(s)")
    if registry.enabled():
        registry.put_json("holds/claude_look.json", {"written_utc": tb.iso(now), "rows": out}, message="tracker look")
        print("look: written to the private store")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
