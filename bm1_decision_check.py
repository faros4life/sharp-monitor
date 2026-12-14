"""Dec 14 (Peter, Muse's ruling: no silent BM1 no-plays). Daily: every BM1 flag handed to the bot whose game has started must
carry an outcome - an order in the private registry (bot or manual), or a decision line written at decision time
(health/bm1_decisions.json). A flag with neither is a defect, listed until explained. Counts and game/side only; no money."""
import json
import os
import sys
from datetime import datetime, timedelta, timezone

PLAYS = "board_move_plays.jsonl"
OUT = "health/bm1_unexplained.json"
GRACE_MIN = 30      # a flag is judged only this long after its game started
LOOKBACK_H = 72


def iso(x):
    try:
        return datetime.fromisoformat((x or "").replace("Z", "+00:00"))
    except Exception:
        return None


def flag_key(r):
    side = r.get("side") if r.get("market") == "total" else str(r.get("bet") or "").split(" ML")[0]
    mt = "total" if r.get("market") == "total" else "side"
    return f"{r.get('league')}|{r.get('game')}|{mt}|{side}"


def unexplained(flags, decisions, order_keys, now):
    """Flags handed to the bot (status to_bot), game started > GRACE_MIN ago and within LOOKBACK_H, with no order and no decision."""
    out, seen = [], set()
    okeys = [str(k).lower() for k in order_keys]
    for r in flags:
        if r.get("status") != "to_bot":
            continue
        st = iso(r.get("start_utc"))
        if not st or st > now - timedelta(minutes=GRACE_MIN) or st < now - timedelta(hours=LOOKBACK_H):
            continue
        k = flag_key(r)
        if k in seen:
            continue
        seen.add(k)
        kl = k.lower()
        if k in decisions or any(kl in o for o in okeys):
            continue
        out.append({"key": k, "bet": r.get("bet"), "flag_utc": r.get("utc"), "start_utc": r.get("start_utc")})
    return out


def main():
    import registry
    now = datetime.now(timezone.utc)
    flags = [json.loads(x) for x in open(PLAYS) if x.strip()]
    rows = registry.rows()
    dec, why = registry.read_json("health/bm1_decisions.json")
    if rows is None or (dec is None and why != "http 404"):
        print(f"BM1 decision check: store unreadable ({why}) - nothing judged")
        return 0
    items = (dec or {}).get("items") or {}
    bad = unexplained(flags, items, [(o or {}).get("key") or "" for o in rows], now)
    prev, _w = registry.read_json(OUT)
    told = set((prev or {}).get("told") or [])
    new = [b for b in bad if b["key"] not in told]
    print(f"BM1 decision check: {len(flags)} flags, {len(items)} decisions, {len(bad)} unexplained ({len(new)} new)")
    if new:
        try:
            import sharp_monitor as sm
            sm.notify(f"BM1: {len(new)} alert(s) with no recorded outcome",
                      "\n".join(f"{b['bet']} - {b['key'].split('|')[1]}" for b in new[:8]) +
                      "\nNo order and no reason on record - a defect until explained.", live=True)
        except Exception as e:
            print(f"BM1 decision check: notify failed ({type(e).__name__})")
    registry.put_json(OUT, {"unexplained": bad, "told": sorted(told | {b["key"] for b in bad}),
                            "checked_utc": now.strftime("%Y-%m-%dT%H:%M:%SZ")}, "BM1 unexplained alerts")
    return 0


if __name__ == "__main__":
    sys.exit(main())
