#!/usr/bin/env python3
"""One-off diagnostic (Dec 13, Peter: "Make sure all expired games are not pending if they past"). Read-only.

Lists every row the tracker still shows as OPEN whose game started more than 4 hours ago, and says why it was not
graded: what match_game finds for it today, what read_status would grade it, and which rule in tracker_build's grading
loop stops it. Details (games, sides, books - no stakes, prices or payouts) go to the private store at
holds/claude_expired_diag.json; this public log prints counts only. Changes nothing in the tracker state."""
import collections
import json
from datetime import datetime, timedelta, timezone

import tracker_build as tb

OUT = "holds/claude_expired_diag.json"
EXCH = ("ProphetX", "Kalshi", "Polymarket US")


def main():
    if not tb.PASS:
        print("diag: TRACKER_PASSPHRASE not set")
        return 1
    now = datetime.now(timezone.utc)
    bets = tb.dec(json.load(open(tb.STATE)))["bets"]
    exp = []
    for k, b in bets.items():
        if b.get("result") or not b.get("open") or b.get("dup_of") or str(b.get("source") or "").lower() == "bot":
            continue
        gs = tb.tparse(b.get("game_start"))
        pl = tb.tparse(b.get("placed")) or tb.tparse(b.get("first_seen"))
        if (gs and gs < now - timedelta(hours=4)) or (not gs and pl and pl < now - timedelta(days=2)):
            exp.append((k, b))
    days = set()
    for _, b in exp:
        t = tb.tparse(b.get("game_start")) or tb.tparse(b.get("placed"))
        if t:
            e = t.astimezone(tb.ET).replace(hour=12, minute=0, second=0, microsecond=0)
            days |= {e, e - timedelta(days=1)}
    games = tb.espn_games(sorted(days)) if days else []
    site = [(k, x) for k, x in bets.items() if not k.startswith("mn|")]
    rows, why = [], collections.Counter()
    for k, b in exp:
        g = tb.match_game(b, games)
        st, outc = tb.read_status(b, g) if g and g.get("state") in ("in", "post") else ("", None)
        if not g:
            reason = "no game matched"
        elif not outc:
            reason = f"game matched but no grade (state {g.get('state')}, parse {'ok' if tb.parse_bet(b.get('bet'), b.get('flip')) else 'FAILED'})"
        elif b.get("book") in EXCH:
            reason = "graded-able, but blocked: exchange book (waits for a site settlement that never links)"
        elif k.startswith("mn|") and b.get("book") not in ("Novig", "Hard Rock", "manual"):
            reason = "graded-able, but blocked: note still in the store window and book not Novig/Hard Rock/manual"
        else:
            reason = "graded-able and NOT blocked (should grade next build)"
        why[reason] += 1
        cands = []
        if k.startswith("mn|") and b.get("book") in EXCH + ("Novig",):
            t1 = tb.tparse(b.get("placed")) or tb.tparse(b.get("first_seen"))
            for k2, x in site:
                if x.get("book") != b["book"]:
                    continue
                ok, w = tb.same_event(b, x)
                if not ok:
                    continue
                t2 = tb.tparse(x.get("placed")) or tb.tparse(x.get("first_seen"))
                cands.append({"site_row": k2[:3], "same_stake": bool(x.get("stake") and b.get("stake")
                                                                       and abs(x["stake"] - b["stake"]) <= 0.015),
                              "mins_apart": round(abs((t1 - t2).total_seconds()) / 60) if t1 and t2 else None,
                              "site_result": x.get("result")})
        rows.append({"id": k[:3], "book": b.get("book"), "source": b.get("source"), "league": b.get("league"),
                     "game": b.get("game"), "bet": b.get("bet"), "game_start": b.get("game_start"),
                     "placed": b.get("placed"), "first_seen": b.get("first_seen"),
                     "matched_game": " @ ".join(t.get("short", "") for t in (g or {}).get("teams", [])) or None,
                     "matched_start": (g or {}).get("start"), "matched_state": (g or {}).get("state"),
                     "would_grade": outc, "reason": reason, "dup_rejected": b.get("dup_rejected"),
                     "site_candidates": cands})
    print(f"diag: {len(exp)} open row(s) whose game started 4h+ ago (or undated and placed 2d+ ago)")
    for r, n in why.most_common():
        print(f"  {n:3d}  {r}")
    import registry
    if registry.enabled():
        registry.put_json(OUT, {"written_utc": tb.iso(now), "rows": rows}, message="tracker expired-open diagnostic")
        print("diag: details written to the private store")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
