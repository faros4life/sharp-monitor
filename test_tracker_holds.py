"""Dec 6 (Peter: "I want you to check tracker"): Peter's open tracker bets block the other side in every lane.
OFFLINE - no network, no writes."""
import os
import sys

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
import positions
import tracker_holds as th

OK, BAD = [], []


def ck(name, got, want):
    (OK if got == want else BAD).append(name)
    print(("  PASS " if got == want else "  FAIL ") + f"{name}: got {got!r} want {want!r}")


HDR = "date_placed,event_date_et,sport,game,bet,book,price,stake,to_pay,source,status,final,profit_site,notes\n"
SETTLED = "2026-11-01,2026-11-01 13:00,NFL,A Team @ B Team,Under 46.5,Novig,-113,1,2,Bot,LOST,7-42,-1,x\n" * 25
OPEN = ("2026-12-01,2026-12-06 13:00,NFL,Jacksonville Jaguars @ Chicago Bears,Jacksonville Jaguars +3.5,Hard Rock,-110,1,2,"
        "Street Value,PENDING,,,\"note, with comma\"\n"
        "2026-12-01,2026-12-07 20:15,NFL,Dallas Cowboys @ Seattle Seahawks,Dallas Cowboys +7,Hard Rock,-110,1,2,Street Value,PENDING,,,x\n"
        "2026-12-05,2026-12-05 20:00,NCAAF,UCLA Bruins @ Indiana Hoosiers,Over 38.5,ProphetX,-110,1,2,HR1,PENDING,,,x\n"
        "2026-12-05,2026-12-05 20:00,NCAAF,UCLA Bruins @ Indiana Hoosiers,Over 38.5,ProphetX,-110,1,2,HR1,PENDING,,,x\n"
        "2026-12-01,2026-12-06 16:05,NFL,Arizona Cardinals @ LA Rams,Arizona Cardinals +9.5,Hard Rock,-110,1,2,SV,VOID,,,x\n"
        "2026-12-17,2026-12-17 20:15,NFL,San Francisco 49ers @ LA Chargers,San Francisco 49ers -1,Novig,-110,1,2,Street Value,,,,x\n")
BODY = "Full bet tracker export ... open rows are status PENDING.\n\n" + HDR + SETTLED + OPEN

# 1 the export parse: PENDING only, de-duplicated, no stakes copied
rows, n = th.pending(BODY)
ck("export: total rows counted", n, 31)
ck("export: open rows (PENDING or BLANK status), duplicate row once, VOID dropped", len(rows), 4)
ck("Dec 18: a blank-status row is an open bet", [r["status"] for r in rows if "49ers" in r["game"]], ["BLANK"])
ck("export: no stake / price / payout copied", sorted(rows[0]), ["bet", "book", "event_et", "game", "placed", "sport", "status"])
for bad, why in (("no header here", "no tracker header"), (HDR + OPEN, "truncated")):
    try:
        th.pending(bad)
        ck(f"export refused ({why})", "accepted", "refused")
    except ValueError as e:
        ck(f"export refused ({why})", why in str(e), True)

# 2 positions shape + the team/date conflict check every lane runs
pos = positions.tracker_rows_to_positions(rows)
ck("positions: spread, spread, total", [p["mtype"] for p in pos], ["spread", "spread", "total", "spread"])
H = {"tracker": pos}
JAX, CHI = "Jacksonville Jaguars", "Chicago Bears"
for game, teams in (("Jacksonville Jaguars @ Chicago Bears", (JAX, CHI)),
                    ("Jacksonville vs Chicago: Spread", ("Jacksonville", "Chicago")),
                    ("Jacksonville Jaguars at Chicago Bears", (JAX, CHI))):
    al = {"sport": "NFL", "game": game, "start_utc": "2026-12-06T18:00:00Z"}
    ck(f"Bears -3.5 vs held Jaguars +3.5 is a CONFLICT ({game})", positions.conflict(al, "spread", 1, teams, H),
       ("conflict", "tracker"))
    ck(f"Jaguars side is a duplicate ({game})", positions.conflict(al, "spread", 0, teams, H), ("duplicate", "tracker"))
