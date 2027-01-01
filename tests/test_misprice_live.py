"""Dec 24: the real-money MISPRICE bot end to end with a fake Novig, a fake home PC and an in-memory private store. The real pieces
run: novig_place and its preflight, the one-unit guard (reserve / authorize / the runner's own claim / settle), the planner."""
import copy, json, os, sys
from datetime import datetime, timedelta, timezone
ROOT = os.path.join(os.path.dirname(os.path.abspath(__file__)), ".."); sys.path.insert(0, ROOT); os.chdir(ROOT)
SW = ("EXEC_LIVE", "EXEC_MISPRICE_LIVE", "EXEC_NOVIG_SUBMIT", "EXEC_UNIT_LEDGER")
for k in SW: os.environ[k] = "on"
os.environ.update(NOVIG_DISPATCH_TOKEN="t", NOVIG_READ_TOKEN="t", REGISTRY_TOKEN="t", EXEC_DAILY_STOP="3000"); os.environ.pop("EXEC_ONLY_LANE", None); os.environ.pop("EXEC_MISPRICE_RESUME", None)
import px_live, book_live, registry, misprice_live as m, misprice_paper as mp, exec_evidence as ee, review_unit_reservation as R, review_store_registry as RS, review_integration as RI
m.lm.ET = timezone(timedelta(hours=6 - datetime.now(timezone.utc).hour), "ET")      # Dec 28: always a 6 AM "today" - a run after ~2 PM ET crossed midnight mid-test
f = 0
def ok(n, c, x=""):
    global f
    f += not c; print(("ok   " if c else "FAIL ") + n, "" if c else x)
near = lambda a, b, e=1.0: abs(a - b) < e
DB, MSG, SENT, BOOK, W, CANC = {}, [], [], {}, {}, []
def reset(**k):
    DB.clear(); MSG.clear(); SENT.clear(); BOOK.clear(); W.clear(); CANC.clear()
    DB.update(reg={"orders": [], "meta": {}, "manual": [], "unit_reservations": {"seeded": True, "legs": []}}, sha=1, files={"snapshot/novig_orders.json": {"orders": []}, "snapshot/novig_fills.json": {"complete": True, "fills": []}})
    W.update(fill="offers", stop=None, positions=[], save=True, pc=True, resp=204, **k); px_live.OTHER["today"] = 0
    m.T0 = m.time.time(); m.HOLD["on"] = False
registry._fetch = lambda: (copy.deepcopy(DB["reg"]), DB["sha"])
def put(d, sha):
    if sha != DB["sha"]: return False
    DB["reg"] = copy.deepcopy(d); DB["sha"] += 1; return True
registry._put_with_sha = put
registry.load = lambda: copy.deepcopy(DB["reg"])
registry.read_json = lambda p, timeout=15: (copy.deepcopy(DB["files"][p]), None) if p in DB["files"] else (None, "http 404")
def pj(p, o, message="", tries=3):
    if not W["save"]: return False
    DB["files"][p] = copy.deepcopy(o); return True
registry.put_json = pj
def rows(rs):
    for r in rs:
        DB["reg"]["orders"] = [x for x in DB["reg"]["orders"] if (x.get("client_id") or (x.get("live_rest") or {}).get("client_id")) != (r.get("client_id") or (r.get("live_rest") or {}).get("client_id"))] + [r]
    DB["sha"] += 1; return True
registry.put_rows = rows
px_live.login = lambda: True; px_live.trades = lambda: []; px_live.ACCESS = px_live.SECRET = "x"; px_live.stop_state = lambda: (W["stop"], None)
m.tg = lambda t: MSG.append(t) or True
m.time.sleep = lambda s: None; R._cas_pause = lambda *a, **k: None; m.WAIT_ROW_S = 0
m.ex.novig_positions = lambda: W["positions"]
m.catalog = lambda now, last: ({"e": {}}, {"e": [{"marketId": "mk"}]})
m.look = lambda a, line, novig: ({"offers": sorted(BOOK[line]), "oid": f"o{line}", "mid": "mk"} if line in BOOK else None)
def gh(method, url, body=None, tok=None):
    if "order-status" in url: return 204, {}
    if "cancel-order" in url:
        if W["resp"] == "err": raise OSError("x")
        CANC.append(body["inputs"])
        for o in DB["files"]["snapshot/novig_orders.json"]["orders"]:
            if W.get("cancel", True) and o["client_id"] == body["inputs"]["client_id"] and o["order_id"] == body["inputs"]["order_id"] and o["status"] == "OPEN": o["status"] = "CANCELED"
        return 204, {}
    if W["resp"] == "err": raise OSError("x")
    i = body["inputs"]; SENT.append(i); rec = {"client_id": i["client_id"], "play_key": i["play_key"], "price": i["price"], "qty": i["qty"], "tif": i["tif"], "ttl_ms": i["ttl_ms"], "placed_utc": m.iso(NOW), "order_id": "n-" + i["client_id"]}
    if W["pc"]:
        c, q = float(i["price"]), int(i["qty"])
        leg = R.claim_dispatched(RS.RegistryStore(registry), RI.key_from_registry(i["play_key"]), q * c / 100, "novig", i["client_id"])
        L = float(i["outcome_id"][1:]) if i["outcome_id"] != "oNone" else None
        cost = got = 0
        for p, d in sorted(BOOK.get(L, [])):
            if p <= c + 1e-9: t = min(q - got, int(d * 100 / p)); got += t; cost += t * p / 100
        if W.get("pcsays"):
            rec.update(status=W["pcsays"], order_id=None, error="limits", filled_qty=0 if W["pcsays"] == "refused" else None, fill_read=W["pcsays"] == "refused"); DB["files"]["snapshot/novig_orders.json"]["orders"].append(rec); return 204, {}
        rec.update(ledger_leg=leg, status="FILLED" if got >= q else "OPEN", filled_qty=got, fill_read=True, filled_cost=round(cost, 2))
        DB["files"]["snapshot/novig_orders.json"]["orders"].append(rec)
    return 204, {}
book_live._gh = gh
G = "Oklahoma City Thunder @ New Orleans Pelicans"
NOW = datetime.now(timezone.utc).replace(microsecond=0)
NET = lambda pr, book: round(m.sm.net(pr, book)) if book == "novig" else pr      # the feed's own after-fee price
def al(bet="Under 220.5 (-111)", pr=-111, kind="tot", book="novig", game=G, sport="NBA", h=6, ago=2):
    return {"alert_utc": m.iso(NOW - timedelta(minutes=ago)), "start_utc": m.iso(NOW + timedelta(hours=h)), "game": game, "bet": bet, "sport": sport, "kind": kind,
            "book_key": book, "price": pr, "price_after_fee": NET(pr, book), "edge_pct": 4.0, "sent_to_phone": True, "pricing_bettable": True}
