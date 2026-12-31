"""Dec 17: the daily research scorecard - drawdown, trend bounds, executable re-pricing, forward split and windows."""
import os, sys
from datetime import datetime, timezone
sys.path.insert(0, os.path.join(os.path.dirname(__file__), ".."))
import research_scorecard as RS

assert RS.max_drawdown([1, 1, -1, -1, -1, 1]) == (-3.0, -2.0)
assert RS.max_drawdown([]) == (0.0, 0.0)
assert RS.trend([{"units": 1.0}] * 49)[0] == "INSUFFICIENT EVIDENCE"
up = [{"units": -1.0 if i % 2 else 0.9} for i in range(75)] + [{"units": 0.9}] * 25
assert RS.trend(up)[0] == "IMPROVING", RS.trend(up)
dn = [{"units": 0.9}] * 75 + [{"units": -1.0}] * 25
assert RS.trend(dn)[0] == "DETERIORATING"
eff = lambda book, d, when=None: 1 + (d - 1) * 0.5          # a 50%-of-winnings fee, to see the re-pricing
assert abs(RS.exec_units({"am": 100, "venue": "kalshi", "units": 1.0}, eff) - 0.5) < 1e-9
assert RS.exec_units({"am": 100, "venue": "kalshi", "units": -1.0}, eff) == -1.0
assert RS.exec_units({"am": None, "venue": "kalshi", "units": 1.0}, eff) is None
now = datetime(2026, 12, 17, 14, 0, tzinfo=timezone.utc)
assert RS.next_run(["47 11 * * *"], now).startswith("2026-12-18 11:47")
assert RS.next_run([], now) == "no cron (dispatched)"
plays = [{"game": f"g{i}", "ts": f"2026-11-{i + 1:02d}T12:00:00Z", "day_et": f"2026-11-{i + 1:02d}", "units": 1.0 if i % 3 else -1.0,
          "clv": 1.0 if i % 2 else None, "am": 100, "venue": "kalshi", "lead_min": 90} for i in range(28)]
lines, rows = RS.build([{"label": "SOLO (reg 26)", "basis": "alert", "plays": plays}], eff=eff, now=now,
                       runs=lambda wf: ("2026-12-17T13:00:00Z", "next"))
txt = "\n".join(lines)
assert "L10 n10" in txt and "L25 n25" in txt and "L100 n28" in txt, txt
assert "FORWARD since 2026-11-02: n27" in txt, txt          # Nov 1 is before SOLO's Nov 2 start
assert "executable after-fee ROI ALL" in txt and "TREND: INSUFFICIENT EVIDENCE" in txt
assert rows[0]["n"] == 28 and rows[0]["max_dd_u"] <= 0
assert "ARCHIVED" in txt
print("test_research_scorecard: OK")
