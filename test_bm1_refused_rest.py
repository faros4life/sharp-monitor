"""Dec 12 (Peter, 4:05 PM): BM1 Nashville ML was refused twice by the shared ledger before anything was sent
("stake 162.18 exceeds the reserved 156.0") and no bid followed. Two fixes, both tested here:
  1. a BM1 take refused BEFORE ANY VENUE CALL falls back to the normal BM1 Novig bid (rest_wanted -> rest_bid);
     a refusal from the venue itself still never rests;
  2. the take's contract count is cut to what the reservation covers at the alert-price limit."""
import executor as ex

FAIL = []


def ok(name, cond, extra=""):
    print(("PASS  " if cond else "FAIL  ") + name + (f"  [{extra}]" if (extra and not cond) else ""))
    if not cond:
        FAIL.append(name)


P = {"source": "bm1", "play_key": "bm1|NHL|Nashville Predators @ Seattle Kraken|side|Nashville Predators",
     "sport": "NHL", "game": "Nashville Predators @ Seattle Kraken", "bet": "Nashville Predators ML (-175)"}
_orig_live = ex.px_live.LIVE
ex.px_live.LIVE = True
_orig_rb = ex.REST_BOOKS
ex.REST_BOOKS = ("novig", "kalshi")


def r_with(order, lane="bm1", more=None):
    return {"play": dict(P, source=lane), "verdict": "WOULD PLACE", "books": {"novig": {}},
            "live": {"go": True, "lane": lane, "risk": 156.0, "order": order, "more": more or []}}


ledger = {"status": "refused", "reason": "shared ledger refused before submission (ReservationRefused: stake 162.18 "
                                         "exceeds the reserved 156.0 - not trimmed, refused)", "untransmitted": True}
ok("1a. BM1 take refused by the shared ledger before submission -> Novig bid", ex.rest_wanted(r_with(ledger)) is True)
ok("1b. BM1 take refused by the venue (no untransmitted mark) -> no bid",
   ex.rest_wanted(r_with({"status": "refused", "reason": "novig: REJECTED"})) is False)
ok("1c. a venue REJECTED status -> no bid", ex.rest_wanted(r_with({"status": "rejected"})) is False)
ok("1d. another lane's untransmitted refusal is unchanged (no bid)",
   ex.rest_wanted(r_with(dict(ledger), lane="rules")) is False)
ok("1e. if any later leg was placed or errored, no fallback bid",
   ex.rest_wanted(r_with(dict(ledger), more=[{"status": "error"}])) is False
   and ex.rest_wanted(r_with(dict(ledger), more=[{"status": "placed"}])) is False)

# the untransmitted mark is set by both pre-send refusal paths and by nothing else
ex.void_intent = lambda *a, **k: True
ex.tg_push = lambda *a, **k: None
ex.refusal_first = lambda *a, **k: False
o1 = ex.refuse_untransmitted(r_with({}), "ladder can't cover", book="novig")
o2 = ex.ledger_refusal(dict(r_with({}), live={"client_id": "abc", "lane": "bm1"}), RuntimeError("x"), "novig")
o3 = ex.refuse(r_with({}), "novig: REJECTED", book="novig")
ok("1f. refuse_untransmitted and ledger_refusal mark untransmitted; plain refuse() does not",
   o1.get("untransmitted") is True and o2.get("untransmitted") is True and "untransmitted" not in o3, (o1, o2, o3))

# 2. the reservation now covers what the order asks at its alert-price limit (count unchanged, Peter's Dec 10 GO)
from datetime import datetime, timedelta, timezone


class Sent(Exception):
    pass


CAP, GRD = {}, {}


def fake_place(outcome_id, limit_cost, qty, label="", ttl_ms=None, key=""):
    CAP.update(limit_cost=limit_cost, qty=qty)
    raise Sent()


def fake_guard(r, path, book=None, stake=None, shown=None, unit=None):
    GRD.update(path=path, stake=stake, shown=shown, unit=unit)
    return "grant"


ex.book_live.novig_place = fake_place
ex._unit_ledger_guard = fake_guard
ex._unit_ledger_consume = lambda g, s: s
ex.notify_once = lambda *a, **k: False
ex.tg = lambda *a, **k: True
ex.push = lambda *a, **k: True


def run(lane, alert_am, plan):
    CAP.clear(); GRD.clear()
    ex.book_live.plan = lambda *a, **k: plan
    pl = dict(P, source=lane, bet="Under 5.5 (-175)", start_utc=(datetime.now(timezone.utc) + timedelta(days=1)).strftime("%Y-%m-%dT%H:%M:%SZ"),
              bm1_alert_dec=ex._am_dec(alert_am), bm1_fair_dec=ex._am_dec(-167))
    rr = {"play": pl, "entry": {"price_after_fee": alert_am},
          "live": {"lane": lane, "book": "novig", "ids": {"outcome_id": "o1"}, "px": {"buy": [], "thr": alert_am},
                   "risk": 156.0, "line": 5.5, "shown": -156}}
    try:
        ex.live_order_other(rr)
    except Sent:
        pass
    return rr


run("bm1", -175, (0.609, 256))     # Nashville: best -156, alert -175, count sized at the best price
_asked = round(CAP.get("qty", 0) / 100 * CAP.get("limit_cost", 0), 2)
ok("2a. BM1 floor case reserves the stake the order asks at its limit (not lv risk 156)",
   GRD.get("stake") is not None and abs(GRD["stake"] - round(256 * CAP["limit_cost"], 2)) < 0.02, (GRD, CAP))
ok("2b. ...priced at the limit and against BM1's own unit", GRD.get("shown") == int(ex.lm.american(CAP["limit_cost"]))
   and GRD.get("unit") == ex.BM1_UNIT, GRD)
ok("2c. ...and within one unit by the ledger's own rule (gross win at minus money)",
   GRD["stake"] * 100 / abs(GRD["shown"]) / GRD["unit"] <= 1.0, GRD)
ok("2d. contract count unchanged (Dec 10 GO)", CAP.get("qty") == 256 * 100, CAP)
run("bm1", -150, (0.609, 256))     # best -156 is WORSE than the alert floor: no bump, the old call
# Dec 16 (Peter, "fix it"): without a floor bump the guard now reserves the stake the order asks (count x limit), not
# lv risk - the whole-unit reservation blocked Lane 1 Cavaliers @ Magic's remainder. Price and unit still come from lv.
_asked2 = round(256 * CAP["limit_cost"], 2)
ok("2e. without a floor bump the guard reserves the order's own stake (price and unit from lv)",
   GRD.get("stake") is not None and abs(GRD["stake"] - _asked2) < 0.02 and GRD.get("shown") is None and GRD.get("unit") is None, GRD)
run("rules", -175, (0.609, 256))
ok("2f. other lanes reserve the order's own stake too", GRD.get("stake") is not None and GRD.get("shown") is None, GRD)

ex.px_live.LIVE = _orig_live
ex.REST_BOOKS = _orig_rb
print(f"\n{'ALL PASS' if not FAIL else 'FAILED: ' + str(FAIL)}")
raise SystemExit(1 if FAIL else 0)