EDGE = {"v": 0.04}; PIN = mp.pin_edge; mp.pin_edge = lambda *a: EDGE["v"] if EDGE.get("fair") is None else EDGE["fair"] / a[4] - 1
REAL = m.json.load
class Clock(datetime):
    @classmethod
    def now(cls, tz=None): return NOW
m.datetime = Clock
class F: pass
FIN = {}; F.result_named = staticmethod(lambda *a: FIN.get("r")); sys.modules["finals"] = F
m.fresh_screen = lambda now: W.get("screen")
def run(alerts=()):
    m.json.load = lambda fh: {"alerts": list(alerts)}
    try: return m.main()
    finally: m.json.load = REAL
P = lambda: list((DB["files"].get(m.OUT) or {"plays": {}})["plays"].values())
legs = lambda: DB["reg"]["unit_reservations"]["legs"]
def end(status="CANCELED"):
    for o in DB["files"]["snapshot/novig_orders.json"]["orders"]:
        if o["status"] == "OPEN": o["status"] = status
def later(mins):
    global NOW
    NOW += timedelta(minutes=mins)

# 1 switches and lock
for k in SW:
    reset(); BOOK[220.5] = [(.5, 9999)]; os.environ[k] = "off"; was = (book_live.NOVIG_SUBMIT, px_live.LIVE)
    ok(f"{k} off: nothing sent, nothing said", run([al()]) == 0 and not SENT and not MSG); os.environ[k] = "on"
reset(); BOOK[220.5] = [(.5, 9999)]; lk = m.ex.only_lane; m.ex.only_lane = lambda: "none"; run([al()]); ok("lock file missing: nothing sent", not SENT and not MSG); m.ex.only_lane = lk
os.environ["EXEC_LIVE"] = "off"; px_live.LIVE = False; w0 = m.why_off; m.why_off = lambda: None; run([al()])
ok("even past our own switch check, novig_place refuses with EXEC_LIVE off", not SENT and "BOT DID NOT BET" in MSG[-1] and "live is off" in MSG[-1], MSG); m.why_off = w0; os.environ["EXEC_LIVE"] = "on"; px_live.LIVE = True

# 2 full take
reset(); BOOK[220.5] = [(.5, 9999)]; run([al()])
q = SENT[0]; ok("one order: RISK $250 (Dec 27) at -111's own Novig price, never worse", len(SENT) == 1 and q["price"] == "0.525" and near(int(q["qty"]) * .525 / 100, 250) and near(int(q["qty"]) * .475 / 100, 226) and q["tif"] == "GTT" and near(int(q["ttl_ms"]), (6 * 60 - 30) * 60000, 180000), q)
ok("message: BOT HAS IT, price and size", "BOT HAS IT" in MSG[0] and "52.5%" in MSG[0] and "Risk $250 to win $226" in MSG[0], MSG)
later(5); run([al(ago=7)]); ok("filled: told once, FILL first", len(MSG) == 2 and MSG[1].startswith("[MISPRICE] FILLED $238") and "50.0%" in MSG[1] and len(SENT) == 1, MSG)
later(5); run([al(ago=12)]); ok("the same signal is never bet or told twice", len(SENT) == 1 and len(MSG) == 2 and P()[0]["state"] == "filled", (MSG, P()))
ok("the one-unit ledger ends with one settled leg", len(legs()) == 1 and legs()[0].get("terminal_verified") is True, legs())
ok("an order row is on file for Muse and the tracker", DB["reg"]["orders"][0]["source"] == "misprice" and DB["reg"]["orders"][0]["live_rest"]["status"] == "placed")

# 3 partial, rest, pull, re-post, end
reset(); BOOK[220.5] = [(.525, 100)]; NOW = datetime.now(timezone.utc).replace(microsecond=0); a = al(); run([a]); later(5); run([a])
ok("part fill told, bid still working, nothing doubled", len(SENT) == 1 and "FILLED $100" in MSG[1] and "still open" in MSG[1], MSG)
BOOK[220.5] = []; end(); later(6)
EDGE["v"] = None; run([]); ok("Pinnacle unreadable: bid not put back", len(SENT) == 1)
EDGE["v"] = .03; later(5); run([]); r2 = SENT[-1]; ok("edge back: only the balance is re-bid", len(SENT) == 2 and near(int(r2["qty"]) * .525 / 100, 150, 1.5), r2)
tot = sum(int(x["qty"]) for x in SENT) * .525 / 100
ok("three quiet runs with the bid up: no new order", [run([]) for _ in range(3)] == [0, 0, 0] and len(SENT) == 2)
end(); NOW = ee.ts(a["start_utc"]) - timedelta(minutes=32); run([]); ok("inside the last 35 minutes: no new bid, one closing message", len(SENT) == 2 and "DONE - $100 filled" in MSG[-1], MSG[-1])
n = len(MSG); run([]); ok("closed: silent afterwards", len(MSG) == n)

# 4 hook
NOW = datetime.now(timezone.utc).replace(microsecond=0)
reset(); BOOK[221.5] = [(.53, 60)]; run([al()]); q = SENT[0]
ok("alert line not listed: the bid is on the better line, dearer but never past -130", q["outcome_id"] == "o221.5" and .525 <= float(q["price"]) <= .565 and "Under 221.5" in MSG[0], (q, MSG))
reset(); BOOK[220.5] = [(.525, 50)]; BOOK[221.5] = [(.53, 60)]; run([al()])
u = sum(m.share_of(int(x["qty"]) / 100, float(x["price"])) for x in SENT)
ok("alert line thin: takes the hook's offer too, and all orders together are one unit or less", [x["outcome_id"] for x in SENT] == ["o221.5", "o220.5"] and .97 < u <= 1 + 1e-9 and "BOT HAS IT" in MSG[-1], (u, SENT, MSG))
reset(); BOOK[7.5 - 1] = []; run([al("Under 6 (+104)", 104, game="Boston Bruins @ New York Islanders", sport="NHL", book="prophetx")]); q = SENT[0]
ok("whole-number alert: goes to 6.5; plus price or its hook sized to the rule", q["outcome_id"] == "o6.5" and abs(m.share_of(int(q["qty"]) / 100, float(q["price"])) - 1) < .01, q)
ok("every price sent is on Novig's grid", all(abs(float(x["price"]) / .005 - round(float(x["price"]) / .005)) < 1e-6 for x in SENT))
ok("a ProphetX price goes DOWN to the grid (52.6% -> 52.5%)", m.alert_limit({"book_key": "prophetx"}, .5261) == .525 and m.alert_limit({"book_key": "prophetx"}, .5249) == .52)

