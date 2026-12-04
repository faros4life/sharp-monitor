#!/usr/bin/env python3
"""A play refused before submission can be retried at the same price (Peter, Nov 29). OFFLINE.

MEASURED: Lane 1 Titans/Jaguars Under 48.5 -120. The 8:57 attempt was refused by the daily stop and
its leg voided; the 8:58 retry reserve()d onto that SAME deterministic leg id, got the dead leg back
as an idempotent grant, and authorize() refused it: "reservation is no longer active (status void)".
"""
import sys
import review_unit_reservation as R

OK, BAD = [], []
def ck(n, got, want):
    (OK if got == want else BAD).append(n); print(("  ok   " if got == want else "  FAIL ") + f"{n}: got {got!r} want {want!r}")

class Store:
    def __init__(self, legs): self.state, self.version = {"seeded": True, "legs": legs}, 1
    def read(self): return (self.state, self.version)
    def write(self, new, v): self.state, self.version = new, self.version + 1; return True

KEY = "nfl|tennessee titans @ jacksonville jaguars|total|under"
LID = "live_order|NFL|Tennessee Titans @ Jacksonville Jaguars|total|UNDER|48.5|-120"
dead = {"key": KEY, "leg_id": LID, "status": "void", "released": "never_submitted", "asked_stake": 360.0,
        "american": -120, "unit": 360.0, "order_id": LID, "actor": "sharp-monitor:live_order:prophetx"}

print("1. the defect, reproduced at the ledger")
s = Store([dict(dead)])
try:
    g = R.reserve(s, KEY, LID, 360.0, -120, 360.0, "sharp-monitor:live_order:prophetx")
    try:
        R.authorize(s, g, 360.0); outcome = "authorized"
    except Exception as e:
        outcome = type(e).__name__
except Exception as e:
    outcome = "reserve:" + type(e).__name__
ck("the old fixed id lands on the dead leg and is refused", outcome, "ReservationRefused")

print("2. a fresh per-attempt id is reservable and authorizable")
s = Store([dict(dead)])
g = R.reserve(s, KEY, LID + "|cid-new", 360.0, -120, 360.0, "sharp-monitor:live_order:prophetx")
try:
    R.authorize(s, g, 360.0); ok2 = True
except Exception:
    ok2 = False
ck("the void leg holds no capacity, so the full unit is available", ok2, True)

print("3. an OPEN prior still blocks - no double exposure")
s = Store([dict(dead, status="open", released=None)])
try:
    R.reserve(s, KEY, LID + "|cid-new", 360.0, -120, 360.0, "sharp-monitor:live_order:prophetx"); blocked = False
except R.ReservationRefused:
    blocked = True
ck("a second leg is refused while the first is live", blocked, True)

print("4b. BEHAVIOUR: the executor guard finds the dead leg through the store and suffixes the id (Dec 4)")
import types, executor as ex
calls = {}
class RStore(Store):
    pass
legs = [dict(dead, leg_id="live_order|K|U|223.5|103", key="nba|k|total|under")]
rs = RStore(legs)
fake_ri = types.SimpleNamespace(enabled=lambda: True, key_from_registry=lambda k: "nba|k|total|under",
    actor_for=lambda *a: "sharp-monitor:live_order:prophetx",
    guard_or_refuse=lambda store, key, lid, *a, **k: calls.setdefault("lid", lid))
fake_rs = types.SimpleNamespace(RegistryStore=lambda reg: rs)
sys.modules["review_integration"] = fake_ri; sys.modules["review_store_registry"] = fake_rs
sys.modules.setdefault("registry", types.SimpleNamespace())
ex._unit_ledger_mode = lambda: "on"
ex.derive_key = lambda p: "K|U"
ex._unit_ledger_sweep = lambda *a, **k: None
import review_intents as _rint; _rint.read_rows = lambda reg: []
ex._unit_ledger_matcher = lambda p, rows: None
r = {"live": {"line": 223.5, "shown": 103, "client_id": "cid9", "risk": 300, "unit": 300}, "play": {}}
ex._unit_ledger_guard(r, "live_order", "prophetx")
ck("retry after a void leg gets a fresh id", calls.get("lid"), "live_order|K|U|223.5|103|cid9")

print("4. the executor suffixes ONLY for a terminal prior")
src = open("executor.py").read()
i = src.find('_lid = f"{path}|{_id}"')
blk = src[i:i + 900]
ck("suffix gated on void/refused", '("void", "refused")' in blk, True)
ck("suffix requires a client id", 'lv.get("client_id")' in blk, True)
ck("the guard is called with the computed id", "guard_or_refuse(store, key, _lid," in src, True)
print(f"\nPASS {len(OK)}   FAIL {len(BAD)}")
sys.exit(1 if BAD else 0)
