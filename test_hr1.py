#!/usr/bin/env python3
"""HR1 (Peter, 17 Nov 2026): the manual Hard Rock college-basketball alert rule, and its push wiring."""
import agree_rules as ar

GOOD = {"sport": "NCAAB", "book_key": "hardrockbet", "top25": False, "kind": "tot", "bet": "Under 140.5 (-110)",
        "price_after_fee": -110, "late": False, "alert_utc": "2026-11-17T18:00:00Z", "start_utc": "2026-11-18T00:00:00Z"}


def m(**kw):
    return dict(GOOD, **kw)


def t_rule():
    assert ar.hr1(GOOD) == (True, [])
    assert ar.hr1(m(kind="spr", bet="Duke -6.5 (-108)"))[0]                   # spreads in
    assert ar.hr1(m(book_key="hardrockbet_fl"))[0]                            # either Hard Rock key
    for bad, word in ((m(sport="NCAAF"), "college basketball"), (m(sport="NBA"), "college basketball"),
                      (m(book_key="prophetx"), "Hard Rock"), (m(book_key=None), "Hard Rock"),
                      (m(top25=True), "non-Top-25"), (m(top25=None), "non-Top-25"),
                      (m(bet="Over 140.5 (-110)"), "unders only"), (m(kind="ml", bet="Duke ML"), "unders only"),
                      (m(price_after_fee=-120), "outside"), (m(price_after_fee=-100), "outside"),
                      (m(price_after_fee=100), "outside"), (m(price_after_fee=None), "outside"),
                      (m(price_after_fee="x"), "unreadable"), (m(late=True), "late"),
                      (m(start_utc="2026-11-17T18:30:00Z"), "60 min"), (m(start_utc=None), "60 min")):
        ok, why = ar.hr1(bad)
        assert ok is False and any(word in w for w in why), (bad, why)
    assert ar.hr1(m(price_after_fee=-119))[0] and ar.hr1(m(price_after_fee=-101))[0]   # band is inclusive


def t_evaluated_before_the_mute_chain():
    """The defect that made HR1 dead on arrival: the chain opens with the non-Top-25 skip, and HR1 is non-Top-25 by
    definition, so every eligible alert was dropped before the push code ran (hr1_pushed stayed 0)."""
    s = open("sharp_monitor.py").read()
    i_eval = s.index("hr1_ok = hr1_sent = False")
    i_skip = s.index('if is_t25 is False and NCAAF_TOP25 == "filter" and not hr1_ok:')
    # Dec 4: the push gate became grade-aware (Grade B is paper-only). HR1 still sits in it, unmuted by grade.
    i_push = s.index("_push = ((PUSH_SHARP or p1_ok) and grade_pushes(grade)) or hr_ev or hr1_ok")
    assert i_eval < i_skip < i_push                       # decided BEFORE the chain that used to bypass it
    assert 'if is_t25 is False and NCAAF_TOP25 == "filter" and not hr1_ok:' in s
    # every other mute route is untouched
    for route in ('elif late and LATE_MODE == "mute":', 'elif repeat and REPEAT_MODE == "mute":',
                  "elif hr_dog(a):"):
        assert route in s and "hr1" not in s[s.index(route):s.index(route) + 120]
    # the record says PUSHED only where the push ran, not merely where the alert was eligible
    assert s.count("hr1_sent = True") == 1 and s.index("hr1_sent = True") < s.index("if hr1_sent:")
    assert 'if hr1_sent:' in s and 'e["hr1"] = True' in s
    # sent_to_phone / muted are NOT touched: R1 reads muted alerts and the Steam sent-to-phone test depends on it
    assert 'e["muted"] = bool(is_t25 is False and NCAAF_TOP25 == "filter")' in s


def t_manual_only():
    """HR1 can never place or propose a bet."""
    for f in ("executor.py", "book_live.py", "board_build.py", "lanes.py"):
        import os
        if os.path.exists(f):
            assert "hr1" not in open(f).read().lower(), f
    s = open("sharp_monitor.py").read()
    assert "HR1 MANUAL BET at HARD ROCK" in s and "log it to Muse as source HR1" in s
    assert "HR1 MANUAL " in s                              # the push title cannot read as a bot play


