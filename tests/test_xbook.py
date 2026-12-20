"""Dec 19 (Peter: "Add the data"): cross-book money - grouping across books, net of the other side, Polymarket US side
parsing, the first-crossing log and the board card. Information only; no network."""
import os
import sys
from datetime import datetime, timezone

ROOT = os.path.join(os.path.dirname(os.path.abspath(__file__)), "..")
sys.path.insert(0, ROOT)
os.chdir(ROOT)
import xbook as xb
import board_build as bb

P = F = 0


def ok(name, cond):
    global P, F
    if cond:
        P += 1
    else:
        F += 1
        print("FAIL", name)


NOW = datetime(2026, 12, 19, 18, 0, tzinfo=timezone.utc).timestamp()
START = NOW + 7 * 3600
T_K = ["Chicago Bears", "Buffalo Bills"]
T_P = ["Chicago", "Buffalo"]          # Polymarket US style names: must still match the same game
T_N = ["Buffalo Bills", "Chicago Bears"]   # a book listing the teams the other way round


def row(book, teams, market, side, line, depth, price, start=START, league="NFL"):
    """`depth` here is the side's NEW money (what summarize() sums)."""
    return dict(book=book, league=league, date="2026-12-19", teams=teams, game=" @ ".join(teams), market=market,
                side=side, line=line, side_label="", depth=depth, new=depth, price=price, start=start)


rows = [
    row("kalshi", T_K, "spread", 1, -3.5, 30e3, 0.50),      # Bills -3.5
    row("novig", T_N, "spread", 0, -3.5, 70e3, 0.51),       # Bills -3.5 (teams flipped: side 0 = Bills)
    row("polymarket_us", T_P, "spread", 1, -3.5, 164e3, 0.49),
    row("novig", T_N, "spread", 1, 3.5, 40e3, 0.50),        # Bears +3.5: the other side
    row("kalshi", T_K, "total", "UNDER", 37.5, 71e3, 0.45),
    row("novig", T_K, "total", "OVER", 37.5, 12e3, 0.56),
    row("kalshi", T_K, "moneyline", 0, None, 20e3, 0.40),   # Bears ML $20k: under the NFL $25k minimum
    row("kalshi", T_K, "spread", 1, -3.5, 999e3, 0.50, start=NOW - 60),   # game already started: never counted
    row("kalshi", T_K, "spread", 1, -10.5, 500e3, 0.85),    # far-off strike outside the line band: never counted
]
items = xb.summarize(rows, NOW)
by = {(x["market"], str(x["side"]), x["line"]): x for x in items}
b = by.get(("spread", "Buffalo Bills", -3.5)) or by.get(("spread", "Buffalo", -3.5))
ok("Bills -3.5 is one row across three books", b is not None and set(b["by_book"]) == {"kalshi", "novig", "polymarket_us"})
ok("... summed: 30k + 70k + 164k", b is not None and b["total"] == 264000)
ok("... netted against Bears +3.5 (40k)", b is not None and b["other"] == 40000 and b["net"] == 224000)
ok("... over the NFL $50k trigger", b is not None and b["over_trigger"] is True)
ok("... best price is the cheapest book (Polymarket US 0.49)", b is not None and b["best_book"] == "polymarket_us" and b["best_price"] == 0.49)
ok("Bears +3.5 nets negative: not listed", ("spread", "Chicago Bears", 3.5) not in by and ("spread", "Chicago", 3.5) not in by)
u = by.get(("total", "UNDER", 37.5))
ok("Under 37.5 nets 71k - 12k = 59k", u is not None and u["net"] == 59000)
ok("Over 37.5 (net negative) not listed", ("total", "OVER", 37.5) not in by)
ok("$20k NFL moneyline is under the $25k NFL minimum", not any(x["market"] == "moneyline" for x in items))
ok("started game and far-off strike never counted", all(x["total"] < 999e3 and x["line"] != -10.5 for x in items))
ok("sorted by net, biggest first", [x["net"] for x in items] == sorted([x["net"] for x in items], reverse=True))

# NBA minimum is lower than NFL's (by league)
nba = [row("kalshi", ["Boston Celtics", "Miami Heat"], "total", "UNDER", 220.5, 12e3, 0.5, league="NBA")]
ok("NBA $12k shows (NBA minimum $10k)", len(xb.summarize(nba, NOW)) == 1)
ok("... but is below the NBA $25k trigger", xb.summarize(nba, NOW)[0]["over_trigger"] is False)

