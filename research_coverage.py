"""Dec 14 RESEARCH STEP 2 (Peter: "GO"): coverage + cost check before any large download.
Per sport: one historical snapshot (spreads+totals; Pinnacle, Hard Rock, the 4 exchanges), the provider's snapshot
interval (from previous/next timestamps), the ACTUAL credit cost (x-requests-last), and whether alternate spreads/totals
exist for one event with both Pinnacle and Hard Rock. Spreads/totals only - no moneylines (Peter, Dec 14). Counts only."""
import json, os, urllib.parse, urllib.request
from datetime import datetime
KEY = os.environ["ODDS_API_KEY"]
BOOKS = "pinnacle,hardrockbet,fanduel,draftkings,betmgm,williamhill_us,espnbet,fanatics,novig,prophetx"
Y = lambda key, md, hh, yrs: [(key, f"{y}-{md}T{hh}:00:00Z") for y in yrs]
CASES = ([("MLB", *c) for c in Y("baseball_mlb", "07-15", "22", (2023, 2024, 2025, 2026))]
         + [("ATP Wimbledon", *c) for c in Y("tennis_atp_wimbledon", "07-03", "10", (2023, 2024, 2025, 2026))]
         + [("WTA Wimbledon", *c) for c in Y("tennis_wta_wimbledon", "07-03", "10", (2024, 2026))]
         + [("ATP US Open", *c) for c in Y("tennis_atp_us_open", "09-01", "14", (2023, 2024))]
         + [("EPL", *c) for c in Y("soccer_epl", "11-09", "11", (2024,))] + [("EPL", "soccer_epl", "2026-11-07T11:00:00Z"), ("EPL", "soccer_epl", "2023-11-11T11:00:00Z")]
         + [("UFC", "mma_mixed_martial_arts", "2024-11-16T20:00:00Z"), ("UFC", "mma_mixed_martial_arts", "2026-11-14T20:00:00Z")]
         + [("WNBA", *c) for c in Y("basketball_wnba", "07-15", "22", (2024, 2026))]
         + [("NCAAB", "basketball_ncaab", "2023-12-16T15:00:00Z"), ("NCAAB", "basketball_ncaab", "2024-12-14T15:00:00Z")]
         + [("Euroleague", "basketball_euroleague", "2026-11-12T15:00:00Z")]
         + [("College baseball", "baseball_ncaa", "2026-04-11T15:00:00Z")])
spent = 0
def get(path, **p):
    global spent
    q = urllib.parse.urlencode(dict(p, apiKey=KEY))
    with urllib.request.urlopen(f"https://api.the-odds-api.com/v4{path}?{q}", timeout=60) as r:
        c = int(float(r.headers.get("x-requests-last") or 0)); spent += c
        return json.loads(r.read().decode()), c, r.headers.get("x-requests-remaining")
T = lambda s: datetime.fromisoformat(s.replace("Z", "+00:00"))
rem = None
ALT = False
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
    cov = " ".join(f"{bk[:5]}:{cnt.get((bk, 'spreads'), 0)}/{cnt.get((bk, 'totals'), 0)}"
                   for bk in BOOKS.split(","))
    alt = "-"
    if both and ALT:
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
    print(f"{lab:14s} {when[:4]} snap {b.get('timestamp', '')[:16]} interval {gap:7s} events {len(evs):3d} both-PIN+HR {len(both):3d} cost {c} | {cov} | alt: {alt}")
print(f"TOTAL credits spent: {spent}; remaining after: {rem}")
