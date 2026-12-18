"""Dec 18: NCAAB fixtures once a day through the gate; permanent storage before eviction; 6 GB cap; coverage count."""
import gzip, json, os, sys, tempfile
from datetime import datetime, timedelta, timezone
sys.path.insert(0, os.path.join(os.path.dirname(__file__), ".."))
os.chdir(os.path.join(os.path.dirname(__file__), ".."))
import hcache_fill as F
import hist_cache as hc
d = tempfile.mkdtemp(); hc.DIR = d
now = datetime(2026, 12, 18, 18, 0, tzinfo=timezone.utc)
calls = []
def fake(st, n, lg, lo, hi):
    calls.append((lg, lo.date(), hi.date(), st.get("ncaab_tid")))
    st.setdefault("fixtures", {})["x1"] = {"lg": "NCAAB", "start": "2026-12-17T00:00:00Z", "p1": "Duke", "p2": "UNC"}
    return True
st = {}
assert F.ncaab_daily(st, now, fake) == "called" and calls[-1][0] == "NCAAB" and calls[-1][3] == 648, calls
assert (calls[-1][2] - calls[-1][1]).days == 4, "5-day window"
assert json.load(open(os.path.join(d, F.NCAAB_FX)))["fixtures"]["x1"]["lg"] == "NCAAB"
st2 = {}
assert F.ncaab_daily(st2, now + timedelta(hours=5), fake) == "cooldown" and len(calls) == 1, "one call per ~day"
assert "x1" in st2["fixtures"], "the stored list is loaded even without a call"
assert F.ncaab_daily({}, now + timedelta(hours=21), fake) == "called" and len(calls) == 2
assert F.ncaab_daily({}, now + timedelta(hours=43), lambda *a: False) == "refused"
# coverage: 2 distinct early ticks -> counted
st3 = {"fixtures": {"g1": {"lg": "NCAAB", "start": "2026-12-17T00:00:00Z"}, "g2": {"lg": "NCAAB", "start": "2026-12-17T00:00:00Z"}}}
mk = json.load(open("clv/markets.json"))["m"]
tid = next(k for k, v in mk.items() if v[1] == "totals")
def w(fid, times):
    tick = lambda t: {"createdAt": t, "price": 1.9}
    with gzip.open(os.path.join(d, f"{fid}__pinnacle.json.gz"), "wt") as fh:
        json.dump({"markets": {tid: {"outcomes": {"1": {"players": {"0": [tick(t) for t in times]}}}}}}, fh)
w("g1", ["2026-12-15T10:00:00", "2026-12-15T12:00:00", "2026-12-16T20:00:00"])
w("g2", ["2026-12-16T20:00:00", "2026-12-16T21:00:00"])
assert F.ncaab_early_coverage(st3, now) == (2, 1)
src = open("hcache_fill.py").read()
assert 'if os.path.isdir(hc.DIR) and archived:' in src, "nothing is evicted unless permanent storage saved first"
assert 'os.environ.get("CAP_GB", "") or "6"' in src
assert '"hcache-history"' in src and '"hcache-history-backup"' in src, "own releases, not the fair replay's"
assert 'not x.startswith("_")' in src, "the fixture list is never evicted"
y = open(".github/workflows/hcache-fill.yml").read()
assert "contents: write" in y and "REGISTRY_TOKEN" in y
print("test_hcache_fill_dec18: OK")
