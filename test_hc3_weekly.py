"""Dec 11: HC3's 'avg weekly opportunities' divided by the span between the first and last PLAY (3 plays in 10 days
read 2.1/week). It must divide by the span of the period's in-band games instead."""
import hc3_ml_fav as h

def g(day, res="W"):
    return {"start_utc": f"2026-{day}T00:00:00Z", "result": res, "entry_dec_after_fee": 1.5, "fair": 0.68,
            "clv_pct": 1.0, "limit": 100.0}

plays = [g("10-30"), g("11-03"), g("11-09", "L")]
pool = [g("10-01")] + plays + [g("12-30")]          # 13 weeks of in-band games
out, _ = h.summary(plays, "FULL", pool)
line = next(l for l in out if "avg weekly opportunities" in l)
assert "avg weekly opportunities 0.2 (2026-10-01 to 2026-12-30)" in line, line
out, _ = h.summary(plays, "FULL")                    # no pool: old behaviour kept
assert "avg weekly opportunities 2.1" in next(l for l in out if "weekly" in l)
print("hc3 weekly rate: OK")
