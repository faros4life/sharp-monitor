"""venue_snapshots.py (Dec 12): Kalshi/ProphetX snapshots for Muse's tracker reconcile. READ-ONLY by construction."""
import ast
import sys

import venue_snapshots as vs

OK, BAD = [], []


def ck(n, g, w):
    (OK if g == w else BAD).append(n)
    print(("  ok   " if g == w else "  FAIL ") + f"{n}: got {g!r} want {w!r}")


SRC = open(vs.__file__).read()
tree = ast.parse(SRC)
calls = [n for n in ast.walk(tree) if isinstance(n, ast.Call) and getattr(n.func, "id", None) == "call"]
ck("every Kalshi venue call is a GET", all(isinstance(c.args[0], ast.Constant) and c.args[0].value == "GET" for c in calls)
   and len(calls) >= 3, True)
names = {getattr(n.func, "attr", None) or getattr(n.func, "id", None) for n in ast.walk(tree) if isinstance(n, ast.Call)}
for bad in ("kalshi_place", "novig_place", "place", "cancel", "cancel_order", "px_cancel", "k_cancel"):
    ck(f"no write path: no call to {bad}()", bad in names, False)
ck("no DELETE or POST verb in the code", any(isinstance(n, ast.Constant) and n.value in ("DELETE", "POST")
                                            for n in ast.walk(tree)), False)
ck("account identifiers are dropped", vs._clean({"user_id": 1, "member_id": 2, "ticker": "T", "subaccount": 3}), {"ticker": "T"})

# a failed read is published as INCOMPLETE, never as an empty account
docs = vs.kalshi(call=lambda m, p, q: (500, {}))
ck("an unreadable Kalshi account is never 'nothing held'",
   [docs[k]["complete"] for k in ("kalshi_positions", "kalshi_open_orders", "kalshi_fills")], [False, False, False])

def fake(m, path, q):
    if path == "/portfolio/positions":
        return 200, {"market_positions": [{"ticker": "KXNFLSPREAD-26DEC13LVKC-LV4", "position": 212, "user_id": "x"},
                                          {"ticker": "KXNHLGAME-Z-A", "position": 0}]}
    if path.startswith("/events/"):
        return 200, {"event": {"title": "Las Vegas at Kansas City"}}
    if path == "/portfolio/orders":
        return 200, {"orders": [{"order_id": "o1", "client_order_id": "c1", "remaining_count": 1, "status": "resting"}]}
    if path == "/portfolio/fills":
        return 200, {"fills": [{"order_id": "o1", "count": 211, "is_taker": False}]}
    return 404, {}
d = vs.kalshi(call=fake)
ck("positions: zero positions dropped, event title added, account id dropped", d["kalshi_positions"]["positions"],
   [{"ticker": "KXNFLSPREAD-26DEC13LVKC-LV4", "position": 212, "event_title": "Las Vegas at Kansas City"}])
ck("open orders and fills complete", (d["kalshi_open_orders"]["complete"], d["kalshi_fills"]["complete"]), (True, True))
ck("fills keep is_taker (resting vs crossing)", d["kalshi_fills"]["fills"][0]["is_taker"], False)

# Dec 12: complete means the read finished, never "the whole account" - every file states its scope
ck("Kalshi open orders carry an explicit, unproven scope", (d["kalshi_open_orders"]["account_wide"],
   bool(d["kalshi_open_orders"]["scope"])), (None, True))

# Polymarket US positions (Dec 12): GET only, unreadable is never 'nothing held', a paged reply is never 'all'
ck("PMUS unreadable is INCOMPLETE", vs.pmus(call=lambda m, p: (500, {}))["pmus_positions"]["complete"], False)
ck("PMUS raising call is INCOMPLETE", vs.pmus(call=lambda m, p: 1 / 0)["pmus_positions"]["complete"], False)
pm = vs.pmus(call=lambda m, p: (200, {"positions": {"aec-nfl-lv-kc": {"netPosition": 5, "user_id": "x"}}}))["pmus_positions"]
ck("PMUS dict positions become rows, account id dropped", (pm["complete"], pm["positions"]),
   (True, [{"netPosition": 5, "market_slug": "aec-nfl-lv-kc"}]))
ck("PMUS: no open-orders read, said so", pm["open_orders_covered"], False)
ck("PMUS list positions complete", vs.pmus(call=lambda m, p: (200, {"positions": [{"a": 1}]}))["pmus_positions"]["complete"], True)
ck("PMUS reply with a cursor is page 1, not all",
   vs.pmus(call=lambda m, p: (200, {"positions": [{"a": 1}], "nextCursor": "abc"}))["pmus_positions"]["complete"], False)
ck("PMUS reply with eof=false is page 1, not all",
   vs.pmus(call=lambda m, p: (200, {"positions": [], "eof": False}))["pmus_positions"]["complete"], False)
ck("PMUS reply with eof=true is complete",
   vs.pmus(call=lambda m, p: (200, {"positions": [], "eof": True}))["pmus_positions"]["complete"], True)

# unchanged content is not rewritten (the registry repo is near its size quota)
import registry as rg
_rj, _pj = rg.read_json, rg.put_json
puts = []
try:
    doc = {"venue": "kalshi", "complete": True, "why": None, "orders": []}
    rg.read_json = lambda p, timeout=15: (dict(doc, updated_utc="2026-12-12T00:00:00Z"), None)
    rg.put_json = lambda p, b, m: puts.append(p) or True
    ck("unchanged snapshot is not rewritten", vs.publish({"kalshi_open_orders": dict(doc)}), (0, 1, 0))
    ck("a changed snapshot is rewritten", vs.publish({"kalshi_open_orders": dict(doc, orders=[{"order_id": "o9"}])}), (1, 0, 0))
finally:
    rg.read_json, rg.put_json = _rj, _pj

print(f"\nPASS {len(OK)}   FAIL {len(BAD)}")
sys.exit(1 if BAD else 0)
