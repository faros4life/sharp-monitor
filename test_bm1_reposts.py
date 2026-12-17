"""BM1 bids follow fair (Peter, Dec 6 2026, 8:49 PM and the 9:20 PM answers): every BM1 Novig bid lives 10 minutes,
stops 5 minutes before the start, late triggers may bid, and each ended bid is re-posted at Pinnacle's CURRENT fair.
OFFLINE - no network, no orders: every venue, store and notifier is a stub."""
import os
import sys
import types
from datetime import datetime, timedelta, timezone

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
import executor as ex
ex.POSITIONS_BLOCK["venues"] = []   # Dec 17: positions read OK in these order-path tests; the block itself: test_positions_block.py

OK, BAD = [], []


def ok(name, cond, got=""):
    (OK if cond else BAD).append(name)
    print(("PASS  " if cond else "FAIL  ") + name + ("" if cond else f"   got: {got}"))


SRC = open("executor.py", encoding="utf-8").read()
NOW = datetime(2026, 12, 6, 16, 0, tzinfo=timezone.utc)
FLAG = {"utc": "2026-12-06T15:52:20Z", "league": "NFL", "game": "Cincinnati Bengals @ Cleveland Browns",
        "event_id": "b447", "start_utc": "2026-12-06T18:00:00Z", "market": "total", "side": "UNDER", "line": 40.0,
        "bet": "Under 40 (-115)", "hr_dec": 1.87, "hr_price": -115, "fair_dec": 1.9019, "fair_price": -111,
        "status": "to_bot", "gd": ["b447", "total", "UNDER"]}
KEY = ex.derive_key({"sport": "NFL", "game": FLAG["game"], "bet": ex.bm1_bet(FLAG)})
ok("the flag's key is the executor's derive_key", KEY == "NFL|Cincinnati Bengals @ Cleveland Browns|total|UNDER", KEY)


def leg(cid="C1", status="placed", book="novig", asked=111.0):
    return {"status": status, "order_id": cid, "book": book, "asked_stake": asked, "filled_stake": None,
            "limit": -111, "expires_utc": "2026-12-06T16:05:00Z"}


def rows_for(*legs_, take=None, extra=()):
    out = []
    for l in legs_:   # the journal row AND the run's ledger row carry the same order - counted once
        out.append({"key": "bm1|" + KEY, "source": "bm1", "journal": True, "live_rest": dict(l),
                    "start_utc": FLAG["start_utc"]})
        out.append({"key": KEY, "source": "bm1", "live_rest": dict(l), "live_order": take, "start_utc": FLAG["start_utc"]})
    return out + list(extra)


def vrow(cid="C1", status="CANCELED", fq=0, read=True, ledger="rest_bid|" + KEY + "|None|-111"):
    return {"client_id": cid, "order_id": "V" + cid, "status": status, "filled_qty": fq, "qty": 22200,
            "price": "0.500", "fill_read": read, "ledger_leg": ledger, "play_key": KEY,
            "placed_utc": "2026-12-06T15:55:00Z"}


FAIR = lambda x: (-118, 1.8475)


def reposts(rows, by, now=NOW, flags=(FLAG,), fair=FAIR):
    return ex.bm1_reposts(now, rows=rows, flags=list(flags), venue=(by, {}), fair=fair)


