"""Dec 3: with ODDSPAPI_FREE_KEY2 set, exchange history groups alternate between the two free keys; unset = old routing."""
import os, tempfile, importlib
from datetime import datetime, timedelta, timezone
os.environ["HCACHE_DIR"] = tempfile.mkdtemp()
import clv_ledger as cl


def run(k2, fid):
    os.environ["ODDSPAPI_FREE_KEY"] = "F1"
    os.environ["ODDSPAPI_FREE_KEY2"] = k2
    import hist_cache as hc
    hc = importlib.reload(hc)
    seen = []
    cl.api = lambda path, billable, apikey=None, fixtureId=None, bookmakers=None: (seen.append((apikey, bookmakers)) or {"bookmakers": {}})
    hc.get_hist(fid, ["pinnacle", "hardrockbet", "novig.us", "prophetx", "kalshi", "polymarket.us"],
                datetime.now(timezone.utc) - timedelta(days=2))
    return seen


s = run("", "X1")
assert sorted(k for k, _ in s if k in ("F1", "F2")) == ["F1", "F1"], s
s = run("F2", "X2")
free = sorted((k, b) for k, b in s if k in ("F1", "F2"))
assert [k for k, _ in free] == ["F1", "F2"] and "polymarket.us" in free[1][1], free
print("hist two free keys: OK")
