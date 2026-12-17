"""Dec 17: rotation selects and grades raw-priced records at their venue's after-fee price; no venue price -> dropped."""
import os, sys
sys.path.insert(0, os.path.join(os.path.dirname(__file__), ".."))
import rotation_lanes as R, exchange_lag as EL
assert R.exec_units({"am": 100, "venue": "novig", "units": 1.0}) == EL.eff("novig.us", 2.0) - 1
assert R.exec_units({"am": 100, "venue": "kalshi", "units": 1.0}) < 1.0, "Kalshi's fee comes off a win"
assert R.exec_units({"am": 100, "venue": "kalshi", "units": -1.0}) == -1.0
assert R.exec_units({"am": None, "venue": "kalshi", "units": 1.0}) is None
assert R.exec_units({"am": 100, "venue": None, "units": 1.0}) is None
assert "LIQ-SMALL (reg 13)".startswith(R.RAW_PRICED) and not "STEAM (reg 6)".startswith(R.RAW_PRICED)
print("test_rotation_exec: OK")