saved = (ex.BM1_LIVE, ex.px_live.LIVE, ex.REST_BOOKS, ex._unit_ledger_mode)
ex.BM1_LIVE, ex.px_live.LIVE, ex.REST_BOOKS = True, True, ("novig", "kalshi")
ex._unit_ledger_mode = lambda: "off"          # ledger settling is tested on its own below
try:
    # ---------------------------------------------------------------- 1 the round itself
    got = reposts(rows_for(leg()), {"C1": vrow()})
    ok("an ended, unfilled bid gets the next round", len(got) == 1, got)
    p = got[0] if got else {}
    ok("round 1 (one bid on file - the journal and ledger rows are ONE order)", p.get("bm1_round") == 1, p.get("bm1_round"))
    # Dec 7 (Peter: "Fair, never below alert"): fair now -118 is WORSE than the -115 alert, so the bid holds at -115
    ok("fair moved worse than the alert -> the round bids at the ALERT price, never below it",
       p.get("bet") == "Under 40 (-115)", p.get("bet"))
    ok("the bid number the price gate reads is the alert floor",
       (p.get("bm1_entry") or {}).get("price_after_fee") == -115 and ex.bm1_bid_am(p) == -115, ex.bm1_bid_am(p))
    ok("the round carries both prices for its alert lines", p.get("bm1_hr_price") == -115 and p.get("bm1_fair") == -118)
    _better = ex.bm1_reposts(NOW, rows=rows_for(leg()), flags=[FLAG], venue=({"C1": vrow()}, {}),
                             fair=lambda x: (-105, 1.9524))
    ok("fair now BETTER than the alert -> the round bids at fair (the priority)",
       bool(_better) and _better[0].get("bet") == "Under 40 (-105)"
       and (_better[0].get("bm1_entry") or {}).get("price_after_fee") == -105, _better[:1])
    ok("same bm1 play key, so lane, cap and ledger identity are unchanged", p.get("play_key") == "bm1|" + KEY)
    ok("a round is never a manual play", p.get("bm1_hr_playable") is False)
    two = reposts(rows_for(leg("C1"), leg("C2")), {"C1": vrow("C1"), "C2": vrow("C2")})
    ok("two ended bids -> round 2", [x.get("bm1_round") for x in two] == [2], two)

    # ---------------------------------------------------------------- 2 nothing goes up until the last bid is PROVEN ended
    ok("last bid still OPEN -> no round", reposts(rows_for(leg()), {"C1": vrow(status="OPEN")}) == [])
    ok("CANCELED with an UNREAD fill -> no round (an order can fill, then cancel)",
       reposts(rows_for(leg()), {"C1": vrow(read=None)}) == [])
    ok("no runner record for the bid -> no round", reposts(rows_for(leg()), {}) == [])
    ok("one of two bids unproven -> no round",
       reposts(rows_for(leg("C1"), leg("C2")), {"C1": vrow("C1"), "C2": vrow("C2", status="OPEN")}) == [])
    ok("no Novig evidence at all -> nothing (fail closed)",
       ex.bm1_reposts(NOW, rows=rows_for(leg()), flags=[FLAG], venue=(None, None), fair=FAIR) == [])

    # ---------------------------------------------------------------- 3 a fill ends the rounds
    ok("a partial fill on the last bid -> no more rounds", reposts(rows_for(leg()), {"C1": vrow(fq=5000)}) == [])
    ok("a filled bid -> no more rounds", reposts(rows_for(leg()), {"C1": vrow(status="FILLED", fq=22200)}) == [])
    _t = lambda fs, fr=True: {"status": "placed", "book": "prophetx", "order_id": "P1", "asked_stake": 111.0,
                              "filled_stake": fs, "fills_read": fr}
    ok("a take that filled -> no rounds", reposts(rows_for(leg(), take=_t(50.0)), {"C1": vrow()}) == [])
    ok("a take whose fill is unknown -> no rounds", reposts(rows_for(leg(), take=_t(None)), {"C1": vrow()}) == [])
    ok("a take that filled NOTHING (read) -> rounds continue",
       len(reposts(rows_for(leg(), take=_t(0.0)), {"C1": vrow()})) == 1)

    # ---------------------------------------------------------------- 4 only BM1's own Novig bid is followed
    other = {"key": KEY, "source": "rules", "live_order": {"status": "placed", "order_id": "X"}}   # Lane 1: no prefix
    ok("Lane 1 has an order on this bet -> no round", reposts(rows_for(leg(), extra=[other]), {"C1": vrow()}) == [])
    other = {"key": "board|NFL|Bengals @ Browns|total|UNDER", "source": "board",
             "live_rest": {"status": "placed", "order_id": "Y"}}
    ok("another lane on another spelling of this bet -> no round",
       reposts(rows_for(leg(), extra=[other]), {"C1": vrow()}) == [])
    ok("a bid with an unknown dispatch outcome -> no round (check Novig)",
       reposts(rows_for(leg()) + [{"key": KEY, "source": "bm1", "live_rest": dict(leg("C9"), status="error")}],
               {"C1": vrow()}) == [])
    ok("a Kalshi bid on file -> no round (BM1 rests on Novig only)",
       reposts(rows_for(leg(book="kalshi")), {"C1": vrow()}) == [])
    ok("never bid (manual play / refused) -> no round",
       reposts([{"key": KEY, "source": "bm1", "live_rest": {"status": "refused"}}], {}) == [])
    ok("flag not on file -> no round", reposts(rows_for(leg()), {"C1": vrow()}, flags=()) == [])
    old = [dict(r_, start_utc="2026-12-03T18:00:00Z") for r_ in rows_for(leg("OLD"))]
    ok("an earlier meeting's filled bid does not end today's rounds",
       [x.get("bm1_round") for x in reposts(old + rows_for(leg()), {"C1": vrow(), "OLD": vrow("OLD", status="FILLED",
                                                                                         fq=22200)})] == [1])
    ok("Pinnacle unreadable -> no round", reposts(rows_for(leg()), {"C1": vrow()},
                                                  fair=lambda x: (None, "read failed")) == [])

    # ---------------------------------------------------------------- 5 the window: a bid must live 5 min and end 5 min out
    st = datetime(2026, 12, 6, 18, 0, tzinfo=timezone.utc)
    ok("11 min to the start -> a round", len(reposts(rows_for(leg()), {"C1": vrow()}, now=st - timedelta(minutes=11))) == 1)
    ok("9 min to the start -> done", reposts(rows_for(leg()), {"C1": vrow()}, now=st - timedelta(minutes=9)) == [])

    # ---------------------------------------------------------------- 6 switches
    ex.BM1_LIVE = False
    ok("BM1 off -> nothing", reposts(rows_for(leg()), {"C1": vrow()}) == [])
    ex.BM1_LIVE, ex.REST_BOOKS = True, ("kalshi",)
    ok("Novig not a resting book -> nothing", reposts(rows_for(leg()), {"C1": vrow()}) == [])
    ex.REST_BOOKS = ("novig",)

    # ---------------------------------------------------------------- 7 the ended bid is settled in the shared ledger
    import review_integration as _ri
    import review_store_registry as _rs
    import review_unit_reservation as _R
    CALLS = []

    class Store:
        def __init__(self, legs):
            self.legs = legs

        def read(self):
            return {"legs": self.legs}, "v1"

    _sv = (_rs.RegistryStore, _R.record_outcome)
    _lk = _ri.key_from_registry(KEY)
    try:
        ex._unit_ledger_mode = lambda: "on"
        _R.record_outcome = lambda *a, **k: CALLS.append(a)
        _rs.RegistryStore = lambda reg: Store([{"key": _lk, "leg_id": "rest_bid|" + KEY + "|None|-111",
                                                "status": "placed"}])
        cls, ev = ex.nvr.classify(dict(leg(), resting=True), {"C1": vrow()}, {})
        ok("the runner's read classifies the bid TERMINAL ZERO FILL", cls == ex.nvr.TERMINAL, cls)
        ok("settled on the runner's own claimed leg", ex.bm1_ledger_settle(leg(), cls, ev, {"C1": vrow()}) is True)
        c = CALLS[-1] if CALLS else ()
        ok("record_outcome: cancelled, zero filled, verified, with the venue's evidence",
           len(c) >= 7 and c[1] == _lk and c[3] == "cancelled" and c[4] == 0.0 and c[5] is True
           and "CANCELED" in str(c[6]), c)
        CALLS.clear()
        ok("no ledger leg named by the runner -> not settled (no round)",
           ex.bm1_ledger_settle(leg(), cls, ev, {"C1": vrow(ledger=None)}) is False and not CALLS)
        _rs.RegistryStore = lambda reg: Store([])
        ok("the named leg is not in the ledger -> not settled", ex.bm1_ledger_settle(leg(), cls, ev, {"C1": vrow()}) is False)
        _rs.RegistryStore = lambda reg: Store([{"key": _lk, "leg_id": "rest_bid|" + KEY + "|None|-111",
                                                "status": "cancelled", "terminal_verified": True}])
        ok("already settled -> True, nothing rewritten",
           ex.bm1_ledger_settle(leg(), cls, ev, {"C1": vrow()}) is True and not CALLS)
        _rs.RegistryStore = lambda reg: Store([{"key": _lk, "leg_id": "rest_bid|" + KEY + "|None|-111",
                                                "status": "placed"}])
        _R.record_outcome = lambda *a, **k: (_ for _ in ()).throw(RuntimeError("store down"))
        ok("a ledger failure -> not settled, and reposts builds no round",
           ex.bm1_ledger_settle(leg(), cls, ev, {"C1": vrow()}) is False
           and reposts(rows_for(leg()), {"C1": vrow()}) == [])
    finally:
        _rs.RegistryStore, _R.record_outcome = _sv
        ex._unit_ledger_mode = lambda: "off"

    # ---------------------------------------------------------------- 8 exposure: an ENDED bid counts its read fill
    _vs = ex.VENUE["idx"]
    try:
        ex.VENUE["idx"] = ({"C1": vrow()}, {})
        R1 = rows_for(leg())
        ok("committed_risk, plain: the ended bid still holds its ask", ex.committed_risk(KEY, R1)[0] == 111.0,
           ex.committed_risk(KEY, R1))
        ok("committed_risk, reconciled: proven ended with zero filled -> 0",
           ex.committed_risk(KEY, R1, reconcile=True)[0] == 0.0, ex.committed_risk(KEY, R1, reconcile=True))
        ex.VENUE["idx"] = ({"C1": vrow(status="OPEN")}, {})
        ok("reconciled: an OPEN bid still counts in full", ex.committed_risk(KEY, R1, reconcile=True)[0] == 111.0)
        ex.VENUE["idx"] = ({"C1": vrow(read=None)}, {})
        ok("reconciled: an unread fill still counts in full", ex.committed_risk(KEY, R1, reconcile=True)[0] == 111.0)
        ex.VENUE["idx"] = (None, None)
        ok("reconciled with no evidence: the registry figure", ex.committed_risk(KEY, R1, reconcile=True)[0] == 111.0)
    finally:
        ex.VENUE["idx"] = _vs
