"""Dec 20 (Peter: "send me the alert on telegram 50k 25k"): TWIN MONEY - NFL, $50k+ new money on one exchange and $25k+
on a second, same side. Fires once, only when fresh, logged for grading; a failed send is retried. No network."""
import os
import sys
from datetime import datetime, timedelta, timezone

ROOT = os.path.join(os.path.dirname(os.path.abspath(__file__)), "..")
sys.path.insert(0, ROOT)
os.chdir(ROOT)
import twin_money as tw

P = F = 0


def ok(name, cond):
    global P, F
    if cond:
        P += 1
    else:
        F += 1
        print("FAIL", name)


NOW = datetime(2026, 12, 20, 15, 0, tzinfo=timezone.utc)
iso = lambda d: d.strftime("%Y-%m-%dT%H:%M:%SZ")
START = iso(NOW + timedelta(hours=16))   # first money ~16h before kickoff: inside the 12-24h Telegram band


def al(book, teams, side, line, usd, mins_ago, market="spread", league="NFL", start=START, label="JAX +3.5"):
    return dict(book=book, league=league, date="2026-12-20", teams=teams, game=" @ ".join(teams), market=market,
                side=side, line=line, side_label=label, new_money=usd, alerted_utc=iso(NOW - timedelta(minutes=mins_ago)),
                start_utc=start, best_price=0.485, best_price_book="kalshi")


TK = ["Jacksonville Jaguars", "Houston Texans"]
TN = ["Houston Texans", "Jacksonville Jaguars"]   # another book lists the teams the other way round
now_s = NOW.timestamp()

A = [al("novig", TN, 1, 3.5, 30e3, 50), al("kalshi", TK, 0, 3.5, 60e3, 10)]
c = tw.completions(tw.candidates(A, now_s))
ok("$30k Novig + $60k Kalshi on Jaguars +3.5 completes TWIN MONEY", len(c) == 1 and c[0]["at"]["book"] == "kalshi")
ok("... per-exchange money recorded", c and c[0]["books"] == {"novig": 30e3, "kalshi": 60e3})
ok("two $40k exchanges do NOT (needs one at $50k)", not tw.completions(tw.candidates(
    [al("novig", TN, 1, 3.5, 40e3, 50), al("kalshi", TK, 0, 3.5, 40e3, 10)], now_s)))
ok("$90k on ONE exchange (two alerts) does not", not tw.completions(tw.candidates(
    [al("kalshi", TK, 0, 3.5, 60e3, 50), al("kalshi", TK, 0, 3.5, 30e3, 10)], now_s)))
ok("opposite sides never combine (Texans -3.5 + Jaguars +3.5)", not tw.completions(tw.candidates(
    [al("novig", TN, 0, -3.5, 60e3, 50), al("kalshi", TK, 0, 3.5, 30e3, 10)], now_s)))
ok("a $20k alert never counts", not tw.completions(tw.candidates(
    [al("novig", TN, 1, 3.5, 20e3, 50), al("kalshi", TK, 0, 3.5, 60e3, 10)], now_s)))
ok("NBA never counts", not tw.completions(tw.candidates(
    [al("novig", TN, 1, 3.5, 60e3, 50, league="NBA"), al("kalshi", TK, 0, 3.5, 60e3, 10, league="NBA")], now_s)))
ok("an alert after kickoff never counts", not tw.candidates(
    [al("kalshi", TK, 0, 3.5, 60e3, 10, start=iso(NOW - timedelta(minutes=30)))], now_s))
ok("note says PAPER ONLY and shows both exchanges", c and "PAPER ONLY" in tw.note(c[0]) and "Kalshi $60k" in tw.note(c[0])
   and "Novig $30k" in tw.note(c[0]))
ok("note shows the price as American and implied %", c and "+106" in tw.note(c[0]) and "48.5% implied" in tw.note(c[0]))

both = tw.mark_conflicts(tw.completions(tw.candidates(A + [al("novig", TN, 0, -3.5, 60e3, 40, label="HOU -3.5"),
                                                            al("prophetx", TK, 1, -3.5, 30e3, 20, label="HOU -3.5")], now_s)))