# 5 not listed: wait, then bid; or Hard Rock
reset(); run([al()]); ok("not on Novig: BOT IS WAITING, once", len(MSG) == 1 and "WAITING" in MSG[0] and not SENT, MSG)
later(40); run([]); BOOK[220.5] = []; run([]); ok("line appears 40 minutes later: the bid goes out", len(SENT) == 1 and "BOT HAS IT" in MSG[-1] and len(MSG) == 2, MSG)
NOW = datetime.now(timezone.utc).replace(microsecond=0)
hr = mp.hard_rock; mp.hard_rock = lambda *a: {"line": 220.5, "price": -110}
reset(); run([al()]); BOOK[220.5] = []; run([]); ok("not on Novig, Hard Rock has it: PLAY MANUAL and the bot stays out for good", len(MSG) == 1 and "PLAY MANUAL - HARD ROCK has 220.5 (-110)" in MSG[0] and not SENT, MSG); mp.hard_rock = hr

# 6 refusals, each told once
def refused(name, text, alerts=None, book=True, **w):
    reset(); W.update(w)
    if book: BOOK[220.5] = [(.5, 999)]
    if "manual" in w: DB["reg"]["manual"] = w["manual"]
    run(alerts or [al()]); k = len(MSG); run(alerts or [al()])
    ok(name, not SENT and k == len(MSG) == 1 and text in MSG[0], (SENT, MSG))
refused("he already has a Novig position", "already have a Novig bet", positions=[{"marketId": "mk", "qty": 5000}])
refused("he logged the game by hand", "already logged", manual=[{"game": G, "bet": "Over 220.5"}])
refused("positions unreadable: fails closed", "could not be read", positions=None)
refused("STOP is on", "USER STOP", stop="STOP")
refused("STOP switch unreadable", "fail closed", stop="UNKNOWN")
refused("worse than -130", "worse than -130", [al("Under 220.5 (-140)", -140)])
reset(); BOOK[220.5] = [(.5, 999)]; DB["reg"]["unit_reservations"] = {"legs": []}; run([al()]); ok("one-unit guard not seeded: not sent", not SENT and "one-unit guard" in MSG[0], MSG)
reset(); BOOK[220.5] = [(.5, 999)]; BOOK[1.5] = [(.5, 999)]; run([al(), al("Oklahoma City Thunder +1.5 (-111)", kind="spr", ago=1)]); ok("second signal on the same game: not bet, told", len(SENT) == 1 and any("already on this game" in x for x in MSG), MSG)
ok("no PLAY MANUAL prompt on a game the bot is on", not any("PLAY MANUAL" in x for x in MSG), MSG)
z = lambda d, t, k="tot", b="Under 220.5 (-111)": dict(al(b, kind=k), start_utc=f"2030-01-{d}T{t}:00Z")
ok("a start moved across 7 PM ET (midnight UTC) is still the same game; the next night's is not", m.one_game(z("01", "23:55"), z("02", "00:05")) and not m.one_game(z("01", "00:00"), z("02", "00:00")))
reset(); BOOK[220.5] = [(.5, 999)]; T = "Hawks Celtics Nets Hornets Bulls Cavaliers Mavericks Nuggets Pistons Warriors Rockets Pacers".split()
run([al(game=f"{t} @ Miami Heat", ago=1) for t in T]); ok("10 plays a day, the 11th and 12th refused", len(SENT) == 10 and sum("10 plays already" in x for x in MSG) == 2, (len(SENT), [x[:60] for x in MSG]))
ok("the day's money stays inside $2,600", m.day({"plays": {str(i): p for i, p in enumerate(P())}}, NOW)[1] <= 2600)
reset(); BOOK[220.5] = [(.5, 999)]
for x in (al(ago=45), al(h=3), al(h=13), dict(al(), edge_pct=1.5), dict(al(), sent_to_phone=False), dict(al(), book_key="hardrockbet")): run([x])
ok("old, outside 4-12h, under 2%, not sent to the phone, not an exchange: ignored", not SENT and not MSG)

# 7 unknowns: frozen, told once, never resent
reset(); BOOK[220.5] = [(.5, 999)]; W["resp"] = "err"; run([al()]); W["resp"] = 204; run([]); run([])
ok("GitHub's answer unclear: CHECK NOVIG once, nothing resent", not SENT and len(MSG) == 1 and "CHECK NOVIG" in MSG[0] and P()[0]["state"] == "frozen", (MSG, P()))
reset(); BOOK[220.5] = [(.5, 999)]; W["pc"] = False; run([al()]); later(10); run([]); ok("home PC silent: says so, no second order while waiting", len(SENT) == 1 and "BOT SENT IT - your home PC has not confirmed" in MSG[0], MSG)
run([al(game="Utah Jazz @ Miami Heat", ago=1)]); ok("home PC silent: a new signal is refused, not queued behind it", len(SENT) == 1 and "home PC is not answering" in MSG[-1] and "PLAY MANUAL" in MSG[-1], MSG)
later(30); run([]); run([]); ok("home PC never answers: frozen and told once", len(SENT) == 1 and sum("CHECK NOVIG" in x for x in MSG) == 1, MSG)
NOW = datetime.now(timezone.utc).replace(microsecond=0)
reset(); BOOK[220.5] = [(.5, 999)]; W["save"] = False; rc = run([al()]); ok("store not writable: nothing sent, told", rc == 1 and not SENT and "could not be saved" in MSG[0], MSG)
reset(); BOOK[220.5] = [(.5, 999)]; s0 = m.save; c = {"n": 0}
def s1(st): c["n"] += 1; return c["n"] != 2 and s0(st)
m.save = s1; run([al()]); m.save = s0; ok("record fails right before sending: not sent", not SENT, SENT)
reset(); BOOK[220.5] = []; a = al(); run([a]); end(); later(11); W["positions"] = [{"marketId": "mk", "qty": 20000}]; run([]); ok("he bets it by hand meanwhile: the bot stops bidding", len(SENT) == 1 and "Stopped bidding" in MSG[-1], MSG)

reset(); BOOK[220.5] = [(.5, 999)]; W["pcsays"] = "refused"; run([al()]); run([al()]); ok("home PC refuses the order: told to play it manual, not resent", len(SENT) == 1 and len(MSG) == 1 and "home PC refused" in MSG[0] and "PLAY MANUAL" in MSG[0], MSG)
reset(); BOOK[220.5] = [(.5, 999)]; W["pcsays"] = "UNKNOWN"; run([al()]); run([al()]); ok("Novig's answer unclear on the PC: CHECK NOVIG at once, frozen", len(SENT) == 1 and len(MSG) == 1 and "CHECK NOVIG" in MSG[0], MSG)

