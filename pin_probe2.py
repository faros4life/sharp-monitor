"""Dec 14: does OddsPapi's FREE /historical-odds carry CURRENT Pinnacle ticks for today's games? Counts/ages only."""
import json, os, time, urllib.parse, urllib.request
from datetime import datetime, timezone
KEY = os.environ["ODDSPAPI_KEY"].strip()
FX = {"NFL MNF": "id1400003171516140", "NHL OTT-BUF": "id1500023472909912", "NBA PHI-ORL": "id1100013273719888"}
now = time.time()
def walk(o, out):
    if isinstance(o, dict):
        for k, v in o.items():
            if k in ("createdAt", "changedAt", "updatedAt", "lastUpdate", "ts", "timestamp") and isinstance(v, (str, int, float)):
                out.append(v)
            walk(v, out)
    elif isinstance(o, list):
        for v in o: walk(v, out)
def age(v):
    try:
        t = float(v); t = t / 1000 if t > 1e11 else t
    except (TypeError, ValueError):
        try: t = datetime.fromisoformat(str(v).replace("Z", "+00:00")).timestamp()
        except Exception: return None
    return (now - t) / 60
for name, fid in FX.items():
    q = urllib.parse.urlencode({"fixtureId": fid, "bookmakers": "pinnacle+30", "apiKey": KEY})
    try:
        req = urllib.request.Request(f"https://api.oddspapi.io/v4/historical-odds?{q}", headers={"Accept": "application/json", "User-Agent": "sharp-monitor-clv"})
        d = json.loads(urllib.request.urlopen(req, timeout=40).read().decode())
    except Exception as e:
        b = ""
        try: b = e.read().decode()[:160]
        except Exception: pass
        print(name, "ERROR", type(e).__name__, str(getattr(e, "code", "")), b.replace(KEY, "<k>")); continue
    ts = []; walk(d, ts); ages = [a for a in map(age, ts) if a is not None]
    print(f"{name}: {len(ts)} ticks, newest {min(ages):.0f} min old" if ages else f"{name}: {len(ts)} ticks, no timestamps; keys {list(d)[:5] if isinstance(d, dict) else type(d).__name__}")
    time.sleep(8)