ok("both sides completing are flagged as a conflict", len(both) == 2 and all(x["conflict"] for x in both))
ok("... and the note warns", "OTHER side" in tw.note(both[0]))
ok("a one-sided completion is not flagged", not tw.mark_conflicts(list(c))[0]["conflict"])

# main(): fresh -> sent once and logged; repeat -> nothing; failed send -> not logged (retried)
import registry
import json
import tempfile
import liquidity_monitor as lm
store = {}
registry.read_json = lambda p, timeout=15: (store.get(p), None if p in store else "http 404")
registry.put_json = lambda p, obj, message="": (store.__setitem__(p, json.loads(json.dumps(obj))) or True)
lm.now_utc = lambda: NOW
sent = []


class FakeEx:
    ok_ = True

    @staticmethod
    def tg_push(title, text):
        sent.append(text)
        return FakeEx.ok_, FakeEx.ok_


sys.modules["executor"] = FakeEx
f = tempfile.NamedTemporaryFile("w", suffix=".json", delete=False)
json.dump(A, f)
f.close()
FakeEx.ok_ = False
ok("failed send -> exit 1", tw.main(f.name) == 1)
ok("... and not logged, so the next run retries", not store.get(tw.FIRED))
FakeEx.ok_ = True
ok("next run sends", tw.main(f.name) == 0 and len(sent) == 2)
ok("... and logs it for grading", len(store[tw.FIRED]) == 1 and next(iter(store[tw.FIRED].values()))["notified"] is True)
ok("a repeat run never re-sends", tw.main(f.name) == 0 and len(sent) == 2)
old = [al("novig", TN, 1, 3.5, 30e3, 120, label="X"), al("kalshi", TK, 0, 3.5, 60e3, 90, label="X")]
store.clear()
json.dump(old, open(f.name, "w"))
ok("a side completed 90 minutes ago is logged silently, no alert", tw.main(f.name) == 0 and len(sent) == 2
   and next(iter(store[tw.FIRED].values()))["fresh"] is False)
store.clear()
registry.read_json = lambda p, timeout=15: (None, "http 500")
ok("unreadable fired log -> no alert at all (never double-send)", tw.main(f.name) == 1 and len(sent) == 2)
# Dec 20 lock: first alert per game only; moneyline signals are played as the same team's Kalshi spread
store.clear()
registry.read_json = lambda p, timeout=15: (store.get(p), None if p in store else "http 404")
sent.clear()
ml = [al("novig", TN, 1, None, 30e3, 20, market="moneyline", label="Jacksonville"),
      al("kalshi", TK, 0, None, 60e3, 10, market="moneyline", label="Jacksonville")]
tot = [al("novig", TK, "OVER", 44.5, 60e3, 8, market="total", label="Over 44.5"),
       al("kalshi", TK, "OVER", 44.5, 30e3, 5, market="total", label="Over 44.5")]
import liquidity_monitor as lm
lm.k_paged = lambda path, key, params: [{"title": "Jacksonville at Houston", "event_ticker": "KXNFLSPREAD-26DEC20JAXHOU",
    "markets": [{"ticker": "T-HOU3", "yes_sub_title": "Houston wins by over 3.5 points", "floor_strike": 3.5,
                 "yes_bid_dollars": "0.51", "yes_ask_dollars": "0.53"},
                {"ticker": "T-HOU7", "yes_sub_title": "Houston wins by over 7.5 points", "floor_strike": 7.5,
                 "yes_bid_dollars": "0.30", "yes_ask_dollars": "0.32"}]}]
json.dump(ml + tot, open(f.name, "w"))
ok("ML signal fires (first TWIN on the game, 12-24h band)", tw.main(f.name) == 0 and len(sent) == 1)
rec = [v for v in store[tw.FIRED].values() if v.get("market") == "moneyline"][0]
ok("... played as Jaguars +3.5 (NO on Houston -3.5) at 1 - 0.51 = 0.49", rec["bet"]["line"] == 3.5 and rec["bet"]["taker"] == "no"
   and rec["bet"]["price"] == 0.49 and rec["bet"]["after_fee"] == 0.51)
