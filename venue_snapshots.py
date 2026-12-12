#!/usr/bin/env python3
"""VENUE SNAPSHOTS for Muse's tracker reconcile - READ-ONLY (Peter, Dec 12 2026, 10:44 AM: "Muse has not seen fills.
Needs to update tracker from all exchanges").

Muse already reconciles the tracker every 30 minutes against the Novig snapshots in the private registry
(snapshot/novig_positions.json, novig_fills.json, ...). Kalshi and ProphetX published nothing Muse could read, so a
fill whose email never landed was invisible (Muse's VALUE LAB ask, Dec 12 10:42 AM). This writes, on the same pattern,
into the PRIVATE registry repo (faros4life/novig-runner):

  snapshot/kalshi_positions.json     every non-zero Kalshi position: ticker, event title, contracts (negative = NO),
                                     exposure, traded, realized result, fees paid - as Kalshi reports them
  snapshot/kalshi_open_orders.json   every RESTING Kalshi order: order / client order id, ticker, side, limit, contracts,
                                     filled, remaining, status, expiry, and the venue's own maker/taker fee fields
  snapshot/kalshi_fills.json         the latest 200 Kalshi fills: order id, ticker, side, contracts, price, is_taker,
                                     time (is_taker is what separates a resting fill from a crossing one)
  snapshot/prophetx_positions.json   every OPEN ProphetX bet: id, order id, matched time, odds, stake, fee, status,
                                     strike id, and the game / market / label from the strike cache when known
  snapshot/pmus_positions.json       Polymarket US positions (Dec 12), as the venue reports them
ProphetX and Polymarket US get no open-orders file: no open-orders read is built for either. Each file's "scope" and
"account_wide" fields say what it can and cannot see (Dec 12: complete means the read finished, not "whole account").

Each file carries "updated_utc" and "complete". A read that fails or does not finish is written as complete=false
with the reason - an unreadable venue is never published as "nothing held". A file is only rewritten when its content
changed (the registry repo is near its size quota). Every venue call is a GET (ProphetX: its login POST, then GETs).
Nothing is placed, changed or cancelled. Public log: counts only - amounts live in the private repo alone.
No keys and no account identifiers are written."""
import os
import sys
from datetime import datetime, timezone

DROP = ("user_id", "member_id", "account", "subaccount", "api_key", "key_id")


def _clean(d):
    return {k: v for k, v in (d or {}).items() if not any(x in str(k).lower() for x in DROP)}


def now_iso():
    return datetime.now(timezone.utc).isoformat(timespec="seconds").replace("+00:00", "Z")


# Dec 12 (Peter: "fix the open-order visibility gap for ALL exchanges"). Novig's open-orders listing proved to see
# the executor key's orders only - four resting orders Peter placed in the app were absent while the file said
# complete. complete=true here means "the read finished", NEVER "this is the whole account": each file says what it
# can see, and account_wide is True only where there is evidence, None where it is unproven, False where disproven.
SCOPE = {
    "kalshi_open_orders": "Kalshi GET /portfolio/orders?status=resting is an account (member) level route by the "
                          "venue's design, so it SHOULD list resting orders Peter places in the app as well as the "
                          "executor's. UNPROVEN: no app-placed resting order has been seen in this file yet, so "
                          "account_wide stays null until one is.",
    "prophetx_positions": "MATCHED bets only, account-wide (get_trades returns Peter's manual bets too - px_live "
                          "filters them out of the bot's daily stop for that reason). There is NO open-orders read: "
                          "an UNMATCHED order Peter rests in the ProphetX app is invisible here. The executor's own "
                          "ProphetX orders are fill-or-kill and never rest.",
    "pmus_positions": "Polymarket US positions from GET /v1/portfolio/positions. Whether the key sees the whole account "
                      "is unproven (account_wide null). There is NO open-orders read for this venue: a resting order "
                      "Peter places in the app is invisible until it fills and shows up as a position.",
}


def kalshi(call=None):
    """{name: document}. Each document is complete or carries why it is not."""
    import book_live
    call = call or book_live._k_call
    out = {}

    def paged(path, key, params, pages=10):
        rows, cursor = [], None
        for _ in range(pages):
            p = dict(params, **({"cursor": cursor} if cursor else {}))
            code, resp = call("GET", path, p)
            if code != 200 or not isinstance(resp, dict) or not isinstance(resp.get(key), list):
                return None, f"{path} unreadable (HTTP {code})"
            rows += resp[key]
            cursor = resp.get("cursor") or None
            if not cursor:
                return rows, None
        return None, f"{path} did not finish within {pages} pages"

    try:
        pos, why = paged("/portfolio/positions", "market_positions", {"limit": 200, "count_filter": "position"})
    except Exception as ex:
        pos, why = None, f"positions call failed ({type(ex).__name__})"
    titles = {}
    if pos is not None:
        keep = []
        for p in pos:
            q = p.get("position_fp") if p.get("position_fp") is not None else p.get("position")
            try:
                if not float(q or 0):
                    continue
            except (TypeError, ValueError):
                pass
            tk = str(p.get("ticker") or p.get("market_ticker") or "")
            ev = tk.rsplit("-", 1)[0]
            if ev and ev not in titles:
                try:
                    c, r = call("GET", f"/events/{ev}", {})
                    titles[ev] = ((r or {}).get("event") or {}).get("title") or "" if c == 200 else ""
                except Exception:
                    titles[ev] = ""
            keep.append(dict(_clean(p), event_title=titles.get(ev, "")))
        pos = keep
    out["kalshi_positions"] = {"venue": "kalshi", "complete": pos is not None, "why": why,
                               "positions": pos or []}

    try:
        orders, why = paged("/portfolio/orders", "orders", {"status": "resting", "limit": 200})
    except Exception as ex:
        orders, why = None, f"orders call failed ({type(ex).__name__})"
    out["kalshi_open_orders"] = {"venue": "kalshi", "complete": orders is not None, "why": why,
                                 "account_wide": None, "scope": SCOPE["kalshi_open_orders"],
                                 "orders": [_clean(o) for o in (orders or [])]}

    try:
        code, resp = call("GET", "/portfolio/fills", {"limit": 200})
        fills = resp.get("fills") if code == 200 and isinstance(resp, dict) and isinstance(resp.get("fills"), list) else None
        why = None if fills is not None else f"/portfolio/fills unreadable (HTTP {code})"
    except Exception as ex:
        fills, why = None, f"fills call failed ({type(ex).__name__})"
    out["kalshi_fills"] = {"venue": "kalshi", "complete": fills is not None, "why": why,
                           "fills": [_clean(f) for f in (fills or [])]}
    return out


