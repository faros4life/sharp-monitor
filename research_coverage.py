"""Dec 14 RESEARCH STEP 2 (Peter: "GO"): coverage + cost check before any large download.
Per sport: one historical snapshot (spreads+totals; Pinnacle, Hard Rock, the 4 exchanges), the provider's snapshot
interval (from previous/next timestamps), the ACTUAL credit cost (x-requests-last), and whether alternate spreads/totals
exist for one event with both Pinnacle and Hard Rock. Spreads/totals only - no moneylines (Peter, Dec 14). Counts only."""
import json, os, urllib.parse, urllib.request
from datetime import datetime
KEY = os.environ["ODDS_API_KEY"]
BOOKS = "pinnacle,hardrockbet,novig,kalshi,prophetx,polymarket_us"
CASES = [  # (label, sport key, in-season snapshot time UTC)
    ("MLB", "baseball_mlb", "2025-07-15T22:00:00Z"),
    ("WNBA", "basketball_wnba", "2025-07-15T22:00:00Z"),
    ("ATP US Open", "tennis_atp_us_open", "2025-09-01T14:00:00Z"),
    ("WTA US Open", "tennis_wta_us_open", "2025-09-01T14:00:00Z"),
    ("EPL", "soccer_epl", "2025-11-08T11:00:00Z"),
    ("La Liga", "soccer_spain_la_liga", "2025-11-08T11:00:00Z"),
    ("Serie A", "soccer_italy_serie_a", "2025-11-08T11:00:00Z"),
    ("Bundesliga", "soccer_germany_bundesliga", "2025-11-08T11:00:00Z"),
    ("Ligue 1", "soccer_france_ligue_one", "2025-11-08T11:00:00Z"),
    ("UFC", "mma_mixed_martial_arts", "2025-11-15T20:00:00Z"),
    ("Euroleague", "basketball_euroleague", "2025-11-13T15:00:00Z"),
    ("College baseball", "baseball_ncaa", "2025-04-12T15:00:00Z"),
    ("NCAAB", "basketball_ncaab", "2025-12-13T15:00:00Z"),
    ("NBA", "basketball_nba", "2025-12-15T22:00:00Z"),
    ("NHL", "icehockey_nhl", "2025-12-15T22:00:00Z"),
    ("NFL", "americanfootball_nfl", "2025-12-14T15:00:00Z"),
]
spent = 0
def get(path, **p):
    global spent
    q = urllib.parse.urlencode(dict(p, apiKey=KEY))
    with urllib.request.urlopen(f"https://api.the-odds-api.com/v4{path}?{q}", timeout=60) as r:
        c = int(float(r.headers.get("x-requests-last") or 0)); spent += c
        return json.loads(r.read().decode()), c, r.headers.get("x-requests-remaining")
T = lambda s: datetime.fromisoformat(s.replace("Z", "+00:00"))
rem = None
for lab, key, when in CASES:
    try:
        b, c, rem = get(f"/historical/sports/{key}/odds", date=when, bookmakers=BOOKS, markets="spreads,totals", oddsFormat="decimal")
    except Exception as e:
        print(f"{lab:16s} ERROR {type(e).__name__} {getattr(e, 'code', '')}"); continue
    evs = b.get("data") or []
    gap = ""
    if b.get("previous_timestamp") and b.get("next_timestamp"):
        gap = f"{(T(b['next_timestamp']) - T(b['previous_timestamp'])).total_seconds() / 120:.0f} min"
    cnt = {}
    for e in evs:
        for bk in e.get("bookmakers") or []:
            for m in bk.get("markets") or []:
                cnt[(bk["key"], m["key"])] = cnt.get((bk["key"], m["key"]), 0) + 1
    both = [e for e in evs if {x["key"] for x in e.get("bookmakers") or []} >= {"pinnacle", "hardrockbet"}]
    cov = " ".join(f"{bk[:4]}:{cnt.get((bk, 'spreads'), 0)}s/{cnt.get((bk, 'totals'), 0)}t"
                   for bk in ("pinnacle", "hardrockbet", "novig", "kalshi", "prophetx", "polymarket_us"))
    alt = "-"
    if both:
        e = both[0]
        try:
            ab, ac, rem = get(f"/historical/sports/{key}/events/{e['id']}/odds", date=when, bookmakers="pinnacle,hardrockbet",
                              markets="alternate_spreads,alternate_totals", oddsFormat="decimal")
            n = {}
            for bk in (ab.get("data") or {}).get("bookmakers") or []:
                for m in bk.get("markets") or []:
                    n[f"{bk['key'][:4]}.{m['key'].split('_')[1][:3]}"] = len(m.get("outcomes") or []) // 2
            alt = f"{n} cost {ac}"
        except Exception as ex:
            alt = f"ERROR {getattr(ex, 'code', type(ex).__name__)}"
    print(f"{lab:16s} snap {b.get('timestamp', '')[:16]} interval {gap:7s} events {len(evs):3d} both-PIN+HR {len(both):3d} cost {c} | {cov} | alt: {alt}")
print(f"TOTAL credits spent: {spent}; remaining after: {rem}")
