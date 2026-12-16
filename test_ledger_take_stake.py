"""Dec 16 (Peter, "fix it"): the non-BM1 live_order_other path reserved the whole unit (lv risk) while the order asked
only the ladder's stake, so a $9.90 Novig take on Lane 1 Cavaliers @ Magic Under blocked the remainder's resting bid
("0.0000u free"). Both branches must reserve what the order actually asks."""
import re

src = open("executor.py").read()
seg = src[src.index("RESERVE WHAT THIS ORDER ACTUALLY ASKS"):]
seg = seg[:seg.index('lv["_ledger_grant"] = _lo')]
calls = re.findall(r'_unit_ledger_guard\(r, "live_order_other", book[^)]*\)', seg)
assert len(calls) == 2, calls
for c in calls:
    assert "stake=stake" in c, f"live_order_other reservation must pass the order's own stake: {c}"
print("ok: both live_order_other reservations pass the order's actual stake")