def t_live_path_uses_the_ISO_game_start():
    """Third HR1 defect, 18 Nov: the live check was handed a["start"], a DISPLAY string ("Tue 7:00 PM ET"), so
    lead_min returned None and hr1 rejected every alert on lead with no log line. hr1_pushed stayed 0 even after the
    chain was reordered. a["commence"] is the ISO start, the field the export already uses."""
    s = open("sharp_monitor.py").read()
    i = s.index("hr1_ok = hr1_sent = False")
    # Anchored to the end of the call, not a fixed width: a 1400-char window silently stopped
    # covering the call on Nov 24 when the flag-cut comment was added above it, and the failure
    # read as "the ISO start is gone" when the line was simply outside the slice.
    blk = s[i:s.index("hr1 check skipped", i)]
    assert '"start_utc": a["commence"]' in blk and '"start_utc": a["start"]' not in blk
    # a display-style start must not silently pass as a lead
    assert ar.lead_min({"alert_utc": "2026-11-17T23:20:00Z", "start_utc": "Tue 7:00 PM ET"}) is None
    assert ar.hr1(m(start_utc="Tue 7:00 PM ET"))[0] is False
    # the real shape works: 40 minutes is too close, 4 hours is fine
    assert ar.lead_min({"alert_utc": "2026-11-17T23:20:00Z", "start_utc": "2026-11-18T00:00:00Z"}) == 40.0
    assert ar.hr1(m(alert_utc="2026-11-17T23:20:00Z", start_utc="2026-11-18T00:00:00Z"))[0] is False
    assert ar.hr1(m(alert_utc="2026-11-17T20:00:00Z", start_utc="2026-11-18T00:00:00Z"))[0] is True


def t_never_sendable_is_not_in_the_population():
    """Peter, 18 Nov: "if blocked should not be part of the record". A Hard Rock spread UNDERDOG is never sent
    (his Nov 3 rule), so it can never be bet and must not inflate HR1's paper population - 34 of 132 plays were
    in that class. sharp_monitor.hr_dog stays the ONE live gate; the rule must agree with it on every alert."""
    import json
    import sharp_monitor as sm
    assert ar.hr1(m(kind="spr", bet="Nicholls St +28.5", point=28.5))[0] is False
    assert any("spread underdog" in w for w in ar.hr1(m(kind="spr", bet="X +3", point=3.0))[1])
    assert ar.hr1(m(kind="spr", bet="Duke -6.5", point=-6.5))[0] is True      # favourites still qualify
    assert ar.hr1(m(kind="tot", bet="Under 140.5 (-110)", point=140.5))[0] is True   # a total is not a dog
    # the rule and the live gate must never disagree on a real alert
    for a in json.load(open("alerts.json"))["alerts"]:
        dog = sm.hr_dog({"book": a.get("book_key"), "kind": a.get("kind"), "pt": a.get("point")})
        if dog:
            assert ar.hr1(a)[0] is False, a.get("bet")
    # the rule's population is the diagnostic, never the record
    import last50_report as l50
    assert len(l50.hr1_alert_rows()) > 50
    assert not hasattr(l50, "hr1_rows")           # the ambiguous name is gone


def t_record_is_live_plays_from_today():
    """Peter, 18 Nov: "start the hr1 fresh today with 0. We only count live plays." """
    import last50_report as l50
    assert l50.HR1_START == "2026-11-18"
    acct = {"manual": [
        {"src": "HR1", "t": "2026-11-18T19:00:00Z", "game": "A @ B", "bet": "Under 140.5", "am": -110, "res": "W",
         "clv": None, "rows": ["r1"]},
        {"src": "HR1", "t": "2026-11-17T19:00:00Z", "game": "C @ D", "bet": "E -6", "am": -110, "res": "W",
         "clv": None, "rows": ["r2"]},                       # before the start date: not HR1's record
        {"src": "Street Value", "t": "2026-11-18T19:00:00Z", "game": "E @ F", "bet": "G -3", "am": -110,
         "res": "W", "clv": None, "rows": ["r3"]},           # another source
    ]}
    rows = l50.hr1_live_rows(acct)
    assert len(rows) == 1 and rows[0]["ts"].startswith("2026-11-18")
    assert l50.hr1_live_rows({"manual": []}) == []           # fresh: zero plays
    for f in ("last50_page.py", "last50_report.py"):
        src = open(f).read()
        assert "hr1_live_rows" in src and "hr1_rows()" not in src


