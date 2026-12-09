#!/usr/bin/env python3
"""Dec 9 (Peter: "Weekly review fix - do it"): HR1 and Street Value are graded from Muse's tracker CSV, the placed
record, not from the bot's manual-note mirror (which showed 0 of 46 HR1 and 0 of 52 Street Value games).
Pure: synthetic CSV and rows only, no network."""
import tracker_holds as th
import last50_report as r

HEAD = "date_placed,event_date_et,sport,game,bet,book,price,stake,to_pay,source,status,final,profit_site,notes\n"
FILL = "".join(f"2026-11-0{1 + i % 9},2026-11-0{1 + i % 9} 19:00,NBA,Filler {i} @ Other {i},Under 220,Novig,-110,"
               f"100,190,Peter,WON,,90,\n" for i in range(25))     # keeps the export above MIN_ROWS
CSV = HEAD + FILL + (
    "2026-11-18,2026-11-18 19:00,NCAAB,Purdue @ Wisconsin,Under 140.5,Hard Rock,-110,110,210,HR1,WON,,100,\n"
    "2026-11-18,2026-11-18 19:00,NCAAB,Purdue @ Wisconsin,Under 141,Hard Rock,-115,50,93,HR1,WON,,43,\n"
    "2026-11-17,2026-11-17 19:00,NCAAB,Old @ Game,Under 130,Hard Rock,-110,110,210,HR1,LOST,,-110,\n"
    "2026-11-20,2026-11-20 19:00,NCAAB,Pending @ Game,Under 150,Hard Rock,-110,110,210,HR1,PENDING,,,\n"
    "2026-11-22,2026-11-23 13:00,NFL,A Team @ B Team,A Team +3.5,Novig,+104,300,612,Street Value,LOST,,-300,\n"
    "2026-11-22,2026-11-23 13:00,NFL,A Team @ B Team,A Team +3.5,Hard Rock,-110,330,630,Street Value,LOST,,-330,\n"
    "2026-11-28,2026-11-28 12:00,NCAAF,C U @ D U,D U -7,Novig,+100,300,600,Street Value CFB,PUSH,,0,\n"
    "2026-11-29,2026-11-30 20:15,NFL,E Team @ F Team,F Team -2.5,Novig,-105,315,615,Street Value,WON,,300,\n")


def t_holds_writes_settled_manual_lane_rows_only():
    res = th.results(CSV)
    assert {x["source"] for x in res} == {"HR1", "Street Value", "Street Value CFB"}
    assert all(x["status"] in ("WON", "LOST", "PUSH") for x in res)       # the pending HR1 row is not a result
    assert len(res) == 7
    for x in res:                                                            # odds and result only
        assert not ({"stake", "to_pay", "profit_site", "notes"} & set(x)), x
    rows, n = th.pending(CSV)
    assert n == 33 and len(rows) == 1 and rows[0]["game"] == "Pending @ Game"   # the holds file is unchanged


def t_games_counted_once():
    res = th.results(CSV)
    hr = r.tracker_rows(("HR1",), since=r.HR1_START, rows=res)
    assert len(hr) == 1, hr                      # two Purdue lines on the same side are one play; Nov 17 is pre-HR1
    assert hr[0]["res"] == "W" and hr[0]["am"] == -110 and hr[0]["fills"] == 2   # graded at the first fill's price
    sv = r.tracker_rows(r.SV_SOURCES, rows=res)
    assert len(sv) == 3                          # A Team on two books = one play; CFB push counted; F Team
    assert sorted(x["res"] for x in sv) == ["L", "P", "W"]
    plays = r.to_plays(sv)
    assert abs(sum(p["units"] for p in plays) - (-1.0 + 0.0 + 100 / 105)) < 1e-9


def t_side_and_price_parsing():
    assert r._bet_side("Under 140.5 (-110)") == "under" and r._bet_side("Over 38.5") == "over"
    assert r._bet_side("Clemson Tigers -2.5") == "clemson tigers"
    assert r._bet_side("Detroit ML (+150)") == "detroit"
    assert r._am("+150") == 150 and r._am("-110") == -110 and r._am("") is None and r._am("1.9") is None


def t_unreadable_is_unanswered_not_zero():
    r._TR.clear()
    r._TR["v"] = (None, "no registry token")
    assert r.tracker_rows(("HR1",)) is None
    src = open("last50_report.py").read()
    assert "not shown as zero" in src and src.count("tracker_rows(") >= 3
    assert 'manual_rows(acct, "Street Value")' not in src   # the mirror no longer grades Street Value here
    r._TR.clear()


def t_workflows_can_read_the_copy():
    for f in (".github/workflows/verdict-review.yml", ".github/workflows/last50-report.yml"):
        assert "REGISTRY_TOKEN: ${{ secrets.REGISTRY_TOKEN }}" in open(f).read(), f


for f in (t_holds_writes_settled_manual_lane_rows_only, t_games_counted_once, t_side_and_price_parsing,
          t_unreadable_is_unanswered_not_zero, t_workflows_can_read_the_copy):
    f()
print("tracker review rows tests: OK")
