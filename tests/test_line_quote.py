import os, sys
sys.path.insert(0, os.path.join(os.path.dirname(os.path.abspath(__file__)), ".."))
import line_quote as q
mk = lambda k, pts: {"key": k, "outcomes": [{"name": n, "point": p, "price": d} for n, p, d in pts]}
ev = {"bookmakers": [{"key": "novig", "markets": [mk("spreads", [("Cincinnati Bengals", -8.5, 1.96), ("Indianapolis Colts", 8.5, 2.0)]), mk("alternate_spreads", [("Cincinnati Bengals", -6.5, 1.7), ("Indianapolis Colts", -7, 5.0)])]},
                     {"key": "kalshi", "markets": [mk("alternate_spreads", [("Cincinnati Bengals", -6.5, 1.75), ("Cincinnati Bengals", -7, 1.8)])]}]}
r = q.rows(ev, "bengals", -7.0)
assert [(x[0], x[1]) for x in r][:1] == [(-7.0, "kalshi")] and {(x[0], x[1]) for x in r} == {(-7.0, "kalshi"), (-6.5, "novig"), (-6.5, "kalshi")}, r
k = next(x for x in r if x[1] == "novig"); assert abs(k[3] - 1.6793) < 1e-3          # Dec 28: Novig 0.03 take fee
assert next(x for x in r if x[1] == "kalshi")[3] < 1.8 and q.am(1.7) == -143 and q.am(2.1) == 110
print("ok")