def t_push_wiring():
    s = open("sharp_monitor.py").read()
    assert "hr1_ok = hr1_sent = False" in s and "_ar.hr1(" in s
    assert "(not repeat) and" in s                                  # first alert per game/market/side only
    # hr1_ok must be bound on EVERY path: it is read outside the if/elif/else chain that computes it, so an alert
    # taking an earlier branch (the Hard Rock spread-dog skip) killed three runs on 17 Nov.
    init = [l for l in s.split("\n") if l.strip().startswith("hr1_ok = hr1_sent = False")]
    assert len(init) == 1 and len(init[0]) - len(init[0].lstrip()) == 20
    assert s.index("hr1_ok = hr1_sent = False") < min(s.index(x) for x in ("if hr1_ok:", "or hr1_ok)", "if hr1_ok else"))
    # Dec 4: Grade B became paper-only, so the gate is grade-aware - but HR1 sits OUTSIDE that condition and is
    # pushed at any grade, as are the Hard Rock mispricing pings.
    assert "_push = ((PUSH_SHARP or p1_ok) and grade_pushes(grade)) or hr_ev or hr1_ok" in s
    assert "notify if _push else" in s
    assert "live=p1_ok or hr1_ok" in s                              # ... and mirrored to Telegram
    assert "HR1 MANUAL " in s and "HR1 MANUAL BET at HARD ROCK" in s
    # HR1 must not reach any betting decision: no executor or gate reads it
    for f in ("executor.py", "book_live.py"):
        try:
            assert "hr1" not in open(f).read().lower().replace("hr1_", "")
        except FileNotFoundError:
            pass


def t_backtest_population():
    """The shipped rule must reproduce the population the decision was made on."""
    import json
    import clv_scorecard as sc
    rows, seen = [], set()
    for a in sorted(json.load(open("alerts.json"))["alerts"], key=lambda a: a.get("alert_utc") or ""):
        if a.get("result") not in ("W", "L", "P") or not ar.hr1(a)[0]:
            continue
        k = (str(a.get("start_utc"))[:10], frozenset(sc.toks(a.get("game"))), a.get("kind"), ar.side_of(a))
        if k in seen:
            continue
        seen.add(k)
        rows.append(a)
    w = sum(a["result"] == "W" for a in rows)
    # 18 Nov: the population is now what can ACTUALLY be sent - never-sendable Hard Rock spread dogs are out
    # (34 of the original 132), so the 124/81 at adoption became 98/61. This is a DIAGNOSTIC population; HR1's
    # record is hr1_live_rows, which starts at zero on 18 Nov.
    assert len(rows) >= 90 and w >= 55, (len(rows), w)
    assert all(((a.get("point") if a.get("point") is not None else a.get("pt")) or 0) <= 0
               or a.get("kind") not in ("spr", "rl") for a in rows)


def t_record_kept():
    """HR1 alerts stay on the record whether or not Peter bets them: the push flag is stored, and the rule's
    verdict is written beside it. An HR1 alert he skipped must never look like no alert at all."""
    s = open("sharp_monitor.py").read()
    assert 'if hr1_sent:' in s and 'e["hr1"] = True' in s          # push decision persisted on the durable event
    assert '"hr1_pushed": bool(e.get("hr1")),' in s              # ... and exported
    assert 'row["hr1_eligible"] = _ar.hr1(row)[0]' in s          # ... with the rule's verdict on the stored row
    assert s.index('e["hr1"] = True') > s.index("hr1_ok = hr1_sent = False")
    # the report reads the rule, not a hand-copied filter
    r = open("last50_report.py").read()
    assert "def hr1_alert_rows" in r and "ar.hr1(x)[0]" in r   # 18 Nov: renamed; the record is hr1_live_rows





