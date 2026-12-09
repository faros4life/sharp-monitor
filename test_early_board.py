#!/usr/bin/env python3
"""Early Board replay (Dec 9): the registered pieces that decide the verdict. Pure, no history cache."""
import early_board as eb


def t_unmoved_threshold():
    assert eb.UNMOVED_PTS == 1.5 and eb.LEAD_H == 2.0 and eb.N_MIN == 100
    assert eb.unmoved(0.50, 0.514) and not eb.unmoved(0.50, 0.515) and not eb.unmoved(0.52, 0.50)


def t_games_once():
    rows = [{"fid": "f1", "mk": "total", "side": "OVER", "t0": 3}, {"fid": "f1", "mk": "total", "side": "OVER", "t0": 1},
            {"fid": "f1", "mk": "total", "side": "UNDER", "t0": 2}, {"fid": "f1", "mk": "moneyline", "side": "X", "t0": 5}]
    out = eb.dedupe(rows)
    assert len(out) == 3 and [r["t0"] for r in out if r["side"] == "OVER"] == [1]


def t_verdicts():
    assert eb.verdict(99, 2.0, 0.01, 0.2) == ("INSUFFICIENT DATA", "INSUFFICIENT DATA")
    assert eb.verdict(150, 1.0, 0.0, 0.2) == ("PASS", "PASS")
    assert eb.verdict(150, 1.0, -0.05, 0.2) == ("FAIL", "PASS")      # the two wordings differ exactly here
    assert eb.verdict(150, -0.1, 0.01, 0.2) == ("FAIL", "FAIL")      # CLV must be positive
    assert eb.verdict(150, 1.0, -0.3, -0.01) == ("FAIL", "FAIL")


def t_prices_and_venues():
    assert abs(eb.am_dec(-110) - 1.909090909) < 1e-6 and eb.am_dec(150) == 2.5
    assert eb.units("W", 2.5) == 1.5 and eb.units("L", 2.5) == -1.0 and eb.units("P", 2.5) == 0.0
    assert "polymarket" not in eb.BOOK            # Polymarket Global is never priced as Polymarket US
    assert eb.bet_text({"market": "total", "side": "UNDER", "line": 237.5}) == "Under 237.5"
    assert eb.bet_text({"market": "moneyline", "side": "Detroit"}) == "Detroit ML"


def t_cluster_interval():
    rows = [{"fid": f"g{i}", "clv": 1.0} for i in range(30)]
    m, lo, hi = eb.boot_ci(rows, "clv", B=200)
    assert m == lo == hi == 1.0


for f in (t_unmoved_threshold, t_games_once, t_verdicts, t_prices_and_venues, t_cluster_interval):
    f()
print("early board tests: OK")
