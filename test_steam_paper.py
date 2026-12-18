#!/usr/bin/env python3
"""STEAM paper lane (Dec 17): rules match the verified reproduction; paper only; switches default OFF. No network."""
import json
import os
import sys

for k in list(os.environ):
    if k.startswith("STEAM_"):
        os.environ.pop(k)
import steam_paper as sp

OK, BAD = [], []


def ck(n, g, w):
    (OK if g == w else BAD).append(n)
    print(("  ok   " if g == w else "  FAIL ") + f"{n}: got {g!r} want {w!r}")


def A(t, game, bet, book, kind, paf=-110, pb=True, eb=True, res="W", start="2026-12-20T00:00:00Z"):
    return {"alert_utc": t, "start_utc": start, "sport": "NBA", "game": game, "bet": bet, "book_key": book, "kind": kind,
            "price": paf, "price_after_fee": paf, "pricing_bettable": pb, "executable_book": eb, "result": res,
            "point": 220.5, "prices_at_alert": {"novig": {"price": -105}}}


alerts = [A("2026-12-19T01:00:00Z", "A @ B", "Under 220.5 (-110)", "hardrockbet", "tot"),
          A("2026-12-19T02:00:00Z", "A @ B", "Over 220.5 (-110)", "prophetx", "tot"),          # same game+market: not first
          A("2026-12-19T01:00:00Z", "C @ D", "Under 210.5 (-115)", "hardrockbet", "tot", paf=-115, res="L"),
          A("2026-12-19T01:00:00Z", "E @ F", "E -3.5 (-108)", "prophetx", "spr"),
          A("2026-12-19T01:00:00Z", "G @ H", "G -3.5 (-108)", "hardrockbet", "spr", eb=False),   # flag fails
          A("2026-12-20T01:00:00Z", "I @ J", "Over 200.5 (-110)", "hardrockbet", "tot"),         # in-play: dropped
          A("2026-12-19T01:00:00Z", "K @ L", "K -1.5 (-110)", "novig", "spr")]                   # other venue
store = {}


class Reg:
    @staticmethod
    def read_json(p, timeout=15):
        return (store.get(p), None if p in store else "http 404")

    @staticmethod
    def put_json(p, obj, msg="", tries=3):
        store[p] = json.loads(json.dumps(obj))
        return True


sys.modules["registry"] = Reg
os.makedirs("/tmp/stp", exist_ok=True)
cwd = os.getcwd()
os.chdir("/tmp/stp")
os.makedirs("rotation/forward", exist_ok=True)
json.dump({"hybrid_qualify": ["SOLO (reg 26)"], "hybrid_dropped": ["STEAM (reg 6) - sharp alerts, all graded"]},
          open("rotation/forward/partial_2026-12-17.json", "w"))
json.dump({"alerts": alerts}, open("alerts.json", "w"))
json.dump({"certified": {}}, open("paper/clv_certified.json", "w") if os.makedirs("paper", exist_ok=True) is None else None)
sp.FORWARD_FROM = "2026-12-18T00:00:00Z"
rc = sp.main()
os.chdir(cwd)
it = store[sp.STORE]["items"]
by = {(r["game"], r["bet"][:5]): r for r in it.values()}
ck("ran", rc, 0)
ck("first signal per game+market is recorded and counted", by[("A @ B", "Under")]["first"], True)
ck("a later opposite-side signal on the same game+market is NOT first", by[("A @ B", "Over ")]["first"], False)
ck("strategy split", sorted({r["strategy"] for r in it.values() if r["first"]}), ["HR UNDERS", "PX SPREADS", "other"])
ck("HR unders band", (by[("A @ B", "Under")]["hr_unders_band"], by[("C @ D", "Under")]["hr_unders_band"]),
   ("-110 or better", "worse than -110"))
ck("executable_book false is not recorded", ("G @ H", "G -3.") in by, False)
ck("in-play alert is not recorded", ("I @ J", "Over ") in by, False)
ck("rotation status read from the forward pick", by[("A @ B", "Under")]["rotation"], "excluded")
ck("graded at the after-fee price", by[("A @ B", "Under")]["units"], round(1 + 100 / 110 - 1, 4))
ck("alternatives captured", by[("A @ B", "Under")]["alternatives"], {"novig": {"price": -105}})
ck("every live switch OFF by default", store[sp.STORE]["switches"],
   {"STEAM_HR_UNDERS_LIVE": False, "STEAM_HR_OVERS_LIVE": False, "STEAM_HR_SPREADS_LIVE": False,
    "STEAM_PX_SPREADS_LIVE": False, "STEAM_HR_UNDERS_110_LIVE": False, "STEAM_HR_NOTIFY": False, "STEAM_NFL_OVERS_LIVE": False})
src = open(os.path.join(cwd, "steam_paper.py")).read()
ck("no order path in the module", any(w in src for w in ("live_order(", "rest_bid(", "novig_place", "kalshi_place")), False)
print(f"\n{len(OK)} passed, {len(BAD)} failed")
sys.exit(1 if BAD else 0)
