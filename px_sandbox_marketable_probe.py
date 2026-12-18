#!/usr/bin/env python3
"""
ProphetX SANDBOX marketable-price probe (Dec 18, 2026; Peter: "GO - practice environment only").
Practice money only: refuses to run unless PX_BASE is the sandbox. Nothing here is imported by any production job.

At the BEST offered price on one moneyline (a price that WOULD take liquidity):
  1. ALO (post-only), 1.0 unit: expected to be refused/cancelled ("post-only order would have taken liquidity"),
     with nothing filled.
  2. CONTROL - ordinary limit (no order_strategy) at the same price, for MORE than is offered there, so part fills
     (taker) and the rest should rest: read back quantity / open quantity / matching and status, sum the trades on this
     order (filled quantity, fee), hold HOLD_S seconds (in case a sandbox maker hits the remainder), cancel the
     remainder by id (never cancel-all) and read the final status.
Practice-money amounts are printed; nothing here is real money.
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
EXTRA = float(os.environ.get("EXTRA", "") or "5")
MAX_AVAIL = float(os.environ.get("MAX_AVAIL", "") or "200")   # keep the control small: practice money, but tidy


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


def best_level(m):
    for levels in m.get("selections") or []:
        lv = [x for x in levels or [] if x.get("price") is not None and 1 <= float(x.get("value") or 0) <= MAX_AVAIL]
        if lv:
            return min(lv, key=lambda x: float(x["price"]))   # cheapest probability = best price for the buyer
    return None


def find(obj, oid):
    if isinstance(obj, dict):
        if str(obj.get("order_id") or obj.get("id") or "") == str(oid) and ("status" in obj):
            return obj
        for v in obj.values():
            r = find(v, oid)
            if r:
                return r
    elif isinstance(obj, list):
        for v in obj:
            r = find(v, oid)
            if r:
                return r
    return None


KEYS = ("status", "matching_status", "quantity", "open_quantity", "matched_quantity", "unmatched_quantity",
        "filled_quantity", "price", "order_strategy", "cancel_reason", "reason", "wipe_reason")


def read(oid):
    st, r = call(f"/v4/mm/get_order/{oid}")
    o = find(r, oid) if isinstance(r, dict) else None
    return {k: o.get(k) for k in KEYS if o and k in o} if o else {"read": f"HTTP {st} {str(r)[:120]}"}


def fills(oid):
    st, tr = call("/v4/mm/get_trades")
    ts = [t for t in (((tr or {}).get("data") or {}).get("trades") or [] if isinstance(tr, dict) else [])
          if str(t.get("order_id")) == str(oid)]
    return {"trades": len(ts), "qty": round(sum(float(t.get("quantity") or 0) for t in ts), 4),
            "fee": round(sum(float(t.get("fee") or 0) for t in ts), 4),
            "prices": sorted({t.get("price") for t in ts}, key=str), "fields": sorted(ts[0]) if ts else []}


def submit(strike, price, qty, strategy=None):
    ext = str(uuid.uuid4())
    order = {"external_id": ext, "strike_id": strike, "price": price, "quantity": qty}
    if strategy:
        order["order_strategy"] = strategy
    st, resp = call("/v4/mm/submit_order", order)
    o = (((resp or {}).get("data") or {}).get("order") or {}) if isinstance(resp, dict) else {}
    oid = o.get("order_id") or o.get("id")
    echo = {k: o.get(k) for k in KEYS if k in o}
    print(f"   submit {strategy or 'no order_strategy'} price {price} qty {qty} -> HTTP {st} {json.dumps(echo)}"
          + ("" if isinstance(resp, dict) else f" error {str(resp)[:250]}"))
    return ext, oid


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
                b = best_level(m)
                if b and b.get("strike_id"):
                    pick = (e, b)
                    break
            if pick:
                break
        if pick:
            break
    if not pick:
        sys.exit("No sandbox moneyline with a small best level right now. Try again later.")
    e, b = pick
    price, avail = b["price"], float(b.get("value") or 0)
    print(f"Game: {e.get('name')} | '{b.get('name')}' best offered price {price} with {avail:g} available there")

    print("1) ALO at the marketable price (expected: refused / cancelled, nothing filled)")
    ext, oid = submit(b["strike_id"], price, 1.0, "ALO")
    alo = {}
    if oid:
        time.sleep(5)
        alo = {"order": read(oid), "fills": fills(oid)}
        print(f"   read back: {json.dumps(alo)}")
        if (alo["order"].get("status") or "") == "open":
            st, r = call("/v4/mm/cancel_order", {"external_id": ext, "order_id": oid})
            print(f"   (ALO was still open - cancelled: HTTP {st})")

    want = round(avail + EXTRA, 2)
    print(f"2) CONTROL ordinary limit at the same price for {want:g} ({avail:g} offered + {EXTRA:g}): expect partial fill + rest")
    ext, oid = submit(b["strike_id"], price, want)
    ctl = {}
    if oid:
        time.sleep(6)
        ctl["after_5s"] = {"order": read(oid), "fills": fills(oid)}
        print(f"   read back 5s: {json.dumps(ctl['after_5s'])}")
        time.sleep(HOLD_S)
        ctl["after_hold"] = {"order": read(oid), "fills": fills(oid)}
        print(f"   read back {HOLD_S + 6}s: {json.dumps(ctl['after_hold'])}")
        st, r = call("/v4/mm/cancel_order", {"external_id": ext, "order_id": oid})
        print(f"   cancel remainder -> HTTP {st}: {json.dumps(r)[:200] if isinstance(r, dict) else str(r)[:200]}")
        time.sleep(5)
        ctl["final"] = {"order": read(oid), "fills": fills(oid)}
        print(f"   final: {json.dumps(ctl['final'])}")
    print("RESULT " + json.dumps({"alo": alo, "control": ctl}))
    print("Done. Sandbox only; no real money; only this run's order ids were cancelled (never cancel-all).")


if __name__ == "__main__":
    main()
