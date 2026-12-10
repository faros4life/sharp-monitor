"""Dec 10 (Peter, 12:11 PM: "yes"): BM1 never takes worse than the original Hard Rock alert price. The 2c ProphetX /
Novig allowance no longer applies to BM1 (the same zero allowance a 12K-fair play has). Every other lane unchanged.
OFFLINE - nothing is sent or placed."""
import sys

import executor as ex

OK, BAD = [], []


def ok(name, cond, got=""):
    (OK if cond else BAD).append(name)
    print(("PASS  " if cond else "FAIL  ") + name + ("" if cond else f"   got: {got}"))


# ---------------------------------------------------------------- the allowance by lane
bm1 = {"source": "bm1"}
ok("BM1: 0 cents on Novig and ProphetX", (ex.take_tol_cents(bm1, "novig"), ex.take_tol_cents(bm1, "prophetx")) == (0, 0))
ok("Lane 1 unchanged: 2 cents on Novig / ProphetX, 0 on Kalshi",
   (ex.take_tol_cents({"source": "rules"}, "novig"), ex.take_tol_cents({"source": "rules"}, "prophetx"),
    ex.take_tol_cents({"source": "rules"}, "kalshi")) == (2, 2, 0))
ok("Board V4 unchanged: 2 cents on Novig", ex.take_tol_cents({"source": "board"}, "novig") == 2)
ok("12K (not fair-priced) unchanged: 2 cents on Novig", ex.take_tol_cents({"source": "12k"}, "novig") == 2)
ok("12K fair-priced unchanged: 0", ex.take_tol_cents({"source": "12k", "k12_fair": True}, "novig") == 0)
ok("DOGS unchanged", ex.take_tol_cents({"source": "dogs"}, "kalshi") == ex.DOGS_TOL_CENTS)
ok("the shared constant is unchanged (2c)", ex.PX_TOL_CENTS == 2)

src = open("executor.py").read()
ev = src.split("def evaluate(")[1].split("\ndef fmt_line(")[0]
ok("evaluate(): BM1 joins the zero-allowance rule (gate AND order threshold use px_tol)",
   'fair0 = isinstance(p, dict) and (bool(p.get("k12_fair")) or p.get("source") == "bm1")' in ev
   and "if fair0:   # Dec 9" in ev and "px_tol = 0.0" in ev)
ok("evaluate(): the line-conversion allowance is zero too (_tolc)", "def _tolc(b):\n        if fair0:" in ev)
ok("evaluate(): recorded for the order-time re-check", '"fair0": fair0' in ev)


# ---------------------------------------------------------------- the order-time re-check, behaviourally
def play(source, alert_af, px_tol_cents):
    tol = ex.american_to_prob(ex.cents_worse(alert_af, px_tol_cents)) - ex.american_to_prob(alert_af)
    return {"live": {"book": "novig", "line": 39.5, "px": {"thr": ex.cents_worse(alert_af, px_tol_cents)}, "risk": 100.0},
            "reval": {"al": "x", "mtype": "total", "side": "OVER", "price": alert_af, "teams": ("A", "B"),
                      "line": 39.5, "alert_af": alert_af, "alert_cost": ex.american_to_prob(alert_af),
                      "px_tol": tol, "hp": 0.02, "fair0": source == "bm1"},
            "play": {"sport": "NFL", "game": "A @ B", "bet": f"Over 39.5 ({alert_af})", "source": source}}


def ladder(am):
    return {"status": "ok", "best_price_american": am, "best_price_american_qual": am,
            "best_price_american_displayed": am, "line": 39.5, "point": 39.5,
            "buy_levels": [{"price": ex.american_to_prob(am), "american": am, "dollars": 5000.0}],
            "outcome_id": "oid-1"}


def reval(r, am):
    orig = ex.reread_book
    try:
        ex.reread_book = lambda book, ln, rv: ladder(am)
        return ex.revalidate(r, 100.0)
    finally:
        ex.reread_book = orig


got = reval(play("bm1", -110, 0), -111)
ok("BM1 alert -110: Novig at -111 (1c worse) is REFUSED at the order", got[0] is False, got[:2])
got = reval(play("bm1", -110, 0), -112)
ok("BM1 alert -110: -112 (2c worse) is REFUSED", got[0] is False, got[:2])
got = reval(play("bm1", -110, 0), -110)
ok("BM1 alert -110: -110 (the alert price) is allowed", got[0] is True, got[:2])
got = reval(play("bm1", -110, 0), -105)
ok("BM1 alert -110: -105 (better) is allowed", got[0] is True, got[:2])
got = reval(play("board", -110, 2), -111)
ok("Board V4 alert -110: -111 still allowed (its 2c unchanged)", got[0] is True, got[:2])

print(f"\n{len(OK)} passed, {len(BAD)} failed")
sys.exit(1 if BAD else 0)
