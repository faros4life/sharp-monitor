"""Dec 2: the two LA teams must never cross-match (E2: Utah @ Clippers graded from Utah @ Lakers)."""
import sharp_monitor as sm
cl = {"names": {sm._norm(x) for x in ("LA Clippers", "Clippers", "LA")}, "loc": sm._norm("LA"), "mascot": "clippers"}
lk = {"names": {sm._norm(x) for x in ("Los Angeles Lakers", "Lakers", "Los Angeles")}, "loc": sm._norm("Los Angeles"), "mascot": "lakers"}
for n in ("Los Angeles C", "Los Angeles Clippers", "LA Clippers", "Clippers"):
    assert sm.team_match(n, cl) and not sm.team_match(n, lk), n
for n in ("Los Angeles L", "Los Angeles Lakers", "Lakers"):
    assert sm.team_match(n, lk) and not sm.team_match(n, cl), n
print("la team match: OK")
