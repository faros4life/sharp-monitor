#!/usr/bin/env python3
"""
ProphetX PRODUCTION price-format health check (Dec 18, 2026; Peter: "GO on the read-only daily price-format health
check"). READ-ONLY: login + get_sport_events + get_markets with the market-data keys - the same calls liquidity_monitor
makes every run. It never submits, cancels or reads orders, trades or balances. Log: type and range of the price field
only, no amounts.

Why: on Dec 18 the ProphetX SANDBOX quoted probabilities (0-1, "$0.0001 grid") while production and the docs still use
American odds, and our live order code (px_live.place) sends integer American odds. If production switches, every
ProphetX order would be refused as invalid_price - safe, but silent. This catches the switch before a live order does.

Two states, two remedies (CLAUDE.md: never collapse them):
  FORMAT CHANGED  (prices read, not American odds) -> immediate ntfy + Telegram alert to Peter, job FAILS
  UNREADABLE      (login or market reads failed / no prices) -> job FAILS, no format alert; workflow_watch escalates
                   a repeat, as for any scheduled job
"""
import os
import sys

import liquidity_monitor as lm

PROD_BASE = "https://cash.api.prophetx.co/partner"


def classify(prices):
    """'AMERICAN' | 'PROBABILITY' | 'MIXED' | 'NONE' from a list of raw price values."""
    nums = []
    for p in prices:
        try:
            nums.append(float(p))
        except (TypeError, ValueError):
            return "MIXED"
    if not nums:
        return "NONE"
    if all(abs(v) >= 100 and float(v).is_integer() for v in nums):
        return "AMERICAN"
    if all(0 < v < 1 for v in nums):
        return "PROBABILITY"
    return "MIXED"


def sample(base, access, secret, max_levels=150):
    lm.PX_BASE = base
    lm._PXT["token"] = None
    d = lm.px_call("/auth/login", {"access_key": access, "secret_key": secret})
    lm._PXT["token"] = (d.get("data") or {}).get("access_token")
    if not lm._PXT["token"]:
        raise RuntimeError("login returned no token")
    prices = []
    for tid in (132, 109, 31):
        try:
            evs = (lm.px_call(f"/mm/get_sport_events?tournament_id={tid}").get("data") or {}).get("sport_events") or []
        except Exception:
            continue
        for e in [x for x in evs if (x.get("status") or "not_started") == "not_started"][:3]:
            try:
                mk = lm.px_call(f"/v4/mm/get_markets?event_id={e['event_id']}").get("data")
            except Exception:
                continue
            mks = mk if isinstance(mk, list) else ((mk or {}).get("markets") or (mk or {}).get(str(e["event_id"])) or [])
            for m in mks:
                for levels in m.get("selections") or []:
                    prices += [x["price"] for x in levels or [] if x.get("price") is not None]
        if len(prices) >= max_levels:
            break
    return prices


def alert(title, body):
    try:
        import px_live
        px_live.push(title, body, "rotating_light")
    except Exception as ex:
        print(f"alert could not be sent ({type(ex).__name__})")


def main():
    try:
        prices = sample(PROD_BASE, lm.PX_ACCESS, lm.PX_SECRET)
    except Exception as ex:
        print(f"PRODUCTION market data: UNREADABLE ({type(ex).__name__}) - format unknown today")
        return 2
    fmt = classify(prices)
    nums = [float(p) for p in prices if isinstance(p, (int, float))]
    rng = f"min {min(nums)}, max {max(nums)}" if nums else "no numeric prices"
    print(f"PRODUCTION market data: {len(prices)} price levels, json type {sorted({type(p).__name__ for p in prices})}, "
          f"{rng} -> {fmt}")
    if fmt == "NONE":
        print("PRODUCTION market data: UNREADABLE (no prices listed) - format unknown today")
        return 2
    if fmt != "AMERICAN":
        alert("ProphetX PRICE FORMAT CHANGED",
              f"Production market data now reads as {fmt} ({rng}), not American odds. Live ProphetX orders send "
              "American odds and would be refused as invalid_price. No orders were touched; check before the next play.")
        print("FORMAT CHANGED - alert sent")
        return 1
    print("OK: production still quotes American odds, matching px_live order prices.")
    sb = os.environ.get("PX_SANDBOX_BASE", "")
    if sb and os.environ.get("PX_SANDBOX_ACCESS_KEY"):
        try:
            sp = sample(sb, os.environ["PX_SANDBOX_ACCESS_KEY"], os.environ.get("PX_SANDBOX_SECRET_KEY", ""), 60)
            print(f"(info) SANDBOX market data reads as {classify(sp)} - not used by any live order")
        except Exception as ex:
            print(f"(info) sandbox unreadable ({type(ex).__name__})")
    return 0


if __name__ == "__main__":
    sys.exit(main())
