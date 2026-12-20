#!/usr/bin/env python3
"""One-off: fill the EXECUTED record (prints/executed.json) with prints made BEFORE the record started, for games that
have not started yet (Kalshi tape, last 48h; Novig per-market trade lists). Only trades earlier than the record's
own start are counted, so nothing is counted twice. Touches no paper signal. Public log: counts only."""
import sys
import time
import prints_paper as pp

def main():
    import registry
    now_s = pp.lm.now_utc().timestamp()
    pp.load_exec(registry, now_s, mode="seed")
    if pp.EXEC["meta"].get("seeded"):
        print("already seeded"); return 0
    t0 = time.time()
    k = n = 0
    for lg, kind, ev, mk in pp.kalshi_markets(now_s):
        st = pp.lm.k_start(mk)
        if st is None or st <= now_s or time.time() - t0 > 600:
            continue
        try:
            tr = pp.kalshi_trades(mk["ticker"], now_s - 48 * 3600)
        except Exception:
            continue
        pp.process_trades(tr, lg, kind, ev, mk, {}, now_s, {})
        k += 1
    for lg, e, m in pp.novig_catalog(now_s):
        if time.time() - t0 > 900 or (m.get("startsTs") or 0) / 1000 <= now_s:
            continue
        try:
            tr = pp.lm.n_paged(f"/v3/public/catalog/markets/{m['marketId']}/trades", {"limit": 1000})
        except Exception:
            continue
        pp.process_novig(tr, lg, e, m, {}, now_s, [0, []])
        n += 1
    pp.EXEC["meta"]["seeded"] = pp.iso(now_s)
    ok = pp.save_exec(registry, now_s)
    print(f"seed: {k} Kalshi tapes, {n} Novig lists, executed record {len(pp.EXEC['items'])} sides, write {'ok' if ok else 'FAILED'}")
    return 0 if ok else 1

if __name__ == "__main__":
    sys.exit(main())
