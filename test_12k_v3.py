"""Dec 14 (Peter: "Do it") - 12K v3: NFL first print must have at least one exchange in its own top third (past only);
NFL resting bids at exactly Pinnacle fair."""
import sys
import executor as ex
fails = 0
def ok(n, c):
    global fails
    print(("PASS  " if c else "FAIL  ") + n); fails += (not c)
def row(k, n, p):
    return {"league": "NFL", "depth_by_book": {"kalshi": {"this_side": k}, "novig": {"this_side": n}, "prophetx": {"this_side": p}}}
prior = [row(2_000_000 + i * 100_000, 40_000 + i * 5_000, 30_000 + i * 1_000) for i in range(12)]
print("depth read:", ex.k12_book_depth(prior[0], "kalshi"))
ok("v3 on by default", ex.K12_V3 is True)
ok("NFL bid back at exactly fair", ex.K12_V2_NFL_BID_CENTS == 0)
big_n = row(2_000_000, 200_000, 30_000)          # Novig far above its past
ok("one exchange in its top third qualifies", ex.k12_v3_ranks(big_n, prior)[0] is True)
small = row(2_000_000, 40_000, 30_000)           # bottom of every book
r = ex.k12_v3_ranks(small, prior)
ok("no exchange in its top third does NOT qualify", r[0] is False and "top third" in r[1])
ok("too little history fails closed", ex.k12_v3_ranks(big_n, prior[:5])[0] is False)
ok("ranks are reported per book", set(ex.k12_v3_ranks(big_n, prior)[2]) == {"kalshi", "novig", "prophetx"})
src = open("executor.py").read()
ok("v3 applies to NFL only (NHL path untouched)", 'K12_V3 and str(x.get("league") or "").strip().upper() == "NFL"' in src)
ok("ranked against EARLIER first prints only", 'prior = [t for t in taken if str(t.get("league")' in src
   and src.index("prior = [t for t in taken") < src.index("taken.append(x)\n            ranks3"))
# Dec 14 (Peter: "Make sure telegram is up to date also"): the alerts say v3, and which book's money qualified
_r = {"play": {"source": "12k", "k12_v2": True, "k12_v3": True, "k12_tier": 1, "league": "NFL", "game": "A @ B"}}
ok("Telegram tag reads 12K v3 NFL", ex.lane_tag(_r).startswith("[12K v3 NFL T1]"))
_r2 = {"play": {"source": "12k", "k12_v2": True, "k12_tier": 1, "league": "NHL", "game": "Bruins @ Rangers"}}
ok("NHL tag still reads 12K v2 NHL", ex.lane_tag(_r2).startswith("[12K v2 NHL]"))
ok("v3 label names the top-third book", ex.k12_v3_label({"kalshi": 0.79, "novig": 0.4}) == "Kalshi top 21%")
print(f"{11 - fails} passed, {fails} failed"); sys.exit(1 if fails else 0)