def t_prices_at_alert():
    """Nov 17: every bettable venue's price for the alerted side, captured at alert time. Logging only."""
    import sharp_monitor as sm
    assert set(sm.BET_BOOKS) >= {"novig", "kalshi", "prophetx", "polymarket_us", "hardrockbet"}
    p = sm.book_prices([(224.5, -110, "novig"), (224.5, -105, "novig"), (224.5, -108, "kalshi"),
                        (224.5, -112, "pinnacle"), (224.5, -109, "betonlineag"), (224.5, None, "prophetx")], "NBA")
    assert set(p) == {"novig", "kalshi"}                      # only venues Peter can bet; junk dropped
    assert p["novig"]["price"] == -105                        # best after-fee per book kept
    assert p["novig"]["point"] == 224.5 and isinstance(p["novig"]["after_fee"], (int, float))
    assert p["kalshi"]["after_fee"] < p["kalshi"]["price"]        # the venue fee is applied, not the raw price
    assert sm.book_prices([(-110, "novig")], "NBA")["novig"]["point"] is None   # two-tuple (RL/ML) form
    assert sm.book_prices(None, "NBA") == {} and sm.book_prices([], "NBA") == {}
    s = open("sharp_monitor.py").read()
    assert s.count("offers=offers") == 4                      # spreads, totals, run line, moneyline
    assert 'prices=book_prices(offers, cfg["label"])' in s
    assert '"prices_at_alert": e.get("prices") or None,' in s
    assert '"fade", "prices")' in s                           # carried onto the durable event


def t_push_record_is_append_only():
    """Dec 2: every HR1 push lands in hr1_pushes.jsonl at push time, appended, never rewritten (the Nov 28/29
    rebuilds erased hr1_pushed from the feed). The workflow must publish the file or the record never leaves the run."""
    import json, os, tempfile
    import sharp_monitor as sm
    d = tempfile.mkdtemp(); f = os.path.join(d, "x.jsonl")
    assert sm.record_hr1_push({"game": "A @ B"}, f) and sm.record_hr1_push({"game": "C @ D"}, f)
    assert [json.loads(l)["game"] for l in open(f)] == ["A @ B", "C @ D"]   # both kept, in order
    assert sm.record_hr1_push({"t": object()}, f) is False                   # a bad row never raises into the run
    s = open("sharp_monitor.py").read()
    i = s.index("if hr1_sent:\n                        e[\"hr1\"] = True")
    assert "record_hr1_push(" in s[i:i + 400]                                  # written where the push is recorded
    assert 'open(path, "a")' in s
    assert "hr1_pushes.jsonl" in open(".github/workflows/sharp-monitor.yml").read().split('FILES="')[1].split('"')[0]
    rows = [json.loads(l) for l in open("hr1_pushes.jsonl")]
    assert len(rows) >= 53 and all(r.get("game") and r.get("bet") and r.get("alert_utc") for r in rows)


def t_first_trigger_only():
    """Dec 2 (Peter): an HR1 flag is a PLAY only when it is the first trigger on the game + market. An earlier
    opposite-side alert - pushed OR logged only - makes it a PASS: still pushed and logged, never presented as a play."""
    s = open("sharp_monitor.py").read()
    # opp comes from st["log"], which takes every first alert whether pushed or muted
    assert 'opp = [x for x in prior if mkt(x["kind"]) == mkt(a["kind"])]' in s
    assert 'prior = sorted((x for x in st["log"] if x["ev"] == a["ev"]' in s
    i = s.index("hr1_first = not opp"); j = s.index('label = ((f"HR1 PASS - NOT A PLAY')
    assert i < j and i < s.index('("HR1 MANUAL " if hr1_first else "HR1 PASS ")')
    assert '"HR1 MANUAL BET at HARD ROCK: " if hr1_first else "HR1 (PASS) at HARD ROCK: "' in s
    assert "DO NOT BET" in s[j:j + 300]
    k = s.index("if hr1_sent:\n                        e[\"hr1\"] = True")
    assert 'e["hr1_first_trigger"] = hr1_first' in s[k:k + 200]
    assert '"first_trigger": hr1_first' in s and '"play": hr1_first' in s
    # the muted log entry is appended for every non-repeat alert, so a logged-only alert can make a later HR1 a PASS
    m_ = s.index('e["mute_why"] = "hr_spread_dog"'); assert "if not repeat:\n                        st[\"log\"].append(e)" in s[m_:m_ + 400]
    # 12:30 (Peter: "only ones i need to put in"): a PASS is never pushed, but is still recorded for grading
    i2 = s.index("hr1_pass = bool(hr1_ok and not hr1_first)")
    assert "hr1_ok = False" in s[i2:i2 + 300]
    assert i2 < s.index("(notify if _push else")
    r = s.index("if hr1_pass:\n                        e[\"hr1_first_trigger\"] = False")
    assert '"source": "pass_not_pushed"' in s[r:r + 300] and '"sent": False' in s[r:r + 900]
    # export and state rebuild keep the flag
    assert '"hr1_first_trigger": e.get("hr1_first_trigger")' in s
    import json, os, tempfile
    import sharp_monitor as sm
    d = tempfile.mkdtemp(); p = os.path.join(d, "alerts.json")
    row = {"start_utc": "2026-12-02T23:00:00Z", "game": "George Mason @ High Point", "sport": "NCAAB", "kind": "spr",
           "bet": "High Point -3.5 (-110)", "book": "Hard Rock", "book_key": "hardrockbet", "alert_utc": "2026-12-02T16:00:00Z",
           "price": -110, "point": -3.5, "sent_to_phone": True, "hr1_pushed": True, "hr1_first_trigger": False}
    json.dump({"alerts": [row], "all_alerts": []}, open(p, "w")); os.environ["ALERTS_FILE"] = p
    st = {"log": [], "sent": []}; sm.restore_state(st)
    assert st["log"][0].get("hr1") is True and st["log"][0].get("hr1_first_trigger") is False