finally:
    ex.BM1_LIVE, ex.px_live.LIVE, ex.REST_BOOKS, ex._unit_ledger_mode = saved

# ---------------------------------------------------------------- 9 the real rest_bid: life, cutoff, claim key, quiet rounds
CLAIMS, SENT, MS = [], [], []


def run_rest(lane, start_in_min, rnd=0, venue_ok=True):
    CLAIMS.clear(), SENT.clear(), MS.clear()
    start = datetime.now(timezone.utc) + timedelta(minutes=start_in_min)
    play = {"sport": "NFL", "game": FLAG["game"], "bet": "Under 40 (-111)", "play_key": f"{lane}|" + KEY,
            "source": lane, "start_utc": start.strftime("%Y-%m-%dT%H:%M:%SZ")}
    ladder = {"status": "ok" if venue_ok else "closed", "exact_line": True, "line": 40.0, "alert_line": 40.0,
              "outcome_id": "OC1", "buy_levels": [{"price": 0.50, "size": 100000}]}
    r = {"play": play, "entry": {"price_after_fee": -111}, "live": {"lane": lane, "bm1_round": rnd},
         "reval": {"al": {"bet": play["bet"]}, "mtype": "total", "side": "UNDER", "price": -111,
                   "teams": FLAG["game"].split(" @ "), "line": 40.0},
         "books": {"novig": dict(ladder)}}
    reg = types.SimpleNamespace(enabled=lambda: True, rows=lambda: [], submission_held=lambda k: None,
                                claim_submission=lambda k, c: CLAIMS.append(k) or True,
                                release_submission=lambda k, c: True)

    def place(oc, cost, qty, label, ms, key):
        MS.append(ms)
        return {"status": "placed", "order_id": "NEW", "book": "novig", "asked_stake": round(qty / 100 * cost, 2)}

    sv = (ex.registry, ex.REST_BOOKS, ex.book_live.novig_place, ex.live_guards, ex.rest_pre_alert,
          ex.journal_latch_why, ex.novig_grid_floor, ex.gmail, ex.send, ex.push, ex.tg_push, ex.tg,
          ex._unit_ledger_guard, ex._unit_ledger_consume, ex._unit_ledger_mode, ex.reread_book, ex.journal_order)
    sb, sr = dict(ex.BM1), dict(ex.R1)
    ex.BM1.update(risk=0.0, keys=set(), known=True)
    ex.R1.update(risk=0.0, keys=set(), known=True)
    try:
        ex.gmail = lambda: ("u", "p", "t")
        ex.send = lambda *a, **k: None
        ex.push = lambda *a, **k: SENT.append(("push", a[0]))
        ex.tg = lambda *a, **k: SENT.append(("tg", a[0][:40]))
        ex.tg_push = lambda *a, **k: SENT.append(("tg_push", a[0]))
        ex.rest_pre_alert = lambda *a, **k: SENT.append(("pre", ""))
        ex.registry = reg
        ex.REST_BOOKS = ("novig",)
        ex.book_live.novig_place = place
        ex.live_guards = lambda: (True, "")
        ex.journal_latch_why = lambda: None
        ex.novig_grid_floor = lambda p_star, levels: 0.50
        ex._unit_ledger_guard = lambda *a, **k: None
        ex._unit_ledger_consume = lambda *a, **k: None
        ex._unit_ledger_mode = lambda: "on"
        ex.reread_book = lambda b, ln, rv: dict(ladder)
        ex.journal_order = lambda *a, **k: True
        return ex.rest_bid(r)
    finally:
        (ex.registry, ex.REST_BOOKS, ex.book_live.novig_place, ex.live_guards, ex.rest_pre_alert,
         ex.journal_latch_why, ex.novig_grid_floor, ex.gmail, ex.send, ex.push, ex.tg_push, ex.tg,
         ex._unit_ledger_guard, ex._unit_ledger_consume, ex._unit_ledger_mode, ex.reread_book, ex.journal_order) = sv
        ex.BM1.clear(), ex.BM1.update(sb), ex.R1.clear(), ex.R1.update(sr)