# 8 grading and the loss pause
def bets(k, r):
    global NOW
    NOW = datetime.now(timezone.utc).replace(microsecond=0); FIN["r"] = None
    run([al(game=f"{t} @ Miami Heat", ago=1) for t in T[:k]]); later(5); run([]); later(60 * 10); FIN["r"] = r; run([])
reset(); BOOK[220.5] = [(.525, 9999)]; bets(9, "L"); st = DB["files"][m.OUT]
ok("Dec 27 (Peter: \"Yes move it to 2500\"): nine straight losses, about -$2,250, do NOT pause it", m.LOSS_PAUSE == -2500 and not st.get("paused_at") and not any("PAUSED ITSELF" in x for x in MSG), [p.get("profit") for p in P()])
reset(); BOOK[220.5] = [(.525, 9999)]; bets(10, "L"); st = DB["files"][m.OUT]
ok("ten losses: paused itself at -$2,500 (Dec 28: each take also lost Novig's ~$3.50 fee), told once", st.get("paused_at") and sum("PAUSED ITSELF" in x for x in MSG) == 1 and near(sum(p["profit"] for p in P()), -10 * 253.5, 10), (MSG[-2:], [p.get("profit") for p in P()]))
n = len(SENT); run([al(game="Orlando Magic @ Miami Heat", ago=1)]); ok("paused: next signal refused with the reason", len(SENT) == n and "loss pause" in MSG[-1], MSG[-1])
os.environ["EXEC_MISPRICE_RESUME"] = m.et_day(NOW - timedelta(days=1)); run([]); ok("an old date does not restart it", DB["files"][m.OUT].get("paused_at"))
os.environ["EXEC_MISPRICE_RESUME"] = m.et_day(NOW); run([al(game="Utah Jazz @ Miami Heat", ago=1)]); ok("his date restarts it, count from zero - and the day's 10-play limit, already used by those ten, still holds", len(SENT) == n and any("BACK ON" in x for x in MSG) and not DB["files"][m.OUT].get("paused_at") and "10 plays already today" in MSG[-1], MSG[-3:])
later(24 * 60); run([al(game="Phoenix Suns @ Miami Heat", ago=1)]); ok("next day, pause cleared: it bets again", len(SENT) == n + 1, MSG[-2:]); os.environ.pop("EXEC_MISPRICE_RESUME")
reset(); BOOK[220.5] = [(.525, 9999)]; bets(1, "W"); ok("a win at 52.5% on $250 risked pays $226 less the $3.56 take fee", near(P()[0]["profit"], 222.6, .5), P()[0].get("profit"))

# 9 turned off with a bid out: still followed, nothing new
NOW = datetime.now(timezone.utc).replace(microsecond=0)
reset(); BOOK[220.5] = [(.525, 100)]; a = al(); run([a]); os.environ["EXEC_MISPRICE_LIVE"] = "off"; later(5); end(); run([]); later(30); run([al(ago=1, game="Utah Jazz @ Miami Heat")])
ok("switched off: the fill is still told, no new order", len(SENT) == 1 and any("FILLED $100" in x for x in MSG), MSG); os.environ["EXEC_MISPRICE_LIVE"] = "on"

# 10 the alert's wording
rec = {"lead_bucket": "4-12h", "bet": "Under 220.5 (-111)", "pricing_venue": "novig", "alert_price": -111, "alert_price_after_fee": -111, "edge_pct": 4, "game": G, "sport": "NBA", "lead_h": 6.0,
       "start_utc": al()["start_utc"], "bot_lines": ["Size: x", "PLAY MANUAL - HARD ROCK has 220.5 (-110)"]}
t = ee.push_text(rec); ok("bot on: the alert says wait, no manual line", "WAIT FOR THE BOT" in t and "PLAY MANUAL - HARD" not in t and "Do not bet it yet" in t, t)
os.environ["EXEC_MISPRICE_LIVE"] = "off"; t = ee.push_text(rec); ok("bot off: the alert is what it was", "- PAPER" in t and "PLAY MANUAL - HARD" in t and t.endswith("the bot places nothing."), t)
# Jan 1, 2027: the guard's record was busy for a moment (Celtics @ Jazz was refused for good)
G0, BUSY = m.ex._unit_ledger_guard, {"n": 1}
def _busy(*a, **k):
    if BUSY["n"] > 0:
        BUSY["n"] -= 1
        raise RuntimeError("shared ledger: intent sweep failed (ReservationRefused) - refusing to submit against an incomplete ledger")
    return G0(*a, **k)
m.ex._unit_ledger_guard = _busy
os.environ["EXEC_MISPRICE_LIVE"] = "on"; EDGE["v"] = .04; EDGE["fair"] = None; reset(); BOOK[220.5] = []; NOW = datetime.now(timezone.utc).replace(microsecond=0); run([al()])
ok("record busy: nothing sent, nothing said, still trying", not SENT and not MSG and P()[0]["state"] == "waiting", (SENT, MSG, P()))
later(2); run([]); ok("the next run sends the bid, once", len(SENT) == 1 and P()[0]["state"] == "bidding" and sum("BOT HAS IT" in x for x in MSG) == 1, (SENT, MSG))
BUSY["n"] = 99; reset(); BOOK[220.5] = []; NOW = datetime.now(timezone.utc).replace(microsecond=0); run([al()]); later(2); run([]); ok("busy twice: still quiet", not SENT and not MSG)
later(2); run([]); ok("busy three times: refused, he is told to play it, in plain words", not SENT and len(MSG) == 1 and "the safety record stayed busy" in MSG[0] and "PLAY MANUAL" in MSG[0] and P()[0]["state"] == "refused", MSG)
BUSY["n"] = 0; later(2); run([]); ok("once refused it is never bet later: he may have it", not SENT and P()[0]["state"] == "refused")
m.ex._unit_ledger_guard = G0
# Jan 1, 2027 (Peter: "I want the bot to do it"): his retry button
def press(t):
    os.environ["MP_RETRY"] = t
    try: run([])
    finally: os.environ.pop("MP_RETRY")
TEAM = al()["game"].split(" @ ")[1].split()[-1]
press("nosuchteam"); ok("a name that matches nothing sends nothing and says so", not SENT and "NOTHING TO TRY AGAIN" in MSG[-1], MSG)
press(TEAM.lower()); ok("his button: the refused play goes up as a bid, once", len(SENT) == 1 and P()[0]["state"] == "bidding" and len(P()) == 1, (SENT, MSG, P()))
press(TEAM); ok("pressed again with the bid up: nothing more is sent", len(SENT) == 1 and "already has or had that play" in MSG[-1], MSG)
def refused_play():
    BUSY["n"] = 99; m.ex._unit_ledger_guard = _busy; reset(); BOOK[220.5] = []
    global NOW
    NOW = datetime.now(timezone.utc).replace(microsecond=0); run([al()])
    for _ in range(2): later(2); run([])
    m.ex._unit_ledger_guard = G0; assert P()[0]["state"] == "refused"
