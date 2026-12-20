# Dec 20: a credit-gate refusal on the NCAAF /tournaments lookup must read as "no tournament id"
# (like NCAAB), not crash the caller. plimit-level failed every run from Dec 8 on this.
import clv_ledger as cl
from datetime import datetime, timezone

NOW = datetime(2026, 12, 20, 12, tzinfo=timezone.utc)
fails = 0


def check(name, ok):
    global fails
    print(("PASS " if ok else "FAIL ") + name)
    fails += not ok


def refuse(path, billable, apikey=None, **kw):
    raise cl.GateRefused(f"credit gate refused {path}: no budget left this period")


orig_api, orig_can = cl.api, cl.can_bill
cl.api, cl.can_bill = refuse, (lambda st, now: True)
try:
    for lg in ("NCAAF", "NCAAB"):
        st = {"billable": {}}
        try:
            r = cl.tournament(st, NOW, lg)
            check(f"{lg}: refusal returns no tournament id", r is None)
        except cl.GateRefused:
            check(f"{lg}: refusal returns no tournament id (raised instead)", False)
        check(f"{lg}: a refused call is not billed", not any((st.get("billable") or {}).values()))
finally:
    cl.api, cl.can_bill = orig_api, orig_can

raise SystemExit(1 if fails else 0)
