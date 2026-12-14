"""Dec 14 (Peter: "ok lets do it"): does pinnodds' free key give CURRENT Pinnacle lines for NFL, NBA, NHL?
~12 requests of the 100/day free allowance. Prints counts, team names and main lines (public odds) - never the key."""
import json, os, sys, time, urllib.request, urllib.parse
from datetime import datetime, timezone
KEY = (os.environ.get("PINNODDS_KEY") or "").strip()
if not KEY:
    sys.exit("PINNODDS_KEY secret is not set")
def get(path, **p):
    req = urllib.request.Request(f"https://pinnodds.com{path}?{urllib.parse.urlencode(p)}",
                                 headers={"x-portal-apikey": KEY, "Accept": "application/json", "User-Agent": "sharp-monitor"})
    try:
        with urllib.request.urlopen(req, timeout=40) as r:
            return json.loads(r.read().decode())
    except urllib.error.HTTPError as e:
        return {"_error": e.code, "_body": e.read().decode()[:200].replace(KEY, "<k>")}
    except Exception as e:
        return {"_error": type(e).__name__}
h = get("/health")
print("health:", {k: v for k, v in (h.items() if isinstance(h, dict) else []) if "age" in k or k in ("_error", "_body", "status")},
      "prematch:", {k: v for k, v in ((h or {}).get("prematch") or {}).items() if "age" in k} if isinstance(h, dict) else "")
now = datetime.now(timezone.utc)
import collections
for sid in [int(x) for x in (os.environ.get("SIDS") or "1,2,3,4,5,6,7,8,9,10").split(",")]:
    d = get("/kit/v1/prematch/fixtures", sport_id=sid)
    if not isinstance(d, dict) or d.get("_error"):
        print(f"sport {sid}: ERROR {d}"); continue
    evs = d.get("events") or d.get("fixtures") or []
    name = d.get("sport_name") or (evs[0].get("sport_name") if evs else "")
    today = [e for e in evs if str(e.get("starts") or "")[:10] in (now.strftime("%Y-%m-%d"), "2026-12-15")]
    print(f"sport {sid} {name}: {len(evs)} events, {len(today)} today/tonight; keys {list(d)[:6]}")
    print("   leagues:", collections.Counter(e.get("league_name") for e in evs).most_common(8))
    for e in [e for e in today if "NBA" in str(e.get("league_name")) or "NFL" in str(e.get("league_name"))][:4] or today[:2]:
        p0 = ((e.get("periods") or {}).get("num_0")) or {}
        sp = p0.get("spreads") or {}; to = p0.get("totals") or {}
        main = lambda dd, f: max(dd.values(), key=lambda x: x.get("max") or 0) if dd else {}
        ms, mt = main(sp, 0), main(to, 0)
        print(f"   {e.get('league_name', '')[:20]:20s} {e.get('away')} @ {e.get('home')} {e.get('starts')} | ML {p0.get('money_line')} | "
              f"spread {ms.get('hdp')} {ms.get('home')}/{ms.get('away')} | total {mt.get('points')} {mt.get('over')}/{mt.get('under')} | "
              f"{len(sp)} spreads {len(to)} totals")
    time.sleep(1)
