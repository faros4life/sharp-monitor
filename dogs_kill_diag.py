"""READ-ONLY: which DOGS order keeps the kill bar closed (Dec 7). Prints each DOGS play the kill bar counts:
game|side, market, fill read back or not, grade found or not, and whether it is past the 72 h rule.
No stakes, prices or amounts."""
from datetime import datetime, timezone, timedelta
import executor as ex
import registry
import reporting_ledger as rl

now = datetime.now(timezone.utc)
L = rl.load_ledger()
cur = rl.latest(L)
orders = [d for (kind, _i), (_f, d) in cur.items() if kind == "order" and registry.row_lane(d) == "dogs"]
fill_ids = {str(x) for (kind, i), (_f, d) in cur.items() if kind == "fill" and (d or {}).get("state") in ("FILLED", "PARTIAL")
            for x in (i, (d or {}).get("client_id")) if x}
res = ex.dogs_feed_results()
print(f"DOGS order rows in the grading ledger: {len(orders)}; graded results in the feed: {len(res)}")
seen = set()
for o in orders:
    if not o.get("live") or not o.get("key"):
        continue
    los = [x for x in [o.get("live_order")] + list(o.get("live_more") or []) if isinstance(x, dict)]
    sent = [x for x in los if x.get("status") == "placed"]
    if not sent:
        continue
    ver = any((isinstance(x.get("filled_stake"), (int, float)) and float(x["filled_stake"]) > 0)
              or str(x.get("order_id") or "") in fill_ids or str(x.get("client_id") or "") in fill_ids for x in sent)
    zero = all(isinstance(x.get("filled_stake"), (int, float)) and float(x["filled_stake"]) == 0 for x in sent) and not ver
    mk = "spread" if o.get("alert_line") is not None else "moneyline"
    k = (o["key"], mk)
    if k in seen:
        continue
    seen.add(k)
    st = ex.iso_t(o.get("start_utc"))
    g = res.get(k)
    if g is None:
        hits = {v for (rk, rm), v in res.items() if rm == mk and ex._dogs_same_side(k[0], rk)}
        g = hits.pop() if len(hits) == 1 else (f"AMBIGUOUS {sorted(hits)}" if hits else None)
    old = st is None or now - st > timedelta(hours=ex.DOGS_KILL_OVERDUE_H)
    flag = "BLOCKS" if (old and (not ver or g not in ("W", "L", "P"))) and not zero else ""
    print(f"{flag:6s} {k[0]} | {mk} | start {o.get('start_utc')} | fill read back: {'yes' if ver else ('ZERO' if zero else 'NO')}"
          f" | grade: {g} | order ids: {[str(x.get('client_id') or x.get('order_id'))[:8] for x in sent]}")
ns = ex.novig_not_sent_ids()
print(f"runner 'not submitted' ids read: {len(ns)}")
for o in orders:
    for x in [o.get("live_order")] + list(o.get("live_more") or []):
        if isinstance(x, dict) and "Buffalo vs Akron" in str(o.get("key")):
            print("  Buffalo leg:", x.get("status"), "| book:", x.get("book"), "| order id in proof:", str(x.get("order_id")) in ns,
                  "| order id prefix:", str(x.get("order_id"))[:9], "| intent:", x.get("intent"), "| client id in runner proof:", str(x.get("client_id")) in ns,
                  "| client id length:", len(str(x.get("client_id") or "")), "| filled_stake:", x.get("filled_stake"))
st = ex.dogs_kill_state(now)
print("kill bar now:", st.get("why"))
