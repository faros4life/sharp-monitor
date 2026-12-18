#!/usr/bin/env python3
"""
ProphetX PRODUCTION price-format check (Dec 18, 2026). READ-ONLY: login + get_sport_events + get_markets, the same
calls liquidity_monitor makes every run, with the market-data keys. It never submits, cancels or reads orders, trades
or balances. Prints only the TYPE and RANGE of the price field (and of the sandbox, if PX_SANDBOX_BASE is set), so we
know whether production quotes American odds (integers like -110/+120) or probabilities (0-1). No amounts.
"""
import json
import os
import sys
import urllib.request

import liquidity_monitor as lm


def sample(base, access, secret, label):
    lm.PX_BASE = base
    lm._PXT["token"] = None
    d = lm.px_call("/auth/login", {"access_key": access, "secret_key": secret})
    lm._PXT["token"] = (d.get("data") or {}).get("access_token")
    prices = []
    for tid in (132, 109, 31):
        try:
            evs = (lm.px_call(f"/mm/get_sport_events?tournament_id={tid}").get("data") or {}).get("sport_events") or []
        except Exception:
            continue
        for e in [x for x in evs if (x.get("status") or "not_started") == "not_started"][:3]:
            mk = lm.px_call(f"/v4/mm/get_markets?event_id={e['event_id']}").get("data")
            mks = mk if isinstance(mk, list) else ((mk or {}).get("markets") or (mk or {}).get(str(e["event_id"])) or [])
            for m in mks:
                for levels in m.get("selections") or []:
                    for x in levels or []:
                        if x.get("price") is not None:
                            prices.append(x["price"])
        if len(prices) > 50:
            break
    if not prices:
        print(f"{label}: no prices read")
        return
    nums = [float(p) for p in prices]
    kinds = sorted({type(p).__name__ for p in prices})
    fmt = ("PROBABILITY (0-1)" if all(0 < v < 1 for v in nums) else
           "AMERICAN ODDS" if all(abs(v) >= 100 for v in nums) else "MIXED/UNKNOWN")
    print(f"{label}: {len(prices)} price levels, json type {kinds}, min {min(nums)}, max {max(nums)} -> {fmt}; "
          f"examples {prices[:4]}")


if __name__ == "__main__":
    sample("https://cash.api.prophetx.co/partner", lm.PX_ACCESS, lm.PX_SECRET, "PRODUCTION market data")
    sb = os.environ.get("PX_SANDBOX_BASE", "")
    if sb and os.environ.get("PX_SANDBOX_ACCESS_KEY"):
        sample(sb, os.environ["PX_SANDBOX_ACCESS_KEY"], os.environ.get("PX_SANDBOX_SECRET_KEY", ""), "SANDBOX market data")