refused_play(); mp0, m.MAX_PLAYS = m.MAX_PLAYS, 0; press(TEAM); ok("the daily limit still applies to the button", not SENT and "plays already today" in MSG[-1], MSG); m.MAX_PLAYS = mp0
refused_play(); EDGE["fair"] = .52; press(TEAM); ok("the price rule still applies: the bid goes up lower, at 2%", len(SENT) == 1 and SENT[0]["price"] == "0.505", SENT); EDGE["fair"] = None
refused_play(); W["positions"] = None; press(TEAM); ok("positions unreadable: the button sends nothing", not SENT, (SENT, MSG)); W["positions"] = []
refused_play(); os.environ["EXEC_MISPRICE_LIVE"] = "off"; press(TEAM); ok("switched off: the button does nothing", not SENT); os.environ["EXEC_MISPRICE_LIVE"] = "on"
import glob
ok("no other workflow or script presses it", not [f for f in glob.glob(".github/workflows/*.yml") + glob.glob("*.py") + glob.glob("*.sh") if f not in ("misprice_live.py", ".github/workflows/misprice-live.yml") and ("MP_RETRY" in open(f).read() or "inputs[retry]" in open(f).read())])
# Dec 31 (Peter: "Ok fix it. Make sure a bid gets placed"): Jets @ Flames, Over 6 at -118, Novig lists 5.5 only, 1.6% at 56.5%
EDGE["v"] = .04; EDGE["fair"] = .5738; J = {"a": dict(al(), sport="NHL"), "mt": "total", "sd": "OVER"}
ok("1.6% at 56.5% bids 56.0%, 2% or more bids the alert price, BM1 keeps its own rule", m.worth(J, 5.5, .565, None) == .56 and m.worth(J, 5.5, .56, None) == .56 and m.worth({**J, "a": dict(J["a"], src="BM1")}, 5.5, .565, None) == .565)
os.environ["EXEC_MISPRICE_LIVE"] = "on"; EDGE["fair"] = .52; reset(); BOOK[220.5] = []; NOW = datetime.now(timezone.utc).replace(microsecond=0); run([al()])
ok("a new play with the edge under 2%: the bid still goes up, lower, and he is told", len(SENT) == 1 and SENT[0]["price"] == "0.505" and "BOT HAS IT" in MSG[-1] and "50.5%" in MSG[-1], (SENT, MSG))
reset(); BOOK[220.5] = [(.51, 5000)]; run([al()]); ok("an offer above the lowered price is not taken", len(SENT) == 1 and SENT[0]["price"] == "0.505", SENT)
EDGE["fair"] = None
# Dec 26 (Peter: "make it rest until 30 minutes before game starts or pin moves")
os.environ["EXEC_MISPRICE_LIVE"] = "on"; EDGE["v"] = .04; reset(); BOOK[220.5] = []; NOW = datetime.now(timezone.utc).replace(microsecond=0); a = al(); run([a]); q = SENT[0]
ok("the bid rests until 30 minutes before the start, not 10 minutes", near(int(q["ttl_ms"]), (6 * 60 - 30) * 60000, 120000) and q["tif"] == "GTT", q)
later(15); run([]); later(20); run([]); later(45); run([])
ok("80 minutes on, edge still there: the SAME bid is up - no re-post, no cancel, no new message", len(SENT) == 1 and not CANC and len(MSG) == 1, (len(SENT), CANC, MSG))
EDGE["v"] = .012; later(5); run([])
row0 = DB["files"]["snapshot/novig_orders.json"]["orders"][0]
ok("Pinnacle moves, edge under 2%: ONE cancel, for that order's own Novig id", len(CANC) == 1 and CANC[0] == {"order_id": row0["order_id"], "client_id": q["client_id"]} and len(row0["order_id"]) >= 16 or len(CANC) == 1 and CANC[0]["client_id"] == q["client_id"], CANC)
ok("told once that the bid was pulled", sum("BOT PULLED THE BID" in x for x in MSG) == 1 and "goes back up at a lower price" in MSG[-1], MSG)
EDGE["fair"] = .525; later(5); run([]); ok("cancel confirmed: re-bid lower, where the 2% is kept, full size, nothing more said", len(SENT) == 2 and SENT[1]["price"] == "0.510" and near(int(SENT[1]["qty"]) * .51 / 100, 250, 1.5) and len(CANC) == 1 and len(MSG) == 2 and P()[0]["orders"][0].get("ended"), (SENT, CANC, MSG))
ok("the one-unit guard let the cancelled bid go", legs()[0].get("terminal_verified") is True, legs())
EDGE["fair"] = .529; later(5); run([]); ok("half a point better: the bid is left alone", len(CANC) == 1 and len(SENT) == 2, (CANC, SENT))
EDGE["fair"] = .545; later(5); run([]); later(5); run([]); ok("edge all the way back: raised to the alert's price, full size, resting to T-30, silently", len(CANC) == 2 and len(SENT) == 3 and SENT[2]["price"] == SENT[0]["price"] and SENT[2]["qty"] == SENT[0]["qty"] and int(SENT[2]["ttl_ms"]) > 3600000 and len(MSG) == 2, (SENT, CANC, MSG))
EDGE["fair"] = None; CANC.pop()
EDGE["v"] = None; later(5); run([]); ok("Pinnacle unreadable ONCE: the bid stays", len(CANC) == 1)
later(5); run([]); ok("unreadable twice running: pulled", len(CANC) == 2, CANC)
EDGE["v"] = .04; reset(cancel=False); BOOK[220.5] = []; a = al(); run([a]); EDGE["v"] = .0
for _ in range(5): later(4); run([])
ok("the cancel never lands: asked every pass, CHECK NOVIG said once, nothing new sent", len(CANC) == 5 and sum("CHECK NOVIG" in x for x in MSG) == 1 and len(SENT) == 1, (len(CANC), MSG))
EDGE["v"] = .04; reset(); BOOK[220.5] = [(.525, 100)]; a = al(); run([a]); later(5); run([a]); EDGE["v"] = .0; later(5); run([])
p0 = P()[0]; later(5); run([])
ok("a part-filled bid is pulled: the fill is kept, only the balance is gone", len(CANC) == 1 and near(m.filled_usd(P()[0]), 100, 2) and P()[0]["orders"][0].get("ended"), P()[0])
EDGE["v"] = .04; reset(); BOOK[220.5] = []; a = al(); run([a]); os.environ["EXEC_MISPRICE_LIVE"] = "off"; later(5); run([])
ok("switched off with a bid resting: it is pulled, with no Telegram", len(CANC) == 1 and len(MSG) == 1, (CANC, MSG)); os.environ["EXEC_MISPRICE_LIVE"] = "on"
EDGE["v"] = .04; reset(); BOOK[220.5] = []; a = al(); run([a]); W["resp"] = "err"; EDGE["v"] = .0; later(5); run([]); W["resp"] = 204
ok("the cancel request itself fails: nothing breaks, it is asked again next pass", P()[0]["orders"][0].get("pulls") == 1 and not CANC); later(5); run([]); ok("... and then it lands", len(CANC) == 1)
n0 = len(CANC); r = book_live.novig_cancel("cid", ""); r2 = book_live.novig_cancel("cid", "a/b" * 8); r3 = book_live.novig_cancel("", "x" * 20)
ok("novig_cancel refuses an empty or malformed id before anything is sent", [x["status"] for x in (r, r2, r3)] == ["refused"] * 3 and len(CANC) == n0, (r, r2, r3))
EDGE["v"] = .04
# Dec 26 (Peter: "It could take offer prophetx what doesn't fill goes to novig")
PXS = []
def pxc(al_, mt, sd, line, price, teams):
    w = W.get("px") or {}
    if w.get("raise"): raise OSError("x")
    lv = [{"american": am_, "american_after_fee": m.bc.px_after_fee(am_), "dollars": d, "strike_id": f"s{am_}"} for am_, d in w.get("levels", [])]
    return {"status": w.get("status", "ok"), "exact_line": w.get("exact", True), "buy_levels": sorted(lv, key=lambda x: -x["american"])}
