"""Dec 3: counts-only probe that the second free OddsPapi key (ODDSPAPI_FREE_KEY2) works for exchange history.
Fetches 3 finished NBA games into an empty temp cache with exchange books only and reports, per key, calls and answers.
Never prints a key."""
import os, tempfile
os.environ["HCACHE_DIR"] = tempfile.mkdtemp()
from datetime import datetime, timedelta, timezone
import clv_ledger as cl
import hist_cache as hc
import fair_replay as fr

print(f"key2 present: {bool(hc.FREE_KEY2)}; key1 present: {bool(hc.FREE_KEY)}")
used = {}
real = cl.api


def spy(path, billable, apikey=None, **kw):
    tag = "key2" if apikey and apikey == hc.FREE_KEY2 else "key1" if apikey and apikey == hc.FREE_KEY else "paid/other"
    h = real(path, billable, apikey=apikey, **kw)
    ok = isinstance(h, dict) and isinstance(h.get("bookmakers"), dict) and any(h["bookmakers"].values())
    err = isinstance(h, dict) and h.get("_error")
    u = used.setdefault(tag, {"calls": 0, "with_data": 0, "errors": 0})
    u["calls"] += 1
    u["with_data"] += int(bool(ok))
    u["errors"] += int(bool(err))
    return h


cl.api = spy
now = datetime.now(timezone.utc)
fx = fr.fixtures()
games = sorted(((cl.tp(f["start"]), k) for k, f in fx.items() if f.get("lg") == "NBA" and cl.tp(f.get("start"))
                and now - timedelta(days=4) <= cl.tp(f["start"]) <= now - timedelta(hours=6)), reverse=True)[:3]
for s, fid in games:
    hc.get_hist(fid, ["novig.us", "prophetx", "kalshi", "polymarket.us"], s)
print(f"games {len(games)}; per key: {used}")