# Polymarket US: a long side is backed by bids; a short side by offers (an offer to sell long at p = a bid for short at 1-p)
book = {"bids": [{"px": {"value": "0.48"}, "qty": "1000"}, {"px": "0.46", "qty": "500"}, {"px": "0.30", "qty": "9999"}],
        "offers": [{"px": "0.52", "qty": "2000"}, {"px": "0.53", "qty": "100"}]}
got = xb.pm_side_rows(book, [(True, 1, -3.5, "Bills -3.5"), (False, 0, 3.5, "Bears +3.5")])
long_, short_ = got
ok("long side depth = bids within 3c of the best bid (0.48*1000 + 0.46*500)", abs(long_[3] - (480 + 230)) < 1e-6)
ok("... a far-off 30c bid is not counted", long_[3] < 1000)
ok("long side price = best offer", long_[4] == 0.52)
ok("short side depth = offers as short bids ((1-0.52)*2000 + (1-0.53)*100)", abs(short_[3] - (960 + 47)) < 1e-6)
ok("short side price = 1 - best bid", short_[4] == 0.52)

# new money = total depth now minus the side's normal level (median over 4 hours); unknown under an hour of history
H = [[NOW - 3 * 3600, 100e3], [NOW - 2 * 3600, 110e3], [NOW - 3600, 90e3], [NOW - 30 * 60, 100e3]]
ok("new = now 180k - median 100k", xb.new_money(H, 180e3, NOW) == 80e3)
ok("a dip below normal is not negative new money", xb.new_money(H, 50e3, NOW) == 0.0)
ok("a standing $5M wall with no change is NOT new money", xb.new_money([[NOW - 2 * 3600, 5e6], [NOW - 3600, 5e6]], 5e6, NOW) == 0.0)
ok("under an hour of history -> unknown (None), not zero", xb.new_money([[NOW - 20 * 60, 100e3]], 500e3, NOW) is None)
ok("this run's own reading (last 5 min) is not its own baseline", xb.new_money([[NOW - 2 * 3600, 100e3], [NOW - 60, 400e3]], 400e3, NOW) == 300e3)
ok("readings older than 4h are dropped (except the one before)",
   xb.new_money([[NOW - 9 * 3600, 1e6], [NOW - 5 * 3600, 100e3], [NOW - 2 * 3600, 100e3]], 150e3, NOW) == 50e3)
win = {}
xb.roll_window(win, [{"key": "pmus|x|long", "total_depth": 1000.0}], NOW)
xb.roll_window(win, [{"key": "pmus|x|long", "total_depth": 2000.0}], NOW + 600)
ok("window appends each run", win["pmus|x|long"] == [[round(NOW), 1000], [round(NOW + 600), 2000]])
xb.roll_window(win, [], NOW + 7 * 3600)
ok("a side gone 6 hours is pruned", "pmus|x|long" not in win)
unk = xb.summarize([dict(row("kalshi", T_K, "total", "UNDER", 44.5, 80e3, 0.5)), dict(row("novig", T_K, "total", "UNDER", 44.5, 0, 0.5), new=None)], NOW)
ok("a book with no history is named, its money not counted", len(unk) == 1 and unk[0]["no_history"] == ["novig"] and unk[0]["total"] == 80000)

# first-crossing log: kept once, never moved
log = {}
n1 = xb.update_log(log, items, "2026-12-19T18:00:00Z")
k = xb.key_of(b)
ok("first crossing logged", n1 >= 1 and log[k]["first_utc"] == "2026-12-19T18:00:00Z" and log[k]["net"] == 224000)
b2 = dict(b, net=999999)
n2 = xb.update_log(log, [b2], "2026-12-19T19:00:00Z")
ok("a later read never moves the first crossing", n2 == 0 and log[k]["first_utc"] == "2026-12-19T18:00:00Z" and log[k]["net"] == 224000)
ok("below-trigger rows are not logged", all(v["net"] >= xb.TRIGGER[v["league"]] for v in log.values()))
vlog = {"_v": xb.LOG_V}
xb.update_log(vlog, items, "2026-12-19T18:00:00Z")
ok("the version header survives pruning", vlog.get("_v") == xb.LOG_V)