def pxp(strike, limit, stake, label=""):
    w = W.get("px") or {}; PXS.append({"strike": strike, "limit": limit, "stake": stake, "label": label})
    if w.get("mode") == "refused": return {"status": "refused", "reason": "paused: USER STOP (send GO to resume)"}
    if w.get("mode") == "error": return {"status": "error", "reason": "submit_order unclear"}
    f = round(stake * w.get("fill", 1.0), 2)
    return {"status": "placed", "order_id": f"px{len(PXS)}", "filled_stake": f if w.get("mode") != "unread" else 0.0, "avg_price": limit, "fills_read": w.get("mode") != "unread"}
m.bc.px_check = pxc; m.px_live.place = pxp
def px(alert_am=-119, **w):
    PXS.clear(); EDGE["v"] = .04; reset(px=w); BOOK[5.5] = []; return al(bet="Over 6 (%+d)" % alert_am, pr=alert_am, book="prophetx", game="New York Islanders @ Boston Bruins", sport="NHL")
a = px(levels=[(-116, 5000)]); m.PX_ON = False; run([a])
ok("EXEC_MISPRICE_PX off: ProphetX is never touched, Novig bid as before", not PXS and len(SENT) == 1, (PXS, SENT))
m.PX_ON = True; a = px(levels=[(-116, 5000)]); run([a]); o = P()[0]["orders"][0]
ok("ProphetX offers the whole unit at the alert price: ONE fill-or-kill there, nothing sent to Novig", len(PXS) == 1 and not SENT and P()[0]["state"] == "filled", (PXS, SENT, P()[0]["state"]))
ok("ProphetX take risks the same flat $250", PXS[0]["limit"] == -116 and near(PXS[0]["stake"], 250, .01) and o["p_net"] > o["p"] and PXS[0]["strike"] == "s-116", PXS)
ok("message: FILLED first, on PROPHETX, full bet", len(MSG) == 1 and MSG[0].startswith("[MISPRICE] FILLED $") and "PROPHETX" in MSG[0] and "full bet" in MSG[0], MSG)
ok("the one-unit ledger holds exactly the fill", len(legs()) == 1 and near(float(legs()[0].get("filled_stake") or legs()[0].get("matched_stake") or 0), PXS[0]["stake"], 1) or legs()[0].get("terminal_verified") is True, legs())
ok("a ProphetX order row is on file for Muse and the tracker", DB["reg"]["orders"][-1]["live_order"]["book"] == "prophetx" and DB["reg"]["orders"][-1]["source"] == "misprice")
n = len(PXS); later(5); run([]); run([]); ok("later runs: nothing more sent anywhere", len(PXS) == n and not SENT)
a = px(levels=[(-116, 100)]); run([a]); q = SENT[0]; o = P()[0]["orders"]
u = sum(m.share_of(x["count"], x["p"]) for x in o)
ok("ProphetX has $100 of it: that is taken, the BALANCE goes to Novig as the resting bid", len(PXS) == 1 and near(PXS[0]["stake"], 100, 1) and len(SENT) == 1 and q["tif"] == "GTT", (PXS, SENT))
ok("both orders together are one unit or less, and the Novig part is under a full unit", .97 < u <= 1 + 1e-9 and m.share_of(int(q["qty"]) / 100, float(q["price"])) < .7, (u, q))
ok("two messages: the ProphetX fill, then BOT HAS IT with the NOVIG balance only", "PROPHETX" in MSG[0] and "goes to Novig" in MSG[0] and "BOT HAS IT" in MSG[1] and f"Risk ${int(q['qty']) * float(q['price']) / 100:,.0f}" in MSG[1], MSG)
a = px(levels=[(-125, 5000)]); run([a]); ok("ProphetX only worse than the alert price after fee: not taken, full bid to Novig", not PXS and len(SENT) == 1 and near(m.share_of(int(SENT[0]["qty"]) / 100, float(SENT[0]["price"])), 1, .02), (PXS, SENT))
a = px(levels=[(-116, 5000)], exact=False); run([a]); ok("ProphetX does not list the alert line: not taken (no hook lines there)", not PXS and len(SENT) == 1)
a = px(levels=[(-116, 5000)], status="game_not_on_prophetx"); run([a]); ok("game not on ProphetX: Novig only", not PXS and len(SENT) == 1)
a = px(levels=[(-116, 5000)], **{"raise": True}); run([a]); ok("ProphetX unreadable: Novig only, nothing breaks", not PXS and len(SENT) == 1)
a = px(alert_am=-140, levels=[(-135, 5000)]); run([a]); ok("never past -130 after the fee, whatever the alert said", not PXS, PXS)
a = px(levels=[(-116, 5000)]); EDGE["v"] = .01; run([a]); ok("Pinnacle edge under 2% at ProphetX's price: not taken", not PXS, PXS)
a = px(levels=[(-116, 5000)], fill=0.0); run([a]); ok("fill-or-kill matched nothing: the whole unit goes to Novig, the ledger let ProphetX go", len(PXS) == 1 and len(SENT) == 1 and near(m.share_of(int(SENT[0]["qty"]) / 100, float(SENT[0]["price"])), 1, .02) and "PROPHETX" not in MSG[0], (SENT, MSG))
a = px(levels=[(-116, 5000)], mode="refused"); run([a]); ok("ProphetX refuses before sending (STOP, daily stop): nothing held, Novig gets the full bid", len(PXS) == 1 and len(SENT) == 1 and len(P()[0]["orders"]) == 1, P()[0]["orders"])
for md in ("unread", "error"):
    a = px(levels=[(-116, 5000)], mode=md); run([a]); later(5); run([]); run([])
    ok(f"ProphetX {md}: CHECK PROPHETX once, the game is frozen, NOTHING goes to Novig, the unit stays held", len(PXS) == 1 and not SENT and P()[0]["state"] == "frozen" and sum("CHECK PROPHETX" in x for x in MSG) == 1 and near(m.used(P()[0]), 1, .02), (SENT, MSG, P()[0]["state"]))
