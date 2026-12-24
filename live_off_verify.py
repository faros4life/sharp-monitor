#!/usr/bin/env python3
"""LIVE-OFF VERIFICATION - READ ONLY (Dec 21, 2026; Peter: "Verify every live execution switch is off, including resting
and replacement orders. Report any outstanding unfilled orders and existing filled exposure. Preserve all data and paper
tracking. Nothing reactivates without my explicit approval.")

Every venue call is a GET. Nothing is placed, amended or cancelled, and no switch is changed (Claude cannot write repo
variables). Public log: switch states and COUNTS only. Order and position details go to Peter by private email.
"""
import json
import os
import sys
from datetime import datetime, timezone

SWITCHES = ["EXEC_LIVE", "EXEC_12K_LIVE", "EXEC_BM1_LIVE", "EXEC_MISPRICE_LIVE", "EXEC_BOARD_LIVE", "EXEC_DOGS_LIVE", "EXEC_R1_LIVE",
            "EXEC_NCS_LIVE", "EXEC_REST_BOOKS", "EXEC_LIVE_BOOKS", "BM_LIVE", "STEAM_HR_OVERS_LIVE", "STEAM_HR_SPREADS_LIVE",
            "STEAM_HR_UNDERS_110_LIVE", "STEAM_HR_UNDERS_LIVE", "STEAM_NFL_OVERS_LIVE", "STEAM_PX_SPREADS_LIVE"]
OFF = ("", "off", "0", "false", "no")


def switches():
    out = {k: (os.environ.get("V_" + k) or "").strip() for k in SWITCHES}
    master = out["EXEC_LIVE"].lower()
    print(f"MASTER EXEC_LIVE: {'OFF' if master in OFF else 'ON  <-- the bot CAN place real orders'}")
    for k in SWITCHES[1:]:
        v = out[k]
        print(f"  {k}: {v if v else '(unset)'}")
    return out, master in OFF


def kalshi_resting():
    import kalshi_open_orders as ko
    orders, why = ko.list_resting()
    if orders is None:
        print("Kalshi resting orders: UNKNOWN -", why)
        return None
    print(f"Kalshi resting orders: {len(orders)}")
    return [{"ticker": o.get("ticker"), "side": o.get("side"), "action": o.get("action"),
             "price": o.get("yes_price_dollars") or o.get("yes_price") or o.get("no_price_dollars") or o.get("no_price"),
             "remaining": o.get("remaining_count_fp") or o.get("remaining_count"), "expires": o.get("expiration_time"),
             "client_id": o.get("client_order_id"), "created": o.get("created_time")} for o in orders]


def pm_resting():
    import book_live
    if not os.environ.get("PMUS_KEY_ID"):
        print("Polymarket US open orders: UNKNOWN - no key"); return None
    for path in ("/v1/orders/open",):
        try:
            st, d = book_live._pm_call("GET", path)
        except Exception as ex:
            print(f"Polymarket US open orders: UNKNOWN - {type(ex).__name__}"); return None
        lst = d.get("orders") if isinstance(d, dict) else d
        if st == 200 and isinstance(lst, list):
            print(f"Polymarket US open orders: {len(lst)}")
            return lst
    print("Polymarket US open orders: UNKNOWN - unreadable"); return None


def px_open():
    """ProphetX: trades whose stake is not fully matched and not settled/cancelled = an order still working."""
    try:
        import px_live
        if not (px_live.ACCESS and px_live.SECRET and px_live.login()):
            print("ProphetX open orders: UNKNOWN - trading login failed"); return None, None
        tr = px_live.trades()
    except Exception as ex:
        print(f"ProphetX open orders: UNKNOWN - {type(ex).__name__}"); return None, None
    done = ("settled", "cancel", "void")
    live = [t for t in tr if not any(w in str(t.get("status") or "").lower() for w in done)]
    working = [t for t in live if str(t.get("matching_status") or "").lower() not in ("fully_matched", "")]
    print(f"ProphetX open orders (unmatched stake): {len(working)} | trades not settled: {len(live)}")
    return working, live


def novig_orders():
    import registry
    d, why = registry.read_json("snapshot/novig_open_orders.json")
    if not isinstance(d, (dict, list)):
        print("Novig open orders: UNKNOWN -", why); return None
    rows = d.get("orders") if isinstance(d, dict) else d
    rows = rows if isinstance(rows, list) else list((d.get("orders") or {}).values()) if isinstance(d.get("orders"), dict) else []
    working = [o for o in rows if str(o.get("status") or "").upper() in ("OPEN", "RESTING", "PARTIALLY_FILLED", "WORKING", "PENDING")]
    asof = d.get("as_of") or d.get("updated_utc") or d.get("generated_utc") if isinstance(d, dict) else None
    print(f"Novig open orders (runner snapshot{' ' + str(asof) if asof else ''}): {len(working)} working of {len(rows)} tracked")
    return {"as_of": asof, "working": working}


def exposure():
    import executor as ex
    import positions
    out = {}
    nv = ex.novig_positions()
    print("Novig filled positions: " + (str(len(nv)) if nv is not None else f"UNKNOWN ({ex._NVERR.get('why')})"))
    out["novig"] = nv
    held = positions.all_positions()
    for b, v in held.items():
        print(f"{b} filled positions: " + (str(len(v)) if v is not None else f"UNKNOWN ({positions.WHY.get(b, '?')})"))
        out[b] = v
    try:
        d = positions._kalshi_get("/portfolio/balance")
        out["kalshi_balance_raw"] = {k: d.get(k) for k in ("balance", "portfolio_value") if k in d}
    except Exception:
        pass
    return out


def main():
    sw, master_off = switches()
    res = {"kalshi_resting": kalshi_resting(), "pm_open": pm_resting()}
    res["px_working"], px_live_trades = px_open()
    res["novig"] = novig_orders()
    res["exposure"] = exposure()
    unknown = [k for k in ("kalshi_resting", "pm_open", "px_working", "novig") if res[k] is None]
    print("VERDICT: " + ("master switch OFF" if master_off else "MASTER SWITCH ON") +
          (f"; UNREADABLE: {', '.join(unknown)} (unknown is not 'nothing open')" if unknown else "; every order list read"))
    body = ("LIVE-OFF VERIFICATION (read-only, nothing changed) " + datetime.now(timezone.utc).strftime("%Y-%m-%d %H:%M UTC") +
            "\n\nSWITCHES\n" + "\n".join(f"{k}: {v or '(unset)'}" for k, v in sw.items()) +
            "\n\nOPEN / UNFILLED ORDERS\n" + json.dumps({k: res[k] for k in ("kalshi_resting", "pm_open", "px_working", "novig")},
                                                     indent=1, default=str)[:200000] +
            "\n\nFILLED EXPOSURE (open positions by book)\n" + json.dumps(res["exposure"], indent=1, default=str)[:200000] +
            "\n\nProphetX unsettled trades\n" + json.dumps(px_live_trades, indent=1, default=str)[:100000] +
            "\n\nEpaminondas Goranites\nSent by Claude")
    try:
        import executor as ex
        ex.send("LIVE-OFF verification - orders and exposure (private)", body)
        print("details emailed: ok")
    except Exception as e:
        print(f"details email FAILED ({type(e).__name__})")
    return 0


if __name__ == "__main__":
    sys.exit(main())