res = run_rest("bm1", 360)
ok("BM1, 6 h out: placed", res.get("status") == "placed", res)
ok("BM1 bid lives 10 minutes", MS and abs(MS[-1] - 600000) < 3000, MS)
ok("first bid claims '<key>|rest'", CLAIMS == [KEY + "|rest"], CLAIMS)
ok("first bid is announced (pre-alert + RESTING BID OUT)",
   ("pre", "") in SENT and any(k == "push" and "RESTING BID OUT" in t for k, t in SENT), SENT)
res = run_rest("bm1", 13)
ok("13 min out: placed, ending 5 min before the start (8 min of life)",
   res.get("status") == "placed" and MS and abs(MS[-1] - 480000) < 3000, (res, MS))
res = run_rest("bm1", 25)
ok("25 min out (a late trigger): placed, 10-minute bid", res.get("status") == "placed" and abs(MS[-1] - 600000) < 3000)
res = run_rest("bm1", 9)
ok("9 min out: refused, nothing placed", res.get("status") == "refused" and not MS and "under 10 min" in res.get("reason", ""),
   res)
res = run_rest("bm1", 120, rnd=3)
ok("round 3: placed", res.get("status") == "placed", res)
ok("round 3 claims its own key '<key>|rest|r3'", CLAIMS == [KEY + "|rest|r3"], CLAIMS)
ok("round 3 is silent on the phone", SENT == [], SENT)
ok("round 3 is marked on the result", res.get("bm1_round") == 3)
res = run_rest("bm1", 120, rnd=3, venue_ok=False)
ok("round 3 the venue refuses: refused and still silent", res.get("status") == "refused" and SENT == [], (res, SENT))
res = run_rest("r1", 35)
ok("other lanes unchanged: 35 min out is refused (T-30 rule)", res.get("status") == "refused"
   and "under 40 min" in res.get("reason", ""), res)
