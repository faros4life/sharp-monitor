"""Dec 21: CLV ledger on the FREE OddsPapi key alone - own counter and 150 cap, 24 h fixture cooldown, paid credit gate
bypassed, and no billable read other than /fixtures. No network."""
import os, subprocess, sys
ROOT = os.path.join(os.path.dirname(os.path.abspath(__file__)), "..")
code = r'''
import os, sys
sys.path.insert(0, ".")
import clv_ledger as cl
from datetime import datetime, timezone
now = datetime(2026, 12, 21, 20, tzinfo=timezone.utc)
assert cl.FREE_ONLY and cl.KEY == "FREE" and cl.CAP == 150
st = {"billable": {cl.month_key(now): 999}}
assert cl.used_this_period(st, now) == 0, "free counter separate from the paid one"
cl.bill(st, now); assert cl.used_this_period(st, now) == 1 and st["billable"][cl.month_key(now)] == 999
try:
    cl.api("/odds", True); print("FAIL /odds allowed"); sys.exit(1)
except cl.GateRefused:
    pass
src = open("clv_ledger.py").read()
assert "timedelta(hours=24 if FREE_ONLY else 6)" in src
print("ok")
'''
env = {k: v for k, v in os.environ.items() if k != "ODDSPAPI_KEY"}
env["ODDSPAPI_FREE_KEY"] = "FREE"
r = subprocess.run([sys.executable, "-c", code], cwd=ROOT, env=env, capture_output=True, text=True)
print(r.stdout.strip(), r.stderr.strip()[-400:])
env2 = dict(env, ODDSPAPI_KEY="PAID")
r2 = subprocess.run([sys.executable, "-c", "import sys; sys.path.insert(0,'.'); import clv_ledger as cl; print(cl.FREE_ONLY, cl.KEY, cl.CAP)"], cwd=ROOT, env=env2, capture_output=True, text=True)
ok2 = r2.stdout.strip() == "False PAID 1000"
print("paid mode unchanged:", ok2)
sys.exit(0 if r.stdout.strip().endswith("ok") and ok2 else 1)