al = {"sport": "NFL", "start_utc": "2026-12-08T01:15:00Z"}
ck("Seattle ML vs held Dallas +7 is a conflict (spread and ML are one play)",
   positions.conflict(al, "moneyline", 1, ("Dallas Cowboys", "Seattle Seahawks"), H), ("conflict", "tracker"))
al = {"sport": "NCAAF", "start_utc": "2026-12-06T01:00:00Z"}
ck("Under vs held Over is a conflict", positions.conflict(al, "total", "UNDER", ("UCLA Bruins", "Indiana Hoosiers"), H),
   ("conflict", "tracker"))
al = {"sport": "NFL", "start_utc": "2026-12-20T18:00:00Z"}
ck("a rematch two weeks later is NOT blocked", positions.conflict(al, "spread", 1, (JAX, CHI), H), None)
al = {"sport": "NFL", "start_utc": "2026-12-06T18:00:00Z"}
ck("an unrelated game is not blocked", positions.conflict(al, "spread", 1, ("Detroit Lions", "Atlanta Falcons"), H), None)

# 3 the reader: unreadable -> None (the run is blind and places nothing), readable -> positions
import registry
real = registry.read_json
registry.read_json = lambda path, timeout=15: (None, "HTTP 404")
ck("reader: unreadable file -> None (fail closed)", positions.tracker_positions(), None)
# Dec 12: the reader also reads holds/claude_open.json (Claude's tracker, a union) - this stub answers Muse's path only
registry.read_json = lambda path, timeout=15: (({"export_sent_utc": "2026-12-06T00:28:03Z", "rows": rows}, None)
                                               if path == positions.TRACKER_PATH else (None, "HTTP 404"))
ck("reader: rows -> positions", len(positions.tracker_positions() or []), 4)
registry.read_json = lambda path, timeout=15: ({"export_sent_utc": "2026-12-06T00:28:03Z"}, None)
ck("reader: a file with no rows list is unreadable, not empty", positions.tracker_positions(), None)
registry.read_json = real
ck("status line names the tracker", "Muse tracker checked" in positions.status_line({"tracker": []}), True)

# 4 the executor reads it with the venues and retries it like them
src = open("executor.py").read()
ck("executor: tracker read with the venue positions", '("tracker", positions.tracker_positions))}' in src, True)
ck("executor: tracker retried like a venue", '"tracker": positions.tracker_positions}' in src, True)
import executor
ck("executor: tracker has a display name (blind/notes lines)", "tracker" in executor.BOOK_NAME, True)

# 5 BM1 checks it too
import board_move as bm
row = {"league": "NHL", "game": "Colorado Avalanche @ New York Rangers", "market": "moneyline", "side": "New York Rangers",
       "start_utc": "2026-12-07T00:00:00Z"}
trk = positions.tracker_rows_to_positions([{"sport": "NHL", "game": "Colorado Avalanche @ New York Rangers",
                                            "bet": "Colorado Avalanche ML", "book": "Hard Rock", "event_et": "2026-12-06 19:00"}])
ck("BM1: other side held in the tracker", bm.tracker_status(row, trk), "other")
ck("BM1: same side held in the tracker", bm.tracker_status(dict(row, side="Colorado Avalanche"), trk), "same")
ck("BM1: nothing held", bm.tracker_status(row, []), None)
tot = dict(row, market="total", side="OVER", line=5.5)
trk2 = positions.tracker_rows_to_positions([{"sport": "NHL", "game": "Colorado Avalanche @ New York Rangers",
                                             "bet": "Under 5.5", "book": "Hard Rock", "event_et": "2026-12-06 19:00"}])
ck("BM1: Over vs a held Under", bm.tracker_status(tot, trk2), "other")
ck("BM1: run() withholds when the tracker is unreadable", "if held is None or trk is None:" in open("board_move.py").read(), True)

print(f"{len(OK)} passed, {len(BAD)} failed")
sys.exit(1 if BAD else 0)
