"""ACCUMULATION capture inside liquidity_monitor (Dec 11): exchange reads are copied, keys never stored, the odds
service never stored, the stop switch works, and a write fault cannot raise into the monitor."""
import glob
import gzip
import importlib
import json
import os
import sys
import tempfile

R = []


def ok(name, cond, got=None):
    R.append(bool(cond))
    print(("PASS  " if cond else "FAIL  ") + name + ("" if cond else f"   got: {got}"))


td = tempfile.mkdtemp()
os.environ["ACCUM_OUT"], os.environ["ACCUM_CAPTURE"], os.environ["ACCUM_TAG"] = td, "", "t"
import liquidity_monitor as lm
importlib.reload(lm)
ok("on by default when ACCUM_OUT is set and the switch is unset", lm.ACCUM_ON)
lm._accum("https://api.elections.kalshi.com/trade-api/v2/markets/X/orderbook", None, {"orderbook": {"yes": [[50, 10]]}}, 1.0)
lm._accum("https://api.novig.com/v3/public/catalog/markets/m/book", {"depth": 20, "apiKey": "SECRET1"}, {"orders": {}}, 1.0)
lm._accum("https://api.the-odds-api.com/v4/sports/x/odds", {"apiKey": "SECRET2"}, {"a": 1}, 1.0)
lm._accum("https://cash.api.prophetx.co/partner/mm/get_tournaments", None, {"data": {}}, 1.0)
lm._accum_write()
files = glob.glob(os.path.join(td, "*.jsonl.gz"))
ok("one run file written outside the monitor's own folders", len(files) == 1, files)
rows = [json.loads(l) for l in gzip.open(files[0], "rt")] if files else []
blob = json.dumps(rows)
ok("three exchange reads kept, the odds service dropped", len(rows) == 3 and "the-odds-api" not in blob, len(rows))
ok("no key-like parameter ever stored", "SECRET1" not in blob and "SECRET2" not in blob and "apiKey" not in blob)
ok("both timestamps in UTC on every line", all(r["req_utc"].endswith("Z") and r["cap_utc"].endswith("Z") for r in rows))
ok("exchange named on every line", [r["ex"] for r in rows] == ["kalshi", "novig", "prophetx"], [r["ex"] for r in rows])
os.environ["ACCUM_CAPTURE"] = "off"
importlib.reload(lm)
ok("stop switch: ACCUM_CAPTURE=off turns it off", not lm.ACCUM_ON)
lm._accum("https://api.novig.com/x", None, {"a": 1}, 1.0)
ok("stop switch: nothing collected when off", not lm._ACCUM)
os.environ["ACCUM_CAPTURE"], os.environ["ACCUM_OUT"] = "", "/proc/forbidden/accum"
importlib.reload(lm)
lm._accum("https://api.novig.com/x", None, {"a": 1}, 1.0)
try:
    lm._accum_write()
    ok("an unwritable capture folder cannot raise into the monitor", True)
except Exception as x:
    ok("an unwritable capture folder cannot raise into the monitor", False, type(x).__name__)
del os.environ["ACCUM_OUT"]
importlib.reload(lm)
ok("off when ACCUM_OUT is unset (local runs, every other caller)", not lm.ACCUM_ON)
print(f"\n{sum(R)} passed, {len(R) - sum(R)} failed")
sys.exit(0 if all(R) else 1)
