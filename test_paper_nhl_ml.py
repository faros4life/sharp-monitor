"""Dec 15 paper lane: NHL ML ordinary money. Rule pins + 'paper only' guard."""
import paper_nhl_ml as P
fails = 0
def ok(n, c):
    global fails
    print(("  PASS " if c else "  FAIL ") + n); fails += (not c)
def row(i, depth, price, res="W", lg="NHL"):
    return {"league": lg, "market": "moneyline", "price_american": price, "result": res, "side": "1", "teams": [f"A{i}", f"B{i}"],
            "alerted_utc": f"2026-12-{1 + i // 24:02d}T{i % 24:02d}:00:00Z", "start_utc": f"2026-12-{2 + i // 24:02d}T{i % 24:02d}:00:00Z",
            "depth_by_book": {"kalshi": {"this_side": depth}}}
import executor as ex
ex_depth = ex.k12_book_depth
ex.k12_book_depth = lambda x, b: float(((x.get("depth_by_book") or {}).get(b) or {}).get("this_side") or 0)
hist = [row(i, 1000 + 100 * i, 120) for i in range(24)]
ps = P.plays(hist)
ok("needs 20 earlier prints before any play", all(hist.index(x) >= 20 for x in ps))
ok("rising money is always top third -> no plays", ps == [])
small = hist + [row(30, 500, 120), row(31, 500, -170), row(32, 500, -150), row(33, 500, 130, lg="NBA")]
ps = P.plays(small)
ok("ordinary money, dog: played", any(x["teams"] == ["A30", "B30"] for x in ps))
ok("favourite shorter than -150: never played", not any(x["teams"] == ["A31", "B31"] for x in ps))
ok("-150 exactly: played", any(x["teams"] == ["A32", "B32"] for x in ps))
ok("other leagues ignored", not any(x["teams"] == ["A33", "B33"] for x in ps))
src = open("paper_nhl_ml.py").read()
ok("paper only: no order, push or Telegram call", not any(w in src for w in ("place_", "tg(", "notify(", "send(", "requests.post")))
ex.k12_book_depth = ex_depth
print(f"{7 - fails} passed, {fails} failed")
raise SystemExit(1 if fails else 0)
