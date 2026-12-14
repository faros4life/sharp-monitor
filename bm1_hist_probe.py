"""Dec 14 (Peter: "yes do it ... use the tools we have"): how far back does The Odds API HISTORY carry both Pinnacle and
Hard Rock totals? One snapshot per probe date per sport (10 credits each). Counts only."""
import json, os, urllib.parse, urllib.request
KEY = os.environ["ODDS_API_KEY"]
SPORTS = {"NBA": "basketball_nba", "NHL": "icehockey_nhl", "NFL": "americanfootball_nfl", "TENNIS_ATP": "tennis_atp_aus_open_singles"}
DATES = {"NBA": ["2026-11-20T23:00:00Z", "2026-03-15T23:00:00Z", "2025-12-15T23:00:00Z", "2025-03-15T23:00:00Z", "2024-12-15T23:00:00Z"],
         "NHL": ["2026-11-20T23:00:00Z", "2026-03-15T22:00:00Z", "2025-12-15T23:00:00Z", "2025-03-15T22:00:00Z", "2024-12-15T23:00:00Z"],
         "NFL": ["2026-11-22T16:00:00Z", "2025-12-14T16:00:00Z", "2025-01-05T16:00:00Z", "2024-12-15T16:00:00Z"]}
for lg, dates in DATES.items():
    for d in dates:
        q = urllib.parse.urlencode({"apiKey": KEY, "date": d, "bookmakers": "pinnacle,hardrockbet", "markets": "totals", "oddsFormat": "decimal"})
        try:
            with urllib.request.urlopen(f"https://api.the-odds-api.com/v4/historical/sports/{SPORTS[lg]}/odds?{q}", timeout=40) as r:
                body = json.loads(r.read().decode()); cost = r.headers.get("x-requests-last")
        except Exception as e:
            print(lg, d, "ERROR", type(e).__name__, getattr(e, "code", "")); continue
        evs = body.get("data") or []
        has = lambda b: sum(any(x["key"] == b for x in e.get("bookmakers") or []) for e in evs)
        print(f"{lg} {d[:10]}: snapshot {body.get('timestamp')}, {len(evs)} events, pinnacle {has('pinnacle')}, hardrock {has('hardrockbet')}, cost {cost}")
# tennis: list in-season tennis keys (free endpoint)
with urllib.request.urlopen(f"https://api.the-odds-api.com/v4/sports?{urllib.parse.urlencode({'apiKey': KEY, 'all': 'true'})}", timeout=40) as r:
    ks = [s["key"] for s in json.loads(r.read().decode()) if s["key"].startswith("tennis")]
print("tennis keys:", len(ks), ks[:12])
