"""Dec 13: a lost compare-and-swap on the dispatch mark is retried (full re-verification each time); a real double
claim and every other refusal are not."""
import executor as ex
import review_integration as ri
import review_unit_reservation as R

OK, BAD = [], []
def ck(n, c):
    (OK if c else BAD).append(n); print(("  ok   " if c else "  FAIL ") + n)

CAS = "lost the compare-and-swap marking this reservation dispatched - refused, not retried"
saved_mode, saved_auth, saved_pause = ex._unit_ledger_mode, ri.authorized_stake, R._cas_pause
ex._unit_ledger_mode = lambda: "on"
R._cas_pause = lambda a, sleep=None: None
calls = []
def seq(*outs):
    it = iter(outs)
    def f(store, grant, stake):
        calls.append(1); o = next(it)
        if isinstance(o, Exception): raise o
        return o
    return f
try:
    calls.clear(); ri.authorized_stake = seq(R.ReservationRefused(CAS), R.ReservationRefused(CAS), 107.22)
    ck("two lost races then success: the order is authorized", ex._unit_ledger_consume(object(), 107.22) == 107.22 and len(calls) == 3)
    calls.clear(); ri.authorized_stake = seq(R.ReservationRefused("this reservation has already authorized a submission - one reservation, one order"), 1.0)
    try: ex._unit_ledger_consume(object(), 107.22); r = "no raise"
    except R.ReservationRefused: r = "refused"
    ck("a real double claim is refused at once, never retried", r == "refused" and len(calls) == 1)
    calls.clear(); ri.authorized_stake = seq(*[R.ReservationRefused(CAS)] * 20)
    try: ex._unit_ledger_consume(object(), 107.22); r = "no raise"
    except R.ReservationRefused: r = "refused"
    ck("a permanently contended store still refuses, after a bounded number of tries", r == "refused" and len(calls) == R._CAS_ATTEMPTS)
    calls.clear(); ri.authorized_stake = seq(R.ExposureUnknown("x"), 1.0)
    try: ex._unit_ledger_consume(object(), 1.0); r = "no raise"
    except R.ExposureUnknown: r = "raised"
    ck("an unreadable store fails closed immediately", r == "raised" and len(calls) == 1)
finally:
    ex._unit_ledger_mode, ri.authorized_stake, R._cas_pause = saved_mode, saved_auth, saved_pause
print(f"\n{len(OK)} passed, {len(BAD)} failed"); raise SystemExit(1 if BAD else 0)
