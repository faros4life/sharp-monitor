#!/usr/bin/env python3
"""Dec 16 (Peter: "Confirm the additional $1.27 ProphetX fee before applying it"). READ-ONLY: login + GET /v4/mm/get_trades
(all pages) on both ProphetX keys. Finds the settled trades of named bets and sends EVERY field ProphetX returns for them
(fee, profit, stake, price, status) to the private address, so the fee is read from ProphetX's own settled record, not
inferred. Public log: counts only. Places, cancels and modifies nothing."""
import json
import os
import sys

import tracker_build as tb

TARGETS = [t.strip().lower() for t in (os.environ.get("PXF_MATCH") or "titans|lions,cavaliers|heat").split(",") if t.strip()]


def clients():
    out = []
    try:
        import liquidity_monitor as lm
        d = lm.px_call("/auth/login", {"access_key": lm.PX_ACCESS, "secret_key": lm.PX_SECRET})
        lm._PXT["token"] = (d.get("data") or {}).get("access_token")
        if lm._PXT["token"]:
            out.append(("read key", lambda p: lm.px_call(p)))
    except Exception as e:
        print(f"read key unavailable ({type(e).__name__})")
    try:
        import px_live
        if px_live.login():
            out.append(("trading key", px_live._call))
    except Exception as e:
        print(f"trading key unavailable ({type(e).__name__})")
    return out


def _f(x):
    try:
        return float(x)
    except (TypeError, ValueError):
        return None


def stats(trades):
    """Fee as % of STAKE (quantity) and as % of winnings, by outcome, settlement path and order origin. Ratios only."""
    import statistics as st
    groups = {}
    for t in trades:
        fee, q, prof = _f(t.get("fee")), _f(t.get("quantity")), _f(t.get("profit"))
        if fee is None or not q:
            continue
        ws = str(t.get("winning_status") or "?")
        origin = "api order (partner_)" if str(t.get("order_id") or "").startswith("partner_") else "other order"
        for key in (("ALL",), ("outcome", ws), ("settlement", str(t.get("status") or "?")), ("origin", origin),
                    ("outcome x origin", ws, origin), ("price sign", "minus" if (_f(t.get("price")) or 0) < 0 else "plus")):
            g = groups.setdefault(key, {"stake": [], "win": [], "zero": 0, "n": 0})
            g["n"] += 1
            g["zero"] += fee == 0
            g["stake"].append(100 * fee / q)
            if ws == "profit" and prof and prof > 0:
                g["win"].append(100 * fee / prof)
    print("PROPHETX FEE STRUCTURE (all settled trades, both keys, deduplicated by trade id) - ratios only")
    for key, g in sorted(groups.items(), key=lambda kv: (len(kv[0]), kv[0])):
        sv = sorted(g["stake"])
        q = lambda p_: sv[min(len(sv) - 1, int(p_ * len(sv)))]
        print(f"  {' / '.join(key):42s} n {g['n']:4d} | fee = 0 on {g['zero']:3d} | fee % of stake median {st.median(sv):5.2f} "
              f"(p10 {q(.1):5.2f}, p90 {q(.9):5.2f})" + (f" | fee % of winnings median {st.median(g['win']):5.2f}" if g["win"] else ""))


def send_trades_csv(trades):
    import csv
    import io
    import smtplib
    from email import encoders
    from email.mime.base import MIMEBase
    from email.mime.multipart import MIMEMultipart
    from email.mime.text import MIMEText
    import executor as ex
    cols = ["id", "order_id", "matched_at", "status", "winning_status", "price", "quantity", "profit", "fee", "strike", "strike_id"]
    buf = io.StringIO()
    w = csv.DictWriter(buf, fieldnames=cols, extrasaction="ignore")
    w.writeheader()
    for t in sorted(trades, key=lambda t: str(t.get("matched_at") or "")):
        w.writerow(t)
    user, pw, to = ex.gmail()
    m = MIMEMultipart()
    m["Subject"], m["From"], m["To"] = "Bets VALUE LAB - ProphetX ALL settled trades (fees from ProphetX's own record)", user, to
    m.attach(MIMEText(
        "Muse - every ProphetX trade on the account (read key and trading key, deduplicated by trade id), as ProphetX\n"
        "returns it: trade id, order id, matched time, status, outcome, price, stake (quantity), profit, fee, strike.\n"
        "fee is ProphetX's own charge on that trade - it is charged on losses too, so it is not 2% of winnings.\n"
        "Wallet-level adjustments: ProphetX's transactions endpoint is not available on this account's API version (404),\n"
        "so only per-trade fees can be supplied. Please reconcile your ProphetX rows against this file.\n\n"
        "Epaminondas Goranites\nSent by Claude", "plain", "utf-8"))
    part = MIMEBase("text", "csv")
    part.set_payload(buf.getvalue().encode("utf-8"))
    encoders.encode_base64(part)
    part.add_header("Content-Disposition", "attachment", filename="prophetx_all_trades.csv")
    m.attach(part)
    with smtplib.SMTP_SSL("smtp.gmail.com", 465, timeout=60) as sv:
        sv.login(user, pw)
        sv.sendmail(user, [to], m.as_string())
    print(f"all-trades CSV sent: {len(trades)} trades")


