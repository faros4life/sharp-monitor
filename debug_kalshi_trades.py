"""Dec 16 reader check for #1: SPTOT 80-85c contracts 'win' 35% - suspect the reader. For a few DISC spread/total and
moneyline markets: does every trade the API returns carry the ticker we asked for, and does the stored result match the
market's own record? Counts and tickers only."""
import gzip, json, collections
import research_kalshi_season as KS
import research_money as RM
cl, bk = RM.r2()
rows = [json.loads(l) for l in gzip.decompress(cl.get_object(Bucket=bk, Key="research/kalshi_hist/shard0of3.jsonl.gz")["Body"].read()).decode().splitlines() if l]
pick = [r for r in rows if r["per"] == "DISC" and r["kind"] in ("spread", "total") and any(int(k[1:]) >= 80 for k in r["h"])][:4]
pick += [r for r in rows if r["per"] == "DISC" and r["kind"] == "moneyline"][:2]
for r in pick:
    seen = collections.Counter()
    n = 0
    for path in ("/markets/trades", "/historical/trades"):
        for x in KS.paged(path, "trades", ticker=r["t"], limit=1000, max_ts=int(r["start"])):
            seen[(path, x.get("ticker"))] += 1
            n += 1
            if n > 3000:
                break
        if n:
            break
    m = KS.get(f"/historical/markets/{r['t']}") or KS.get(f"/markets/{r['t']}") or {}
    m = m.get("market") or m
    print(r["t"], r["kind"], "stored result", r["result"], "| api result", m.get("result"), "| title", (m.get("title") or "")[:60],
          "| strike", m.get("floor_strike"), "| close", m.get("close_time"), "| start used", r["start"])
    print("   trades by (endpoint, ticker):", dict(seen))
    print("   hist top levels:", sorted(r["h"].items(), key=lambda kv: -kv[1])[:6])
