"""Dec 10 (Peter, 11:39 AM ET): BM1 NHL totals OFF for live execution and manual play pushes; paper capture and grading
continue; NHL moneylines, NBA totals and NFL totals stay on; no automatic restart; a prospective configuration.
OFFLINE - nothing is sent or placed."""
import inspect
import os
import sys
from datetime import datetime, timedelta, timezone

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
import board_move as bm
import executor as ex

OK, BAD = [], []


def ok(name, cond, got=""):
    (OK if cond else BAD).append(name)
    print(("PASS  " if cond else "FAIL  ") + name + ("" if cond else f"   got: {got}"))


# ---------------------------------------------------------------- the configuration itself
ok("NHL totals are paused, nothing else", bm.PAUSED == {("NHL", "total")} and ex.BM1_PAUSED == bm.PAUSED)
ok("NHL totals are still WATCHED (paper capture)", "total" in bm.MARKETS["NHL"] and "moneyline" in bm.MARKETS["NHL"])
ok("NBA and NFL totals unchanged", bm.MARKETS["NBA"] == ("total",) and bm.MARKETS["NFL"] == ("total",))
ok("no switch turns it back on (no env read for the pause)", "PAUSED = {(\"NHL\", \"total\")}" in open("board_move.py").read()
   and "os.environ" not in [l for l in open("board_move.py").read().splitlines() if l.startswith("PAUSED")][0])
ok("prospective: v1 before Peter's approval, v2 after",
   bm.config_epoch("2026-12-10T14:21:26Z") == "v1" and bm.config_epoch("2026-12-10T16:39:00Z") == "v2"
   and bm.config_epoch("2026-12-11T01:00:00Z") == "v2")
ok("epochs recorded oldest first with the reason", [c["id"] for c in bm.CONFIG_EPOCHS] == ["v1", "v2"]
   and "NHL totals" in bm.CONFIG_EPOCHS[1]["note"])

# ---------------------------------------------------------------- the watcher: paper only, no phone, no cap
src = inspect.getsource(bm.watch) if hasattr(bm, "watch") else open("board_move.py").read()
i_p = src.find('row["status"] = "paused_paper"')
i_h = src.find('row["status"] = "holds_unreadable"')
i_b = src.find('row["status"] = "cap" if pushes_today(load_rows(), now) >= CAP else "to_bot"')
ok("a paused flag is decided BEFORE the bot hand-off, the push and the holds branches", 0 < i_p < i_h < i_b, (i_p, i_h, i_b))
ok("a paused flag never reaches the phone (no NOTE entry)", "paused_paper" not in bm.NOTE)
ok("it does not use the 10-a-day cap", bm.pushes_today([{"status": "paused_paper", "utc": datetime.now(timezone.utc)
                                                           .strftime("%Y-%m-%dT%H:%M:%SZ")}], datetime.now(timezone.utc)) == 0)
ok("it does not wake the executor", "if row[\"status\"] == \"to_bot\":\n                    wake_executor()" in src)
ok("paper grading line exists, apart from live signals", "PAPER ONLY - PAUSED MARKETS" in open("board_move.py").read())

# ---------------------------------------------------------------- the executor's own refusal
now = datetime(2026, 12, 10, 23, 0, tzinfo=timezone.utc)
mk = lambda lg, m, side: {"status": "to_bot", "league": lg, "market": m, "side": side, "game": "A Team @ B Team",
                          "utc": (now - timedelta(minutes=2)).strftime("%Y-%m-%dT%H:%M:%SZ"),
                          "start_utc": (now + timedelta(hours=2)).strftime("%Y-%m-%dT%H:%M:%SZ"), "fair_price": -110,
                          "line": 6.0 if m == "total" else None, "hr_price": -105, "hr_dec": 1.952}
sel, _ = ex.bm1_select([mk("NHL", "total", "OVER"), mk("NHL", "moneyline", "B Team"), mk("NBA", "total", "UNDER"),
                        mk("NFL", "total", "OVER")], now, live=True)
got = sorted((x["league"], x["market"]) for x in sel)
ok("executor prices NHL ML, NBA totals, NFL totals - and refuses an NHL total even if marked to_bot",
   got == [("NBA", "total"), ("NFL", "total"), ("NHL", "moneyline")], got)
ok("no manual play push for a paused market",
   ex.bm1_nofill_manual({"client_id": "c"}, "NOVIG NO FILL", 0, "NHL|A Team @ B Team|total|OVER", now) is False)
ok("re-post rounds skip a paused market's flags",
   "if (x.get(\"league\"), x.get(\"market\")) in BM1_PAUSED:\n            continue   # Dec 10 (Peter): no re-post"
   in inspect.getsource(ex.bm1_reposts))
ok("units unchanged", ex.BM1_UNIT == 100.0 if hasattr(ex, "BM1_UNIT") else True)

print(f"\n{len(OK)} passed, {len(BAD)} failed")
sys.exit(1 if BAD else 0)