ARCHIVE = "holds/px_trades_archive.json"


def archive_merge(trades):
    """Every ProphetX trade ever returned, union by trade id; the venue's current copy wins for trades it still returns.
    Unreadable archive = nothing merged and nothing written (never overwrite what we cannot see)."""
    import registry
    from datetime import datetime, timezone
    d, why = registry.read_json(ARCHIVE)
    if d is None and why != "http 404":
        print(f"trade archive unreadable ({why}) - export is the venue's window only")
        return trades
    keep = {str(t.get("id")): t for t in ((d or {}).get("trades") or []) if t.get("id") is not None}
    held = len(keep)
    for t in trades:
        if t.get("id") is not None:
            keep[str(t.get("id"))] = t
    out = sorted(keep.values(), key=lambda t: str(t.get("matched_at") or ""))
    ok = registry.put_json(ARCHIVE, {"trades": out, "updated_utc": datetime.now(timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ")},
                           "px trades archive")
    print(f"trade archive: {held} held + {len(trades)} from the venue -> {len(out)} ({len(out) - len(trades)} only in the "
          f"archive); write {'ok' if ok else 'FAILED'}")
    return out


def main():
    found, lines = 0, []
    for name, call in clients():
        trades, pages, complete = tb.px_all_trades(call)
        print(f"{name}: {len(trades)} trades over {pages} page(s), complete {complete}")
        lo, hi = os.environ.get("PXF_FROM") or "2026-12-09", os.environ.get("PXF_TO") or "2026-12-15"
        for t in trades:
            blob = json.dumps(t).lower()
            m = t.get("matched_at") or t.get("created_at") or ""
            try:
                from datetime import datetime, timezone
                mv = float(m)
                when = datetime.fromtimestamp(mv / 1000 if mv > 1e11 else mv, timezone.utc).strftime("%Y-%m-%d")
            except (TypeError, ValueError):
                when = str(m)[:10]
            # Dec 16: trades carry no team names (only ids), so name matching found 0 - every trade in the date window
            # is sent instead; the reader identifies the two bets by line, price and stake
            if any(all(w in blob for w in tg.split("|")) for tg in TARGETS) or (lo <= when <= hi):
                found += 1
                lines.append(f"[{name}] {when}:\n" + json.dumps(t, indent=1, sort_keys=True, default=str))
        if trades:
            print(f"{name}: trade fields {sorted(trades[0].keys())}")
    print(f"matching trades: {found} (all fields sent privately)")
    # Dec 16 (Peter: verify the fee structure across ALL settled trades). Ratios and counts only in the public log.
    seen, allt = set(), []
    for name, call in clients():
        for t in tb.px_all_trades(call)[0]:
            if t.get("id") not in seen:
                seen.add(t.get("id"))
                allt.append(t)
    # Dec 17: ProphetX's get_trades returns a rolling ~60-day window (Oct 18 trades fell out between Dec 16 and Dec 17;
    # the cutoff matched the run time minus 60 days to the minute). The private registry keeps every trade ever seen,
    # union by trade id, never deleted, so the export stays complete. Muse's reconciled records are not touched.
    allt = archive_merge(allt)
    stats(allt)
    # Dec 16 (Peter: supply Muse with ALL ProphetX settled trades): every trade, every field ProphetX returns, as a CSV on
    # the private Bets address Muse reads. Trade id, order id, price, stake (quantity), profit, fee, status, outcome.
    send_trades_csv(allt)
    body = ("PROPHETX SETTLED TRADES - every field as ProphetX returns it (read-only).\n"
            "Fee check: does a separate venue fee apply on top of 2% of winnings? Read 'fee' and 'profit' below.\n\n"
            + ("\n\n".join(lines) if lines else "No matching trade found on either key."))
    import executor as ex
    ex.send("Bets PROPHETX SETTLED FEE CHECK", body)
    return 0


if __name__ == "__main__":
    sys.exit(main())
