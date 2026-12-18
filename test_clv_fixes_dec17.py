#!/usr/bin/env python3
"""Dec 17 CLV reporting fixes: single fee on alert prices, ProphetX dated fee schedule, close must follow entry."""
import sys

import clv_basis as cb
import clv_ledger as cl

OK, BAD = [], []


def ck(n, g, w):
    (OK if g == w else BAD).append(n)
    print(("  ok   " if g == w else "  FAIL ") + f"{n}: got {g!r} want {w!r}")


px_old = {"book_key": "prophetx", "price": -123, "price_after_fee": -126, "alert_utc": "2026-11-02T01:45:14Z"}
e, _ = cb.sharp_entry(px_old, cl.am_to_dec)
ck("ProphetX before Dec 10: the alert's own after-fee price, once", round(e, 4), round(cl.am_to_dec(-126), 4))
ks = {"book_key": "kalshi", "price": -113, "price_after_fee": -121, "alert_utc": "2026-11-02T03:30:15Z"}
ck("Kalshi: the alert's after-fee price, once (not 1.7704)", round(cb.sharp_entry(ks, cl.am_to_dec)[0], 4), round(cl.am_to_dec(-121), 4))
px_new = {"book_key": "prophetx", "price": -110, "price_after_fee": -112, "alert_utc": "2026-12-12T00:00:00Z"}
d = cl.am_to_dec(-110)
ck("ProphetX from Dec 10 16:14Z: 0.025 x C x p(1-p) on the RAW price", round(cb.sharp_entry(px_new, cl.am_to_dec)[0], 5),
   round(1 / ((1 / d) * (1 + 0.025 * (1 - 1 / d))), 5))
hr = {"book_key": "hardrockbet", "price": -110, "price_after_fee": -110, "alert_utc": "2026-11-28T20:10:27Z"}
ck("Hard Rock unchanged", round(cb.sharp_entry(hr, cl.am_to_dec)[0], 4), round(cl.am_to_dec(-110), 4))
umass = dict(hr, start_utc="2026-11-28T20:30:00Z")
ck("UMass @ BGSU: close 29.5 min before a 20:30 start predates the 20:10 alert", cb.close_before_entry(umass, 29.5), True)
ck("a close after the alert is fine", cb.close_before_entry(umass, 10), False)
# Dec 18 (Peter): no 1-minute grace - strictly after the alert, and pregame
ck("Dec 18: a close 27 s before the alert (old grace kept it) is rejected", cb.close_before_entry(umass, 20.0), True)
ck("Dec 18: a close at the alert's exact second is rejected", cb.close_before_entry(dict(umass, alert_utc="2026-11-28T20:10:00Z"), 20.0), True)
ck("Dec 18: one second after the alert is fine", cb.close_before_entry(dict(umass, alert_utc="2026-11-28T20:09:59Z"), 20.0), False)
ck("Dec 18: a close at the start is not pregame", cb.close_not_pregame(0), True)
ck("Dec 18: a close after the start is not pregame", cb.close_not_pregame(-2), True)
ck("Dec 18: 0.5 min before the start is pregame", cb.close_not_pregame(0.5), False)
_c, _r = {"liq|z": {"clv_pct": 1.0, "entry_dec": 2.0, "age_min": 0}}, {}
ck("Dec 18: an in-play close is rejected even without its alert row", cb.reconcile_certified(_c, _r, {}, cl.am_to_dec)["close_not_pregame"], 1)
ck("Dec 18: ...and recorded", _r["liq|z"].startswith("CLOSE_NOT_PREGAME"), True)
cert = {"sharp|a": {"clv_pct": -5.0, "entry_dec": 1.7704, "age_min": 3}, "sharp|b": {"clv_pct": 1.0, "entry_dec": 1.9091, "age_min": 29.5}}
rej = {}
n = cb.reconcile_certified(cert, rej, {"sharp|a": dict(ks, start_utc="2026-11-02T05:00:00Z"), "sharp|b": umass}, cl.am_to_dec)
ck("post-pass counts", n, {"close_before_entry": 1, "fee_restated": 1, "close_not_pregame": 0})
ck("the early close is rejected", "CLOSE_BEFORE_ENTRY" in rej.get("sharp|b", ""), True)
p = (1 - 0.05) / 1.7704
ck("CLV restated exactly on the single-fee entry", cert["sharp|a"]["clv_pct"], round(100 * (cl.am_to_dec(-121) * p - 1), 3))
print(f"\n{len(OK)} passed, {len(BAD)} failed")
sys.exit(1 if BAD else 0)
