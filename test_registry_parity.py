#!/usr/bin/env python3
"""Registry parity (Dec 9, Gmail plan step 2): every way the store can disagree with Gmail is caught; the normal
ones (a newer fill, an intent superseded by its order) are not failures. Pure, synthetic rows."""
import registry_parity as rp

OK, BAD = [], []


def ck(name, got, want):
    (OK if got == want else BAD).append(name)
    print(("  ok   " if got == want else "  FAIL ") + f"{name}: got {got!r} want {want!r}")


CUT = "2026-12-05"


def row(cid, day="2026-12-07", book="novig", asked=300.0, filled=300.0, intent=False, oid="o1"):
    lo = {"client_id": cid, "order_id": oid, "book": book, "asked_stake": asked, "filled_stake": filled, "status": "placed"}
    if intent:
        lo = {"client_id": cid, "order_id": "intent-" + cid, "book": book, "asked_stake": asked, "intent": True}
    return {"key": "NBA|A @ B|total|UNDER", "decided_utc": day + "T12:00:00Z", "live_order": lo}


def run(gmail, store):
    exp = rp.expected_store(gmail)
    stored = [dict(r, _rid=rp.registry._rid(r)) for r in store]
    res = rp.compare(exp, stored, CUT)
    return rp.verdict(res), {k: len(v) for k, v in res.items() if v}


ck("identical -> PASS", run([row("a")], [row("a")]), ("PASS", {}))
ck("an order Gmail has and the store lacks -> FAIL (undercount)", run([row("a"), row("b", oid="o2")], [row("a")]),
   ("FAIL", {"MISSING": 1}))
ck("store asked stake lower than Gmail's -> FAIL", run([row("a")], [row("a", asked=200.0)]), ("FAIL", {"STAKE_LOWER": 1}))
ck("store filled stake lower than Gmail's -> FAIL", run([row("a", filled=300.0)], [row("a", filled=100.0)]),
   ("FAIL", {"STAKE_LOWER": 1}))
ck("store filled stake HIGHER (a fill landed after the email) -> PASS, reported", run([row("a", filled=100.0)],
   [row("a", filled=300.0)]), ("PASS", {"NEWER_FILL": 1}))
ck("different venue -> FAIL", run([row("a")], [row("a", book="kalshi")]), ("FAIL", {"BOOK_OR_ID": 1}))
ck("store has an order no email carries -> PASS, reported", run([row("a")], [row("a"), row("z", oid="o9")]),
   ("PASS", {"EXTRA": 1}))
ck("intent then confirmed in Gmail, store holds the confirmed -> PASS",
   run([row("a", intent=True), row("a")], [row("a")]), ("PASS", {}))
ck("confirmed then a late intent email: never demoted, same as the store -> PASS",
   run([row("a"), row("a", intent=True)], [row("a")]), ("PASS", {}))
ck("the window's edge day is not compared (pruning makes it noisy)", run([row("a", day=CUT)], []), ("PASS", {}))
ck("rows without a money identity (SKIPs) are ignored", run([{"key": "x", "decided_utc": "2026-12-07T00:00:00Z"}], []),
   ("PASS", {}))
try:
    rp.put_private(rp.registry.PATH, {})
    ck("refuses to write the bot's registry", False, True)
except ValueError:
    ck("refuses to write the bot's registry", True, True)

print(f"\nPASS {len(OK)}   FAIL {len(BAD)}")
raise SystemExit(1 if BAD else 0)
