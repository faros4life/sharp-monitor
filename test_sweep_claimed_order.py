"""Dec 16 (Peter, "fix"): the intent sweep added a SECOND ledger leg for a Novig order that already had its own
dispatched leg (claimed_by = the venue order id), e.g. Calgary/Buffalo and Denver/Portland, so a play read twice its
real exposure and a legitimate remainder was refused. The real sweep() over a production-shaped row and leg."""
import os
os.environ.pop("EXEC_UNIT_LEDGER", None)
import review_intents as RI

OID = "d7145a22-e2ff-4e37-8e1b-f77134ba1eef"
ROW = {"key": "rule|NHL|Calgary vs Buffalo|side|Buffalo", "source": "rules", "client_id": OID,
       "decided_utc": "2026-12-15T17:20:00Z", "start_utc": "2026-12-16T00:00:00Z",
       "play": {"sport": "NHL", "game": "Calgary vs Buffalo", "bet": "Buffalo -1.5 (+173)"},
       "live_order": {"order_id": OID, "book": "novig", "asked_stake": 100.0, "client_id": OID, "status": "placed",
                      "resting": True, "limit": 173, "avg_price": 173}}
LEG = {"key": "nhl|calgary vs buffalo|side|buffalo", "leg_id": "rest_bid|NHL|Calgary vs Buffalo|side|Buffalo|None|173",
       "order_id": "rest_bid|NHL|Calgary vs Buffalo|side|Buffalo|None|173", "claimed_by": OID, "status": "open",
       "asked_stake": 100.0, "american": 173, "unit": 100.0, "dispatched": True, "actor": "sharp-monitor:rest_bid:novig"}


class Store:
    def __init__(self, legs):
        self.state = {"seeded": True, "legs": list(legs)}

    def read(self):
        return dict(self.state), 1

    def write(self, st, v):
        self.state = st
        return True


bad = []
c0 = RI.sweep(Store([]), [ROW], write=False)
if c0.get("added") != 1:
    bad.append(f"control: with no ledger leg the order must be swept in once (got {c0})")
c1 = RI.sweep(Store([LEG]), [ROW], write=False)
if c1.get("added") != 0:
    bad.append(f"an order whose own dispatched leg claimed it must NOT be added again (got {c1})")
other = dict(LEG, claimed_by="some-other-order")
c2 = RI.sweep(Store([other]), [ROW], write=False)
if c2.get("added") != 1:
    bad.append(f"a leg claimed by a DIFFERENT order must not hide this one (got {c2})")
swept = dict(LEG, claimed_by="sweep", order_id="novig|x", leg_id="sweep|novig|x")
c3 = RI.sweep(Store([swept]), [ROW], write=False)
if c3.get("added") != 1:
    bad.append(f"a sweep leg (claimed_by 'sweep') is not a claim by this order (got {c3})")
for b in bad:
    print("FAIL", b)
print("PASS" if not bad else f"{len(bad)} failed", "- sweep recognises the leg that claimed the order")
raise SystemExit(1 if bad else 0)