# board card: renders the doc, marks stale, never raises
now = datetime(2026, 12, 19, 18, 10, tzinfo=timezone.utc)
doc = {"as_of": "2026-12-19T18:05:00Z", "books": ["kalshi", "novig", "polymarket_us"], "trigger": xb.TRIGGER, "items": items}
html_ = bb.xbook_card(now, doc)
ok("card titled info only", "Money across books (info only)" in html_)
ok("card lists Polymarket US", "Polymarket US" in html_)
ok("card shows Bills net $224k", "224" in html_)
ok("card says NEW money", "New</b> resting money" in html_)
ok("fresh doc not marked stale", "STALE" not in html_)
ok("an old doc is marked stale", "STALE" in bb.xbook_card(datetime(2026, 12, 19, 19, 30, tzinfo=timezone.utc), doc))
ok("missing doc -> 'not available', no raise", "Not available" in bb.xbook_card(now, {"broken": 1}) or "Could not render" in bb.xbook_card(now, {"broken": 1}))
ok("bad doc never raises", "Money across books" in bb.xbook_card(now, {"as_of": "garbage"}))

# the board merges the main doc (NFL/NCAAF/NBA/NHL) with the NCAAB doc from xbook-extra.yml
import registry as _reg
_orig = _reg.read_json
ncaab_item = dict(items[0], league="NCAAB", game="Duke @ UNC", net=999999)
_docs = {"xbook/xbook.json": doc, "xbook/xbook_extra.json": {"as_of": "2026-12-19T18:06:00Z", "books": ["kalshi", "prophetx"],
                                                             "trigger": {"NCAAB": 15e3}, "items": [ncaab_item]}}
_reg.read_json = lambda p, timeout=15: (_docs.get(p), None if p in _docs else "http 404")
merged = bb.xbook_card(now)
ok("board merges the NCAAB doc", "Duke @ UNC" in merged and "Polymarket US" in merged)
ok("... biggest net first across both docs", merged.index("Duke @ UNC") < merged.index("Buffalo"))
_docs.pop("xbook/xbook_extra.json")
ok("a missing NCAAB doc still renders the main one", "Duke" not in bb.xbook_card(now) and "Buffalo" in bb.xbook_card(now))
_reg.read_json = _orig

# Dec 20: big single orders (any age) and how many exchanges carry one
import liquidity_monitor as lm
ok("big_level picks the largest single level near the best bid", lm.big_level([(0.485, 1000), (0.48, 1_400_000), (0.40, 9e6)]) == [0.48, 672000.0])
ok("big_level ignores levels more than 5c off the best", lm.big_level([(0.50, 10), (0.40, 9e6)]) == [0.5, 5.0])
ok("big_level with stakes already in dollars (ProphetX)", lm.big_level([(0.5, 30000), (0.49, 50000)], dollars=True) == [0.49, 50000])
ok("big_level of nothing is None", lm.big_level([]) is None)
B = [dict(row("kalshi", T_K, "spread", 0, 3.5, 0, 0.49), big=[0.485, 688e3]),     # Jaguars? here Bears +3.5: Kalshi $688k
     dict(row("polymarket_us", T_P, "spread", 0, 3.5, 0, 0.49), big=[0.485, 120e3]),
     dict(row("novig", T_N, "spread", 1, 3.5, 0, 0.50), big=[0.48, 20e3]),          # under the NFL $25k minimum
     dict(row("novig", T_N, "spread", 0, -3.5, 0, 0.51), big=[0.50, 60e3])]         # Bills -3.5: the other side
bo = xb.big_orders(B, NOW)
top = bo[0]
ok("Bears +3.5 big orders on 2 exchanges (Novig $20k under the minimum)", top["exchanges"] == 2 and set(top["books"]) == {"kalshi", "polymarket_us"})
ok("... summed $808k", top["usd"] == 808000)
ok("... other side's big orders shown ($60k)", top["other_side_usd"] == 60000)
ok("multi-exchange sides listed first", bo[0]["exchanges"] >= bo[-1]["exchanges"])
bdoc = dict(doc, big=bo, big_min=xb.BIG)
bh = bb.xbook_card(now, bdoc)
ok("card has the big-orders table", "Big orders sitting (any age)" in bh and "2 exchanges" in bh)
ok("card shows the other side", "other side also" in bh)

print(f"{P} passed, {F} failed")
sys.exit(1 if F else 0)
