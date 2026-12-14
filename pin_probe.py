"""Dec 14 (Peter: "Do it"): is Pinnacle missing from the Odds API for TODAY's games, or is our request missing it?
One-off. Prints COUNTS ONLY - no prices, no key."""
import json, os, urllib.parse, urllib.request
from datetime import datetime, timedelta, timezone
API, KEY = "https://api.the-odds-api.com/v4", os.environ["ODDS_API_KEY"]
now = datetime.now(timezone.utc); soon = now + timedelta(hours=24)
def get(path, **p):
    u = f"{API}{path}?{urllib.parse.urlencode(dict(p, apiKey=KEY))}"
    with urllib.request.urlopen(u, timeout=30) as r:
        return json.loads(r.read().decode())
for sp in ("americanfootball_nfl", "icehockey_nhl", "basketball_nba"):
    for label, params in (("bookmakers=pinnacle", {"bookmakers": "pinnacle"}), ("regions=eu", {"regions": "eu"})):
        try:
            evs = get(f"/sports/{sp}/odds", markets="h2h,spreads,totals", oddsFormat="decimal", **params)
        except Exception as e:
            print(sp, label, "ERROR", type(e).__name__); continue
        today = [e for e in evs if datetime.fromisoformat(e["commence_time"].replace("Z", "+00:00")) < soon]
        later = [e for e in evs if e not in today]
        has = lambda e: any(b["key"] == "pinnacle" for b in e.get("bookmakers") or [])
        print(f"{sp:22s} {label:20s} next24h: {sum(map(has, today))}/{len(today)} with Pinnacle | later: {sum(map(has, later))}/{len(later)}")