res = run_rest("r1", 360)
ok("other lanes unchanged: 6 h out rests to T-30", res.get("status") == "placed" and abs(MS[-1] - 330 * 60000) < 3000, MS)

# ---------------------------------------------------------------- 10 wiring (source)
# Dec 7 (Peter, 9:11 AM: "same rules all the way to 5 minutes before the start")
ok("evaluate: BM1 is priced down to 5 minutes, every other lane at MIN_LEAD_MIN (60)",
   'if lead < (BM1_REST_STOP_MIN if p.get("source") == "bm1" else MIN_LEAD_MIN):' in SRC and ex.BM1_REST_STOP_MIN == 5.0
   and ex.MIN_LEAD_MIN == 60.0)
ok("BM1 branch: only a re-post round is bid-only; a first decision takes, hands off or bids at any lead",
   '_rest_only = bool(_round)\n' in SRC and SRC.count('and r.get("lc") and not _rest_only:') == 2)
ok("a BM1 bid still needs 10 minutes (5 of life, gone 5 before the start)", ex.BM1_MIN_LEAD_MIN == 10.0
   and 'f"under {BM1_MIN_LEAD_MIN:.0f} min to the start: no BM1 bid "' in SRC)
ok("BM1 branch: the own-bet LIVEKEYS refusal is skipped only for a round",
   'if not _round and (lk in LIVEKEYS or any(same_bet(lk, k) for k in LIVEKEYS)):' in SRC)