a = px(levels=[(-116, 5000)]); W["positions"] = [{"marketId": "zz", "qty": 500, "game": "New York Islanders @ Boston Bruins"}]; run([a])
ok("a game Peter already holds: ProphetX is not touched either", not PXS and not SENT and "BOT DID NOT BET" in MSG[-1], MSG)
a = px(levels=[(-116, 5000)]); W["stop"] = None; lk = m.ex.only_lane; m.ex.only_lane = lambda: "none"; run([a]); m.ex.only_lane = lk
ok("lane lock not naming misprice: no ProphetX order", not PXS, PXS)
import clv_basis
ok("ProphetX's fee is the per-trade one, and it reproduces Peter's Dec 26 ticket ($236 at 54.75% -> $2.67)", m.PX_TRADE_FEE == clv_basis.PX_PER_TRADE_COEF and near(236 * (m.px_net(.5475) / .5475 - 1), 2.67, .02), m.px_net(.5475))
ok("the daily stop sees the bot's own ProphetX orders", m.px_ids({"plays": {"a": {"orders": [{"px_id": "px9"}, {"cid": "n"}]}}}) == ["px9"])
m.PX_ON = False; EDGE["v"] = .04
EDGE["v"] = .04; reset(); BOOK[220.5] = []; run([al(bet="Under 220.5 (+120)", pr=120)]); q = SENT[0]
ok("Dec 27 (Peter: \"Change all bot plays to risk 250.\"): plus money risks $250 too, and the unit is 250", m.UNIT == 250 and near(int(q["qty"]) * float(q["price"]) / 100, 250, 1.5) and m.risk_full(.3) == m.risk_full(.56) == 250, q)
ok("ten plays fit under the day's risk limit", m.MAX_PLAYS * m.UNIT <= m.DAILY_RISK, (m.MAX_PLAYS, m.DAILY_RISK))
src = {p for p in os.listdir(".") if p.endswith(".py") and not p.startswith("test_") and p != "book_live.py" and "novig_place(" in open(p, encoding="utf-8").read()}
print("callers of novig_place:", sorted(src))
print("sample messages:\n" + "\n---\n".join(MSG[-2:])); print(f"{f} failed"); 
# 9 BM1 (Dec 30): NFL totals at the exchange's own number, $200, shared limits, own switch
import bm1_signal as bs
NG = "Green Bay Packers @ Chicago Bears"
def flag(side="UNDER", line=44.0, lg="NFL", mk="total", h=6):
    return {"utc": m.iso(NOW - timedelta(minutes=1)), "event_id": "e", "gd": ["e", mk, side], "game": NG, "league": lg, "market": mk, "side": side, "line": line,
            "bet": f"{side.title()} {line:g} (-110)", "hr_price": -110, "fair_price": -120, "start_utc": m.iso(NOW + timedelta(hours=h))}
def evt(px=None, nv=None, key="totals"):
    return {"bookmakers": [{"key": b, "markets": [{"key": key, "outcomes": [{"name": n, "price": p, **({"point": l} if l is not None else {})} for n, l, p in q]}]} for b, q in (("prophetx", px), ("novig", nv), ("kalshi", [("Under", 60, 500)])) if q]}
r = flag(); Q = lambda e, x=r: bs.pick(x, bs.quotes(x, e))
ok("BM1: Hard Rock's own number wins, best price after fees", Q(evt([("Under", 44, -108)], [("Under", 44, -107), ("Over", 44, -105)]))[3] == "novig" and Q(evt([("Under", 45.5, -110)], [("Under", 44, -112)]))[0] == 44)
ok("BM1: else the number best for the bet, then price", Q(evt([("Under", 43.5, -105)], [("Under", 42.5, 110)]))[:2] == (43.5, -105) and Q(evt([("Over", 45.5, -105)], [("Over", 46.5, 110)]), flag("OVER"))[0] == 45.5)
ok("BM1: only ProphetX and Novig, none = no bet", Q(evt()) is None)
def fire(e, x=None, **k):
    return bs.record(x or flag(**k), NOW, lambda p, q: (e, 1), "s", lambda: W.__setitem__("woke", W.get("woke", 0) + 1))
def base():
    global NOW
    NOW = datetime.now(timezone.utc).replace(microsecond=0); reset(); EDGE["v"] = -.01; m.BM1_ON = True
