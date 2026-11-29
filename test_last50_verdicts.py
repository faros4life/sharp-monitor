#!/usr/bin/env python3
"""last50_report feeds verdict_core from its own rows, units only. OFFLINE."""
import os, sys, tempfile
import last50_report as R
OK, BAD = [], []
def ck(n, g, w): (OK if g == w else BAD).append(n); print(("  ok   " if g == w else "  FAIL ") + f"{n}: got {g!r} want {w!r}")
rows = [{"ts": "2026-11-20T01:00:00Z", "game": "A @ B", "key": "nba|a @ b|total|under", "am": -110, "res": "W", "clv": 1.2, "lg": "NBA", "kind": "total"},
        {"ts": "2026-11-21T01:00:00Z", "game": "C @ D", "am": 105, "res": "L", "clv": None},
        {"ts": "2026-11-22T01:00:00Z", "game": "E @ F", "am": -110, "res": "P", "clv": None},
        {"ts": "2026-11-23T01:00:00Z", "game": "G @ H", "am": -110, "res": None, "clv": None}]
p = R.to_plays(rows)
ck("ungraded rows are dropped; W/L/P kept", len(p), 3)
ck("W at -110 is +0.909u, L is -1u, P is 0u", [round(x["units"], 3) for x in p], [0.909, -1.0, 0.0])
ck("day is the ET date of the UTC time", p[0]["day_et"], "2026-11-19")
ck("game key prefers the play key", p[0]["game"], "nba|a @ b|total|under")
R.VERDICTS.clear()
R.VERDICTS.append(("TEST - live fills", "fill", R.VC.verdict(p)))
lines = R.verdict_lines(False)
ck("daily output is marked unofficial", "UNOFFICIAL" in lines[0], True)
ck("alert-basis labels are marked theoretical", any("THEORETICAL" in l for l in lines), True)
with tempfile.TemporaryDirectory() as d:
    cwd = os.getcwd(); os.chdir(d)
    try:
        R.write_verdicts_md(R.verdict_lines(True))
        md = open("VERDICTS.md").read()
    finally:
        os.chdir(cwd)
ck("VERDICTS.md is written on the review run", md.startswith("# VERDICTS"), True)
ck("VERDICTS.md carries no stake, profit or balance field", any(w in md.lower() for w in ("stake", "profit", "balance")), False)
print(f"\nPASS {len(OK)}   FAIL {len(BAD)}"); sys.exit(1 if BAD else 0)