def prophetx():
    import px_live
    try:
        if not (px_live.ACCESS and px_live.SECRET and px_live.login()):
            raise RuntimeError("login failed or no trading key")
        trades = px_live.trades()
        if trades is None:
            raise RuntimeError("trades unreadable")
    except Exception as ex:
        return {"prophetx_positions": {"venue": "prophetx", "complete": False, "why": str(ex)[:80], "bets": []}}
    DONE = ("profit", "loss", "win", "won", "lose", "lost", "push", "void", "refund", "cancel")
    open_ = [t for t in trades if not any(w in str(t.get("winning_status") or "").lower() for w in DONE)
             and not any(w in str(t.get("status") or "").lower() for w in ("settled", "cancel", "void"))]
    try:
        import registry as rg
        smap = rg.strike_map() or {}
    except Exception:
        smap = {}
    bets = []
    for t in open_:
        s = smap.get(str(t.get("strike_id"))) or {}
        bets.append(dict(_clean(t), game=s.get("game"), date=s.get("date"), market=s.get("mtype"), label=s.get("label")))
    return {"prophetx_positions": {"venue": "prophetx", "complete": True, "why": None, "account_wide": True,
                                   "open_orders_covered": False, "scope": SCOPE["prophetx_positions"], "bets": bets}}


def pmus(call=None):
    """Polymarket US positions (Dec 12, Peter: no PMUS coverage of any kind). One GET of /v1/portfolio/positions -
    the call balances.py has made in production since October. complete=true only when the body parses AND carries
    no paging marker: the route's paging is unmeasured, so a page-1-of-N is published as INCOMPLETE, never as all."""
    import book_live
    call = call or book_live._pm_call
    doc = {"venue": "polymarket_us", "complete": False, "why": None, "account_wide": None,
           "open_orders_covered": False, "scope": SCOPE["pmus_positions"], "positions": []}
    try:
        code, d = call("GET", "/v1/portfolio/positions")
    except Exception as ex:
        return {"pmus_positions": dict(doc, why=f"positions call failed ({type(ex).__name__})")}
    items = d.get("positions") if isinstance(d, dict) else d
    if isinstance(items, dict):
        items = [dict(v, market_slug=k) if isinstance(v, dict) else {"market_slug": k, "value": v} for k, v in items.items()]
    if code != 200 or not isinstance(items, list):
        return {"pmus_positions": dict(doc, why=f"/v1/portfolio/positions unreadable (HTTP {code})")}
    meta = d if isinstance(d, dict) else {}
    pager = [k for k, v in meta.items()
             if (k.lower() in ("cursor", "next", "nextcursor", "next_cursor", "nextpagetoken", "hasmore", "has_more")
                 and v not in (None, "", False)) or (k.lower() == "eof" and v is False)]
    rows = [_clean(x) for x in items if isinstance(x, dict)]
    if pager:
        return {"pmus_positions": dict(doc, why=f"response carries a paging marker ({pager[0]}); only page 1 read",
                                       positions=rows)}
    return {"pmus_positions": dict(doc, complete=True, positions=rows)}


def publish(docs):
    import registry as rg
    wrote = same = failed = 0
    for name, doc in docs.items():
        path = f"snapshot/{name}.json"
        body = {k: v for k, v in doc.items()}
        try:
            cur, _err = rg.read_json(path)
        except Exception:
            cur = None
        if isinstance(cur, dict) and {k: v for k, v in cur.items() if k != "updated_utc"} == body:
            same += 1
            continue
        body["updated_utc"] = now_iso()
        if rg.put_json(path, body, f"venue snapshot: {name}"):
            wrote += 1
        else:
            failed += 1
    return wrote, same, failed


def main():
    docs = {}
    if os.environ.get("KALSHI_KEY_ID") and os.environ.get("KALSHI_PRIVATE_KEY"):
        docs.update(kalshi())
    if os.environ.get("PROPHETX_TRADE_ACCESS_KEY"):
        docs.update(prophetx())
    if os.environ.get("PMUS_KEY_ID") and os.environ.get("PMUS_SECRET_KEY"):
        docs.update(pmus())
    for n, d in docs.items():
        rows = d.get("positions", d.get("orders", d.get("fills", d.get("bets", []))))
        print(f"{n}: {'complete' if d['complete'] else 'INCOMPLETE'} - {len(rows)} row(s)"
              + ("" if d["complete"] else " (reason in the private file)"))
    wrote, same, failed = publish(docs)
    print(f"published: {wrote} rewritten, {same} unchanged, {failed} failed")
    return 1 if failed else 0


if __name__ == "__main__":
    sys.exit(main())
