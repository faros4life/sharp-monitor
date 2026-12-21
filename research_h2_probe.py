#!/usr/bin/env python3
"""H2 stage 0b: Novig shapes for NFL game markets - reportTicker examples, the trades `side` values, and what the
public catalog returns for one FINISHED market (outcome names). No outcomes of bets read. Names/counts only."""
import collections, csv, io, json, urllib.request
day = "2026-11-02"
mk = list(csv.DictReader(io.StringIO(urllib.request.urlopen(f"https://data.novig.com/reporting/trade-data/{day}/markets.csv", timeout=120).read().decode())))
tr = list(csv.DictReader(io.StringIO(urllib.request.urlopen(f"https://data.novig.com/reporting/trade-data/{day}/trades.csv", timeout=300).read().decode())))
nfl = [t for t in tr if t["league"] == "NFL" and t["marketType"] in ("MONEY", "SPREAD", "TOTAL")]
print("NFL game-market trades", len(nfl), collections.Counter(t["marketType"] for t in nfl), "side values", collections.Counter(t["side"] for t in nfl), "tradeType", collections.Counter(t["tradeType"] for t in nfl))
ids = collections.Counter(t["marketId"] for t in nfl)
tick = {m["marketId"]: m["reportTicker"] for m in mk}
for mid, n in ids.most_common(6):
    print("ticker", tick.get(mid), "trades", n)
same = collections.defaultdict(list)
for t in nfl[:20000]:
    same[(t["timestamp"], t["marketId"])].append((t["outcomeId"][-6:], t["side"], t["qty"], t["cost"]))
k = next((k for k, v in same.items() if len(v) >= 2), None)
print("rows sharing one timestamp+market:", same.get(k))
mid = ids.most_common(1)[0][0]
for path in (f"https://api.novig.com/v3/public/catalog/markets/{mid}", f"https://api.novig.com/v3/public/catalog/markets/{mid}/trades?limit=3"):
    try:
        d = json.loads(urllib.request.urlopen(urllib.request.Request(path, headers={"User-Agent": "research"}), timeout=60).read())
        s = json.dumps(d)[:900]
        print("catalog", path.split("/v3/")[1][:60], "->", s)
    except Exception as e:
        print("catalog", path.split("/v3/")[1][:60], "FAILED", getattr(e, "code", type(e).__name__))