ok("BM1 branch: MANUAL PLAY and NO PLAY alerts are first-decision only",
   "if (BM1_LIVE and not _round and not r[\"live\"].get(\"go\") and r.get(\"books\") is not None" in SRC
   and 'if p.get("source") == "bm1" and BM1_LIVE and not p.get("bm1_round"):' in SRC)
_sv2 = (ex.px_live.LIVE, ex.REST_BOOKS)
ex.px_live.LIVE, ex.REST_BOOKS = True, ("novig",)
_rw = lambda lv: ex.rest_wanted({"verdict": "WOULD PLACE", "books": {}, "live": lv})
ok("rest_wanted: the BM1 bid-only case rests",
   _rw({"go": False, "lane": "bm1", "bm1_rest_only": True, "why": ["BM1 bid only (...)"]}) is True)
ok("rest_wanted: the flag is BM1's alone", _rw({"go": False, "lane": "r1", "bm1_rest_only": True, "why": ["x"]}) is False)
ok("rest_wanted: an ordinary WOULD PLACE with another reason still does not rest",
   _rw({"go": False, "lane": "bm1", "why": ["x"]}) is False)
ex.px_live.LIVE, ex.REST_BOOKS = _sv2
ok("handled: each round is its own decision", ex.handled_keys({"source": "bm1", "play_key": "bm1|K", "bm1_round": 2})
   == {"bm1|K#r2"})
ok("handled: the first decision is unchanged", ex.handled_keys({"source": "bm1", "play_key": "bm1|K"}) == {"bm1|K"})
ok("shared ledger: a round's leg id is its own", '_id = f"{_id}|r{int(lv[\'bm1_round\'])}"' in SRC)
ok("BM1 lane cap counts an ended bid at its read fill",
   'BM1["risk"] += reconciled_amount(lo, _amt_b, is_rest)[0]' in SRC)
ok("main: rounds join after the handled filter", SRC.index("new = new + bm1_reposts(now)")
   > SRC.index("new = [p for p in _cand if not already_handled(M, p, _seen)]"))
ok("Novig reports: BM1 RESTING and intermediate NO FILL are quiet",
   'and (head == "NOVIG RESTING (nothing filled yet)"' in SRC and 'not bm1_last_round(x)' in SRC)
ok("Novig reports: an older row the runner changed in the last hour is still scanned",
   "cand = [x for x in _win if _changed_lately(x)] + [x for x in recs[-30:] if _recent(x)]" in SRC)

# ---------------------------------------------------------------- 11 which round's no-fill reaches the phone
_x = lambda placed, ttl_min: {"play_key": KEY, "placed_utc": placed, "ttl_ms": str(int(ttl_min * 60000))}
ok("the round that ran to 5 min before the start is reported",
   ex.bm1_last_round(_x("2026-12-06T17:45:00Z", 10), [FLAG]) is True)
ok("a round ending 18 min out (no later round fits) is reported",
   ex.bm1_last_round(_x("2026-12-06T17:32:00Z", 10), [FLAG]) is True)
ok("an hour out it is a middle round: quiet", ex.bm1_last_round(_x("2026-12-06T16:50:00Z", 10), [FLAG]) is False)
ok("start unknown -> reported", ex.bm1_last_round(_x("2026-12-06T16:50:00Z", 10), []) is True)

print(f"\n{len(OK)} passed, {len(BAD)} failed")
sys.exit(1 if BAD else 0)