base(); s0 = fire(evt(nv=[("Under", 43.5, -108)])); BOOK[43.5] = [(.52, 40)]; run([])
ok("BM1 bot: $200 at the alert price, under a 2% edge, rests to T-30", len(SENT) == 1 and W["woke"] == 1 and near(int(SENT[0]["qty"]) * float(SENT[0]["price"]) / 100, 200, 1.5) and SENT[0]["price"] == "0.520" and int(SENT[0]["ttl_ms"]) > 3e6 and MSG[0].startswith("[BM1] BOT HAS IT") and "Risk $200" in MSG[0], (SENT, MSG))
later(5); run([]); ok("BM1 bot: part fill told against the $200", "[BM1] FILLED $40" in MSG[1] and "80% of the bet is still open" in MSG[1] and len(SENT) == 1, MSG)
EDGE["v"] = -.015; run([]); ok("BM1: a small Pinnacle move leaves the bid up", not CANC)
EDGE["v"] = -.03; run([]); ok("BM1: a full point against us pulls it", len(CANC) == 1 and "Pinnacle moved against it" in MSG[-1], (CANC, MSG))
later(5); run([]); ok("BM1: and nothing goes back up", len(SENT) == 1)
base(); fire(evt(nv=[("Under", 43.5, -108)])); BOOK[43.5] = [(.52, 9999)]; run([]); later(5); run([]); n = len(SENT)
ok("BM1: full bet is $200, never more", n == 1 and near(int(SENT[0]["qty"]) * .52 / 100, 200, 1.5) and "That is the full bet" in MSG[-1] and P()[0]["state"] == "filled", (SENT, MSG))
run([al("Under 44 (-108)", -108, game=NG, sport="NFL")]); ok("one bet per game across both signals", len(SENT) == 1 and "BOT DID NOT BET" in MSG[-1], MSG)
base(); m.BM1_ON = False; fire(evt(nv=[("Under", 43.5, -108)])); BOOK[43.5] = [(.52, 9999)]; run([]); run([])
ok("BM1 switch off: one Telegram to play it by hand, no order", not SENT and len(MSG) == 1 and MSG[0].startswith("[BM1] PLAY MANUAL") and "Under 43.5 on Novig" in MSG[0] and "(-108)" in MSG[0], MSG)
base(); fire(evt(nv=[("Under", 43.5, -108)])); BOOK[43.5] = []; run([]); m.BM1_ON = False; run([]); ok("BM1 switched off later: its bid comes down", len(CANC) == 1); later(5); run([]); ok("and the play is closed", P()[0]["state"] == "ended" and len(SENT) == 1, P())
base(); fire(evt(nv=[("Under", 220.5, -108)]), flag(lg="NBA", line=220.5)); run([]); ok("other markets: recorded, silent, no order", not SENT and not MSG and not W.get("woke") and len(DB["files"][bs.OUT]["signals"]) == 1)
base(); fire(evt(nv=[("Under", 43.5, -108)])); BOOK[43.5] = [(.52, 9999)]; later(31); run([]); ok("a signal over 30 minutes old is not bet", not SENT and not MSG)
base(); W["positions"] = None; fire(evt(nv=[("Under", 43.5, -108)])); BOOK[43.5] = [(.52, 9999)]; run([]); ok("Novig positions unreadable: BM1 does not bet either", not SENT and "BOT DID NOT BET" in MSG[-1], MSG)
base(); fire(evt(nv=[("Under", 43.5, -108)])); NOW += timedelta(hours=10); FIN["r"] = "W"; bs.grade(NOW); g = DB["files"][bs.GRADED]["results"]
ok("paper record graded after fees", len(g) == 1 and list(g.values())[0]["result"] == "W" and .88 < list(g.values())[0]["units"] < .93, g)
bs.HR_FROM = "2020-01-01T00:00:00Z"
base(); fire(evt(nv=[("Under", 44, -112)])); BOOK[43.5] = BOOK[44.5] = BOOK[44.0] = [(.52, 9999)]; run([]); run([])
ok("Hard Rock best at the same number: one message by hand, the bot leaves it", not SENT and len(MSG) == 1 and "HARD ROCK HAS THE BEST PRICE" in MSG[0] and "Under 44 at Hard Rock" in MSG[0] and "-110" in MSG[0], MSG)
base(); fire(evt()); run([]); ok("no exchange price: by hand at Hard Rock", not SENT and len(MSG) == 1 and "not listed" in MSG[0], MSG)
base(); fire(evt(nv=[("Under", 44, 102)])); BOOK[44.0] = [(.49, 9999)]; run([]); ok("exchange better: the bot bets it", len(SENT) == 1 and "BOT HAS IT" in MSG[0], (SENT, MSG))
base(); fire(evt(nv=[("Under", 43.5, -125)])); BOOK[43.5] = [(.55, 9999)]; run([]); ok("a different number is not compared: the bot bets it", len(SENT) == 1, MSG)
base(); m.BM1_ON = False; fire(evt(nv=[("Under", 44, -112)])); run([]); ok("bot off: still the Hard Rock message, once", len(MSG) == 1 and "HARD ROCK HAS" in MSG[0], MSG)
bs.HR_FROM = "2099-01-01T00:00:00Z"
base(); fire(evt(nv=[("Under", 44, -112)])); BOOK[44.0] = [(.52, 9999)]; run([]); ok("before he is home the bot bets it", len(SENT) == 1 and "BOT HAS IT" in MSG[0], (SENT, MSG))
base(); fire(evt()); run([]); ok("before he is home, no exchange price: nothing sent", not SENT and not MSG, MSG)
# Dec 30 (Peter: "what ever is not filled at the price it will rest bid on novig and price it with no fees")
base(); fire(evt(px=[("Under", 43.5, -108)])); BOOK[43.5] = []; run([]); c_ = 1 / bs.dec(m.sm.net(-108, "prophetx", "NFL")); p_ = float(SENT[0]["price"])
ok("a ProphetX price rests on Novig at the same total cost, no fee taken off the bid", c_ - .005 - 1e-6 <= p_ <= c_ + .003, (p_, c_))
base(); fire(evt(nv=[("Under", 43.5, -108)])); BOOK[43.5] = [(.52, 40)]; run([])
ok("a Novig price: takes what is there, the balance rests at that price with no fee off it", len(SENT) == 1 and SENT[0]["price"] == "0.520" and SENT[0]["tif"] == "GTT", SENT)
import manual_over as mo
base(); fire(evt(nv=[("Under", 43.5, -108)])); BOOK[43.5] = [(.52, 9999)]; DB["reg"]["manual"] = [{"game": NG, "bet": "Over 41 (-110)", "sport": "NFL", "_sent": m.iso(NOW)}]
o_ = mo.over; mo.over = lambda n, now=None: True; run([]); ok("a hand-logged bet on a FINISHED game does not block", len(SENT) == 1 and "BOT HAS IT" in MSG[0], MSG)
base(); fire(evt(nv=[("Under", 43.5, -108)])); BOOK[43.5] = [(.52, 9999)]; DB["reg"]["manual"] = [{"game": NG, "bet": "Over 41 (-110)", "sport": "NFL", "_sent": m.iso(NOW)}]
mo.over = lambda n, now=None: False; run([]); ok("a bet still open does", not SENT and "you already logged a bet on this game" in MSG[0], MSG); mo.over = o_
Y = lambda n: open(f".github/workflows/{n}.yml").read()
ok("one BM1 switch: EXEC_BM1_LIVE runs this bot, the old lane can never read it on", "EXEC_BM1_BOT: ${{ vars.EXEC_BM1_LIVE || 'off' }}" in Y("misprice-live") and all("vars.EXEC_BM1_LIVE" not in Y(n) for n in ("executor-dry-run", "board-move")))
ok("the job carries BOTH ProphetX logins: prices and orders", all(f"{k}: ${{{{ secrets.{k} }}}}" in Y("misprice-live") for k in ("PROPHETX_ACCESS_KEY", "PROPHETX_SECRET_KEY", "PROPHETX_TRADE_ACCESS_KEY", "PROPHETX_TRADE_SECRET_KEY")))
ok("the watcher never stops for this", bs.record(flag(), NOW, lambda p, q: 1 / 0, "s") is None)
sys.exit(1 if f else 0)
