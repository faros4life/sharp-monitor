"""Dec 5: a sport is due when within POLL_SLACK_S of its interval (the 5-minute runs were skipping every other poll)."""
import os
import sys

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
import sharp_monitor as sm

T = 1_000_000.0
cases = [
    (T - 290, 5, True),     # 4m50s after the last poll: the case that was skipped - now due
    (T - 300, 5, True),
    (T - 245, 5, True),     # 4m05s: still within the 60 s slack
    (T - 230, 5, False),    # 3m50s: too soon (a doubled dispatch does not poll twice)
    (T - 60, 5, False),
    (0, 5, True),           # never polled
    (None, 5, True),
    (T - 530, 10, False),   # a budget-limited 10-minute interval is still honoured (within the same 60 s slack)
    (T - 545, 10, True),
]
bad = 0
for last, iv, want in cases:
    got = sm.poll_due(last, iv, now=T)
    ok = got == want
    bad += not ok
    print(f"  {'PASS' if ok else 'FAIL'}  last={'none' if last is None else int(T - last) if last else 0}s ago, "
          f"interval {iv} min -> due {got}")
print(f"{len(cases) - bad} passed, {bad} failed")
sys.exit(1 if bad else 0)
