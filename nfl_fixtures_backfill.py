"""Dec 4 (Peter: "get all nfl data from week 1"): one billable /fixtures call per week, NFL (tournament 31),
from the season opener to the replay's original start, written to oddspapi/fixtures_nfl_backfill.json in the same shape
as fixtures.json. Reference data only (ids, teams, start times). Prints counts only."""
import json
from datetime import datetime, timedelta, timezone
import clv_ledger as cl

LO, HI = datetime(2026, 9, 8, tzinfo=timezone.utc), datetime(2026, 10, 21, tzinfo=timezone.utc)
out, calls, d0 = {}, 0, LO
while d0 < HI:
    d1 = min(d0 + timedelta(days=7), HI)
    d = cl.api("/fixtures", True, tournamentId=cl.TOURN["NFL"], **{"from": d0.strftime("%Y-%m-%d"), "to": d1.strftime("%Y-%m-%d")})
    calls += 1
    rows = d if isinstance(d, list) else []
    for f in rows:
        if not f.get("fixtureId"):
            continue
        out[f["fixtureId"]] = {"lg": "NFL", "start": f.get("startTime"), "status": f.get("statusId"),
                               "p1": " ".join(str(f.get(k) or "") for k in ("participant1Name", "participant1ShortName", "participant1Abbr")),
                               "p2": " ".join(str(f.get(k) or "") for k in ("participant2Name", "participant2ShortName", "participant2Abbr")),
                               "n1": f.get("participant1Name"), "n2": f.get("participant2Name")}
    print(f"week from {d0:%Y-%m-%d}: {len(rows)} fixtures")
    d0 = d1
json.dump({"fixtures": out, "note": "NFL fixtures Sep 8 - Oct 21 2026 for the fair-value replay"}, open("oddspapi/fixtures_nfl_backfill.json", "w"), indent=0)
print(f"calls {calls}, NFL fixtures {len(out)}")
