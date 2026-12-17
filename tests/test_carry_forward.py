"""Dec 17: re-certification never drops an earlier certified close (sources shrink when caches are evicted)."""
import json, os, sys, tempfile
sys.path.insert(0, os.path.join(os.path.dirname(__file__), ".."))
import toa
d = tempfile.mkdtemp()
p = os.path.join(d, "c.json")
json.dump({"certified": {"a": {"clv_pct": 1.0, "src": "theoddsapi"}, "b": {"clv_pct": -2.0, "src": "oddspapi"}}}, open(p, "w"))
cert, rej, est = {"b": {"clv_pct": -1.5, "src": "oddspapi"}}, {"a": "MISSING_HISTORY: gone"}, {"a": {}}
n = toa.carry_forward(p, cert, rej, est)
assert n == 1 and cert["a"]["clv_pct"] == 1.0 and cert["a"]["carried"] is True
assert cert["b"]["clv_pct"] == -1.5, "a fresh certification wins"
assert "a" not in rej and "a" not in est
assert toa.carry_forward(os.path.join(d, "missing.json"), {}, {}) == 0
print("test_carry_forward: OK")
# Dec 17: a stale close (quoted > 2 h before it was read) is never carried forward
json.dump({"certified": {"s": {"clv_pct": 1.0, "age_min": 300}}}, open(p, "w"))
c2, r2 = {}, {}
assert toa.carry_forward(p, c2, r2) == 0 and "s" not in c2
print("test_carry_forward stale: OK")
