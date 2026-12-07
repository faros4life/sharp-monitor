"""Dec 7 (Peter, 11:16 AM: "MAKE IT SAY MANUAL"): a BM1 bot order that ends with nothing filled becomes his manual play -
only when the order store proves no bot fill or open order is left, and only before the start."""
import sys
from datetime import datetime, timezone

import executor as ex

OK, BAD = [], []


def ok(name, cond, info=""):
    (OK if cond else BAD).append(name)
    print(("PASS " if cond else "FAIL ") + name + ("" if cond else f"  {str(info)[:300]}"))


BASE = "NFL|Cincinnati Bengals @ Cleveland Browns|total|UNDER"
NOW = datetime(2026, 12, 6, 17, 40, tzinfo=timezone.utc)
ROW = {"key": "bm1|" + BASE, "source": "bm1", "start_utc": "2026-12-06T18:00:00Z", "bm1_alert": -115, "bm1_fair": -111,
       "live_rest": {"status": "placed", "order_id": "C3", "book": "novig"}}
X = {"client_id": "C3", "label": "NFL Cincinnati Bengals @ Cleveland Browns | Under 40 (-111)", "play_key": BASE}
STATE = {"rows": [ROW], "fills": {"V3": {"client_id": "C3", "state": "CANCELED", "play_key": BASE}}, "tokens": set()}
SENT = []
ex.registry.rows = lambda: STATE["rows"]
ex.registry.fills = lambda: STATE["fills"]
ex.registry.enabled = lambda: True
ex.registry.claim_token = lambda t: (t not in STATE["tokens"]) and (STATE["tokens"].add(t) or True)
ex.registry.mark_handled = lambda toks, why: None
ex.push = lambda title, body, mirror=True: SENT.append((title, body)) or True
run = lambda x=X, head="NOVIG NO FILL", fq=0, now=NOW: ex.bm1_nofill_manual(x, head, fq, BASE, now=now)

ok("the last bid ended empty -> MANUAL PLAY sent", run() is True and SENT
   and SENT[-1][0].startswith("\U0001F7E2 MANUAL PLAY — ACTION REQUIRED"), SENT[-1:])
ok("...at the alert price, with the minimum, the size and the minutes left",
   SENT and all(s in SENT[-1][1] for s in ("MINIMUM PRICE: -115 (the alert price)", "SIZE: $115.00 to win $100.00",
                                         "the bot's Novig order ended with nothing filled", "Starts in 20 min")), SENT[-1:])
ok("...and once only (the same manual token the executor uses)", run() is False and len(SENT) == 1)
ok("the token is the executor's own: the bot will not bet this play later",
   ex.bm1_tok("m", {"sport": "NFL", "game": "Cincinnati Bengals @ Cleveland Browns", "bet": "Under 40 (-115)"}) in STATE["tokens"])
STATE["tokens"].clear()
ok("a fill on the report itself -> no manual play", run(fq=500) is False)
ok("a report that is not a no-fill -> no manual play", run(head="NOVIG STATUS UNKNOWN") is False)
ok("the game has started -> no manual play", run(now=datetime(2026, 12, 6, 18, 1, tzinfo=timezone.utc)) is False)
STATE["rows"] = [dict(ROW, live_order={"status": "placed", "order_id": "T1", "filled_stake": 50.0, "fills_read": True})]
ok("a take on the same play filled -> no manual play (no doubling)", run() is False)
STATE["rows"] = [dict(ROW, live_order={"status": "placed", "order_id": "T1", "filled_stake": None})]
ok("a take whose fill is unread -> no manual play (fail closed)", run() is False)
STATE["rows"] = [ROW, dict(ROW, live_rest={"status": "placed", "order_id": "C2", "book": "novig"})]
ok("another bid whose end is not on file -> no manual play", run() is False)
STATE["fills"]["V2"] = {"client_id": "C2", "state": "FILLED", "play_key": BASE}
ok("another bid filled -> no manual play", run() is False)
STATE["fills"]["V2"]["state"] = "CANCELED"
ok("every other bid proven ended empty -> manual play", run() is True)
STATE["tokens"].clear()
STATE["rows"] = []
ok("no BM1 order on file for the play -> no manual play", run() is False)

SRC = open("executor.py").read()
br = SRC[SRC.index('if p.get("source") == "bm1" and BM1_LIVE and not p.get("bm1_round"):'):]
br = br[:br.index("lane_consume(p, r)")]
ok("executor: an empty take with no bid after it -> manual, after the order store was read",
   'if (_o.get("status") == "placed" and not _o.get("sent_to_runner") and BM1.get("known")' in br
   and 'bm1_alert(p, "manual", r=r, status=(' in br and "did not fill (the venue confirmed nothing matched)" in br)
ok("novig reports: the manual alert replaces the NO PLAY report",
   "bm1_nofill_manual(x, head, fq, _base)" in SRC and "_mute_nofill = True   # Dec 7 (Peter: \"MAKE IT SAY MANUAL\")" in SRC)
ok("a BM1 fill-or-kill no-fill is no longer muted, so it reaches this check",
   '_mute_nofill = head == "NOVIG NO FILL" and x.get("tif") != "GTT" and not _is_bm1' in SRC)
print(f"\n{len(OK)} passed, {len(BAD)} failed")
sys.exit(1 if BAD else 0)
