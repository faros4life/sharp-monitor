#!/usr/bin/env python3
"""
ProphetX SANDBOX resting-order probe (Dec 18, 2026; Peter: "GO on the sandbox test only. Verify both resting methods,
confirm orders remain open, cancel them and verify cancellation. No real money, no production changes").
Practice money only: refuses to run unless PX_BASE is the sandbox. Nothing here is imported by any production job.

ProphetX's integration docs say a REST submit_order with NO order_strategy is a normal limit order that can rest, and
order_strategy "ALO" is post-only. Our Oct 31 probe only ever sent "limit" as a strategy NAME (rejected), never omitted it.

For each method (A: no order_strategy, B: ALO), at a price that cannot fill (far better than anything offered):
  1. submit 1.0 unit, print the response status
  2. read the order back at once and again after HOLD_S seconds: is it still on the book (status open)?
  3. cancel it by order_id + external_id (never cancel-all), then read back: is it canceled?
"""
import json
import os
import sys
import time
import uuid

import liquidity_monitor as lm

if "sandbox" not in lm.PX_BASE:
    sys.exit(f"REFUSING: PX_BASE is {lm.PX_BASE} - this probe only runs against the sandbox.")

HOLD_S = int(os.environ.get("HOLD_S", "") or "60")


def call(path, body=None):
    try:
        return 200, lm.px_call(path, body)
    except Exception as ex:
        code = getattr(ex, "code", "?")
        try:
            msg = ex.read().decode()[:300]
        except Exception:
            msg = str(ex)[:300]
        return code, msg


def levels_for(m):
    for levels in m.get("selections") or []:
        lv = [x for x in levels or [] if x.get("price") is not None and float(x.get("value") or 0) >= 1]
        if lv:
            return max(lv, key=lambda x: float(x["price"]))
    return None


def nofill(price):
    """A price far BETTER for the buyer than anything offered, so it cannot fill. Dec 18 run 50380234751: the sandbox
    now prices as a probability ("between 0 and 1 on the $0.0001 grid"), so a resting BUY that cannot fill is a much
    LOWER probability than the best offered: best minus 0.30, floored at 0.01. American odds are kept for the old format."""
    p = float(price)
    if 0 < p < 1:
        return round(max(0.01, p - 0.30), 4)
    return 300 if int(p) < 200 else int(p) + 200


def _find(obj, oid):
    """The order dict with this order_id anywhere in a response, else None."""
    if isinstance(obj, dict):
        if str(obj.get("order_id") or obj.get("id") or "") == str(oid) and ("status" in obj or "order_status" in obj):
            return obj
        for v in obj.values():
            r = _find(v, oid)
            if r:
                return r
    elif isinstance(obj, list):
        for v in obj:
            r = _find(v, oid)
            if r:
                return r
    return None


def read_back(oid):
    """(status, matching_status, route) of one order, trying the documented single-order route, then history."""
    for path in (f"/v4/mm/get_order?order_id={oid}", f"/v4/mm/get_order/{oid}", "/v4/mm/get_order_history",
                 "/v4/mm/get_order_history?limit=50"):
        st, r = call(path)
        if st != 200 or not isinstance(r, dict):
            continue
        o = _find(r, oid)
        if o:
            return o.get("status") or o.get("order_status"), o.get("matching_status"), path.split("?")[0]
    return None, None, "not found on any read route"


def probe(label, strategy, strike_id, price):
    ext = str(uuid.uuid4())
    order = {"external_id": ext, "strike_id": strike_id, "price": price, "quantity": 1.0}
    if strategy:
        order["order_strategy"] = strategy
    st, resp = call("/v4/mm/submit_order", order)
    o = (((resp or {}).get("data") or {}).get("order") or {}) if isinstance(resp, dict) else {}
    oid = o.get("order_id") or o.get("id")
    print(f"{label}: submit -> HTTP {st}, status={o.get('status')}, strategy={o.get('order_strategy')!r}"
          + ("" if isinstance(resp, dict) else f", error {str(resp)[:200]}"))
    if not oid:
        return {"method": label, "accepted": False}
    time.sleep(5)
    s1 = read_back(oid)
    print(f"   read back after 5s: status={s1[0]}, matching={s1[1]} ({s1[2]})")
    time.sleep(HOLD_S)
    s2 = read_back(oid)
    print(f"   read back after {HOLD_S + 5}s: status={s2[0]}, matching={s2[1]} ({s2[2]})")
    st, r = call("/v4/mm/cancel_order", {"external_id": ext, "order_id": oid})
    print(f"   cancel -> HTTP {st}: {json.dumps(r)[:200] if isinstance(r, dict) else str(r)[:200]}")
    time.sleep(5)
    s3 = read_back(oid)
    print(f"   read back after cancel: status={s3[0]}, matching={s3[1]} ({s3[2]})")
    return {"method": label, "accepted": True, "open_5s": s1[0], "open_hold": s2[0], "cancel_http": st,
            "after_cancel": s3[0]}


def main():
    st, d = call("/auth/login", {"access_key": lm.PX_ACCESS, "secret_key": lm.PX_SECRET})
    lm._PXT["token"] = ((d or {}).get("data") or {}).get("access_token") if isinstance(d, dict) else None
    if not lm._PXT["token"]:
        sys.exit(f"Sandbox login failed: HTTP {st}")
    print("Logged in to the SANDBOX (practice money).")
    pick = None
    for tid in (132, 109, 31, 27653):
        st, ev = call(f"/mm/get_sport_events?tournament_id={tid}")
        evs = ((ev or {}).get("data") or {}).get("sport_events") or [] if isinstance(ev, dict) else []
        for e in evs:
            if (e.get("status") or "not_started") != "not_started":
                continue
            st, mk = call(f"/v4/mm/get_markets?event_id={e['event_id']}")
            data = (mk or {}).get("data") if isinstance(mk, dict) else None
            mks = data if isinstance(data, list) else ((data or {}).get("markets") or (data or {}).get(str(e["event_id"])) or [])
            for m in mks:
                if (m.get("type") or "").lower() != "moneyline":
                    continue
                best = levels_for(m)
                if best and best.get("strike_id"):
                    pick = (e, best)
                    break
            if pick:
                break
        if pick:
            break
    if not pick:
        sys.exit("No sandbox moneyline with liquidity right now. Try again later.")
    e, best = pick
    price = nofill(best["price"])
    print(f"Game: {e.get('name')} | '{best.get('name')}' best offered {best['price']}; "
          f"resting test price {price} (cannot fill), 1.0 unit")
    out = [probe("A) no order_strategy (normal limit)", None, best["strike_id"], price),
           probe("B) order_strategy ALO (post-only)", "ALO", best["strike_id"], price)]
    print("RESULT " + json.dumps(out))
    print("Done. Sandbox only; no real money; only the two order ids above were cancelled (never cancel-all).")


if __name__ == "__main__":
    main()
