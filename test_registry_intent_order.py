"""Dec 7: an intent row written after its confirmed order row must not demote the confirmed order (registry.put_rows).
OFFLINE: _commit runs the merge on an in-memory store."""
import os, sys, copy
sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
import registry

OK, BAD = [], []


def ok(name, cond, got=""):
    (OK if cond else BAD).append(name)
    print(("PASS  " if cond else "FAIL  ") + name + ("" if cond else f"   got: {got}"))


STORE = {"orders": []}
registry._commit = lambda merge, tries=4: (merge(STORE), True)[1]
CID = "9043d5932c8c40e3"
INTENT = {"client_id": CID, "decided_utc": "2026-12-04T16:31:26Z", "intent": True, "key": "rule|NBA|X @ Y|total|UNDER",
          "live_order": {"asked_stake": 300.0, "book": "prophetx", "client_id": CID, "intent": True,
                         "order_id": "intent-" + CID, "status": "placed"}}
CONF = {"client_id": CID, "decided_utc": "2026-12-04T16:31:50Z", "key": "rule|NBA|X @ Y|total|UNDER", "journal": True,
        "live_order": {"asked_stake": 300.0, "book": "prophetx", "client_id": CID, "filled_stake": 300.0,
                       "order_id": "partner_2256", "status": "placed"}}


def leg():
    return (STORE["orders"][0].get("live_order") or {}) if STORE["orders"] else {}


STORE["orders"] = []
registry.put_rows([copy.deepcopy(CONF)]); registry.put_rows([copy.deepcopy(INTENT)])
ok("confirmed first, intent after: the confirmed leg stays (the Dec 7 block)",
   len(STORE["orders"]) == 1 and leg().get("order_id") == "partner_2256" and not leg().get("intent"), STORE)
STORE["orders"] = []
registry.put_rows([copy.deepcopy(INTENT)]); registry.put_rows([copy.deepcopy(CONF)])
ok("intent first, confirmed after: confirmed wins (unchanged)",
   len(STORE["orders"]) == 1 and leg().get("order_id") == "partner_2256" and not leg().get("intent"), STORE)
registry.put_rows([copy.deepcopy(INTENT)])
ok("...and a later intent re-write still cannot demote it (row-level intent flag left by the merge is ignored)",
   leg().get("order_id") == "partner_2256" and not leg().get("intent"), STORE)
STORE["orders"] = []
registry.put_rows([copy.deepcopy(CONF), copy.deepcopy(INTENT)])
ok("both in one batch, intent last: confirmed stays", leg().get("order_id") == "partner_2256")
STORE["orders"] = []
registry.put_rows([copy.deepcopy(INTENT)])
ok("an intent alone is stored as an intent (an unconfirmed order still blocks)", leg().get("intent") is True)
v = dict(copy.deepcopy(INTENT), voided=True)
registry.put_rows([v])
ok("an intent may still update an intent (a void lands)", STORE["orders"][0].get("voided") is True)

print(f"\n{len(OK)} passed, {len(BAD)} failed")
sys.exit(1 if BAD else 0)