ok("... the note says PLAY AS SPREAD", "PLAY AS SPREAD: Jacksonville Jaguars +3.5" in sent[0])
ok("the later total on the same game is logged, not sent (Telegram = first TWIN per game only)", len(sent) == 1
   and any(v.get("skipped") for v in store[tw.FIRED].values()))
ok("the 1st alert says so", "1st TWIN MONEY alert on this game" in sent[0])
ok("the alert counts this side's new-money alerts", "This side: 2 new-money alerts" in sent[0])
ok("the alert says when money first came and how long before kickoff", "First money on this side:" in sent[0] and "before kickoff" in sent[0])
ok("the alert reports the other side", "Other side: no new-money alerts" in sent[0])
lm.get = lambda url, params=None, tries=3: {"market": {"result": "no"}}
lm.now_utc = lambda: NOW + timedelta(hours=20)
tw.main(f.name)
rec = [v for v in store[tw.FIRED].values() if v.get("market") == "moneyline"][0]
ok("only the first TWIN per game is graded", sum(1 for v in store[tw.FIRED].values() if v.get("bet")) == 1)
ok("graded from Kalshi's result: NO wins -> W at 1/0.51 - 1", rec["result"] == "W" and abs(rec["units"] - (1 / 0.51 - 1)) < 1e-3)
# names spelled differently per venue still match (Dec 20 bug)
k1 = dict(al("kalshi", ["Jacksonville", "Houston"], "Jacksonville", 3.5, 60e3, 30), side="Jacksonville")
n1 = dict(al("novig", TN, "Jacksonville Jaguars", 3.5, 30e3, 20), side="Jacksonville Jaguars")
oth = dict(al("novig", TN, "Houston Texans", -3.5, 40e3, 25, label="HOU -3.5"), side="Houston Texans")
cc = tw.completions(tw.candidates([k1, n1, oth], NOW.timestamp()))
ok("Kalshi 'Jacksonville' + Novig 'Jacksonville Jaguars' complete TWIN", len(cc) == 1)
ok("... other side's $40k Texans money is counted", cc and cc[0]["other_n"] == 1 and cc[0]["other_usd"] == {"novig": 40000})
# Telegram only in the 12-24h band (first money on the side 12-24h before kickoff)
store.clear(); sent.clear()
registry.read_json = lambda p, timeout=15: (store.get(p), None if p in store else "http 404")
lm.now_utc = lambda: NOW
near = iso(NOW + timedelta(hours=3))
json.dump([al("novig", TN, 1, 3.5, 30e3, 20, start=near), al("kalshi", TK, 0, 3.5, 60e3, 10, start=near)], open(f.name, "w"))
ok("a TWIN whose money came 3h before kickoff is logged but NOT sent", tw.main(f.name) == 0 and not sent
   and next(iter(store[tw.FIRED].values()))["push_band"] is False)

# Dec 21: old fired-log rows (no date, Kalshi team spellings) still count as the earlier TWIN on the game
old = {"alert_utc": "2026-12-20T08:50:23Z", "start_utc": "2026-12-20T21:25:00Z", "game": "Dallas Cowboys @ Los Angeles Rams",
       "teams": ["Dallas Cowboys", "Los Angeles Rams"], "game_key": "x"}
fx = tw.rec_fixture(old)
ok("old row gets its date from start (ET)", fx["date"] == "2026-12-20")
ok("old row matches the Kalshi-spelled game", tw.same_fixture(fx, {"date": "2026-12-20", "teams": ["Dallas", "Los Angeles R"]}))
skip = {"alert_utc": "2026-12-20T04:36:39Z", "start_utc": "2026-12-20T21:25:00Z", "game": "Denver Broncos @ Las Vegas Raiders"}
ok("old skip row with no teams parses them from the game", tw.same_fixture(tw.rec_fixture(skip), {"date": "2026-12-20", "teams": ["Denver", "Las Vegas"]}))
os.unlink(f.name)

print(f"{P} passed, {F} failed")
sys.exit(1 if F else 0)