for f in (t_rule, t_evaluated_before_the_mute_chain, t_manual_only, t_live_path_uses_the_ISO_game_start,
          t_never_sendable_is_not_in_the_population, t_record_is_live_plays_from_today,
          t_push_wiring, t_backtest_population,
          t_record_kept, t_prices_at_alert, t_push_record_is_append_only, t_first_trigger_only):
    f()
print("hr1 tests: OK")


def test_hr1_push_leads_with_minimum():
    """Dec 6 (Peter): the HR1 push shows the MINIMUM - the alert's exact number and price - in the body and headline."""
    import sharp_monitor as sm
    from datetime import datetime, timezone
    body, head = sm.hr1_minimum("Under 132.5", -110, datetime(2026, 11, 18, 14, 30, tzinfo=timezone.utc))
    assert body == " | MINIMUM Under 132.5 at -110 (alert 9:30 AM ET) - a worse number or a worse price = NO BET"
    assert head == " | MIN -110"
    assert sm.hr1_minimum("Cincinnati Bearcats -27.5", "-105.0")[1] == " | MIN -105"
    s = open("sharp_monitor.py").read()
    assert "hr1_minimum(a['text'].split(' at ')[0].split(' (')[0], _q.get('price')," in s      # body, first trigger only
    assert "if (hr1_ok and hr1_first) else \"\")," in s                                       # headline, plays only


if __name__ == "__main__" and "test_hr1_push_leads_with_minimum" not in globals().get("_RAN", ()):
    test_hr1_push_leads_with_minimum()
    print("test_hr1_push_leads_with_minimum ok")


def test_hr1_play_alert_is_short_and_loud():
    """Dec 12 (Peter: "You need to make those stand out. It's too much to read - we said clean up messages")."""
    s = open("sharp_monitor.py").read()
    i = s.index("if hr1_ok and hr1_first and _push:")
    blk = s[i:s.index("else:", i)]
    for need in ("HR1 BET NOW", "@ HARD ROCK", "anything else = NO BET", "UNVERIFIED", "bet_size(", "live=True",
                 "rotating_light", 'priority="urgent"'):
        assert need in blk, need
    for gone in ("THIS IS AN ALERT, NOT A BET", "CHECK HARD ROCK LIVE BOARD", "TRIGGER SOURCE"):
        assert gone not in blk, gone


if __name__ == "__main__":
    test_hr1_play_alert_is_short_and_loud()
    print("test_hr1_play_alert_is_short_and_loud ok")


def test_only_hr1_is_urgent():
    s = open("sharp_monitor.py").read()
    assert s.count('priority="urgent"') == 1          # the HR1 play alert only
    assert 'priority="high"):' in s                   # every other push keeps the default


if __name__ == "__main__":
    test_only_hr1_is_urgent()
    print("test_only_hr1_is_urgent ok")
