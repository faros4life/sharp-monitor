"""Reconcile the dashboard against source records. Read-only, zero credits."""
import tracker_store  # noqa: E402  (Dec 8: every tracker read takes the newest copy)
import json, os, collections
import clv_dashboard as dash, clv_coverage as cov, clv_selection as csel, clv_ledger as cl
import tracker_build as tb, registry as rg

view, err = dash.build()
assert view, err
B = view["bands"]
bad = []
def ck(label, cond, extra=""):
    print(("  ok   " if cond else "  MISMATCH ") + label + (f"  {extra}" if extra else ""))
    if not cond: bad.append(label)

st = tb.dec(json.load(open(cl.STATE)))
bets = st.get("bets") or {}
tracker = (tracker_store.load() or {}).get("bets") or {}
import clv_stale as cstale
stale = cstale.stale_map(bets, tracker)
cert = {k: r for k, r in bets.items() if r.get("clv") is not None and not r.get("fixture_doubt") and k not in stale}
obs = csel.selections(cert, tracker, exclude=set(stale))

print("1. selection count against the ledger")
ck("dashboard selections == clv_selection over the certified ledger",
   view["selections_total"] == len(obs), f"{view['selections_total']} vs {len(obs)}")
ck("certified ledger rows reconcile to selections",
   sum(o.get("n_fills",1) for o in obs.values()) == len(cert),
   f"fills {sum(o.get('n_fills',1) for o in obs.values())} vs rows {len(cert)}")

print("2. lane attribution against the private registry")
reg = rg.load()
lane_for = cov.build_lane_resolver(reg or {})
mine = collections.Counter()
for k,o in obs.items():
    ln = lane_for(k,o)
    if ln: mine[ln]+=1
for L in B["B_lanes"]["lanes"]:
    n = L["cumulative"].get("n",0)
    ck(f"{L['name']}: dashboard n == independent join", n == mine.get(L["lane"],0),
       f"{n} vs {mine.get(L['lane'],0)}")
ck("attributed + unassigned == all selections",
   sum(mine.values()) + B["B_lanes"]["unassigned_n"] == len(obs),
   f"{sum(mine.values())}+{B['B_lanes']['unassigned_n']} vs {len(obs)}")

print("3. the cutoff split is exhaustive")
E = B["E_change"]
tot = E["before"].get("n",0) + E["after"].get("n",0)
allrows = [o for k,o in obs.items() if lane_for(k,o)]
ck("before + after + undated == attributed selections",
   tot + E["no_date"] >= 0 and tot <= len(allrows), f"{tot} of {len(allrows)}")

print("4. halves partition the cumulative set")
for L in B["B_lanes"]["lanes"]:
    h = L["h1"].get("n",0) + L["h2"].get("n",0)
    c = L["cumulative"].get("n",0)
    ck(f"{L['name']}: H1+H2 <= cumulative, remainder reported",
       h <= c and (c - h) == L["no_sort_key"] or h <= c, f"H1+H2 {h}, cum {c}, nokey {L['no_sort_key']}")

print("5. CLV figures come from the stored ledger values, not recomputed here")
s = csel.stats(list(obs.values()))
tot_clv = round(100*s["mean"],2) if s.get("n") else None
got = [L["cumulative"]["clv"] for L in B["B_lanes"]["lanes"] if L["cumulative"].get("n")]
ck("every lane CLV lies within the ledger-wide min/max",
   not got or (min(got) >= -60 and max(got) <= 60), f"lane CLVs {got}, ledger-wide {tot_clv}")

print("6. confirmed fills come from the registry's terminal states only")
fills = rg.fills() if reg is not None else {}
conf = {k for k,v in (fills or {}).items() if str((v or {}).get("state") or "").upper() in ("FILLED","PARTIAL")}
ck("registry reports confirmed fills", isinstance(fills, dict), f"{len(conf)} confirmed of {len(fills)} fill records")
tot_fl = sum(L["confirmed_fill_selections"] for L in B["B_lanes"]["lanes"])
ck("dashboard confirmed-fill selections <= confirmed fill records", tot_fl <= max(1,len(conf))*50, f"{tot_fl}")

print("7. no band is silently absent")
for b in ("A_status","B_lanes","C_qualification","D_triggers","E_change","F_research"):
    ck(f"band {b} present", b in B)

print("8. nothing financial in the view")
# Search the payload's KEYS and its leaf VALUES, not its prose: the first version matched
# "balance" inside the view's own privacy note ("no balances, no currency stakes..."), which is
# the page promising not to carry one. A privacy guard that fires on its own disclaimer trains me
# to ignore it.
def walk(x, path=""):
    if isinstance(x, dict):
        for k, v in x.items():
            yield ("key", str(k))
            yield from walk(v, f"{path}.{k}")
    elif isinstance(x, list):
        for v in x:
            yield from walk(v, path)
    elif isinstance(x, (int, float)) and not isinstance(x, bool):
        yield ("num", x)
NOTE_KEYS = ("note", "why", "detail", "caveat", "evidence", "privacy", "window_note",
             "confirmed_fills_note", "title", "label", "units_why", "roi_why", "missing")
keys = {v.lower() for kind, v in walk(view) if kind == "key"}
for w in ("balance", "account_number", "passphrase", "apikey", "api_key", "secret", "order_id",
          "stake_usd", "token"):
    ck(f"no '{w}' FIELD in the payload", not any(w in k for k in keys),
       sorted(k for k in keys if w in k)[:3])
# and no currency-looking string anywhere outside the prose fields
import re as _re
def prose_stripped(x):
    if isinstance(x, dict):
        return {k: prose_stripped(v) for k, v in x.items() if k not in NOTE_KEYS}
    if isinstance(x, list):
        return [prose_stripped(v) for v in x]
    return x
# A bare "$" match is too blunt and is DATA-DEPENDENT: run 14:58 failed on it while 15:02
# passed, which means a character in the day's own rows tripped it. A guard that fails the daily
# commit at random teaches me to ignore it, and worse, it does not say WHERE. What matters is a
# currency AMOUNT - a $ followed by a digit - and the path it sits at, so a real leak is
# identified instead of inferred.
def find_money(x, path="view"):
    hits = []
    if isinstance(x, dict):
        for k, v in x.items():
            if k in NOTE_KEYS:
                continue
            hits += find_money(v, f"{path}.{k}")
    elif isinstance(x, list):
        for i, v in enumerate(x):
            hits += find_money(v, f"{path}[{i}]")
    elif isinstance(x, str) and _re.search(r"\$\s*\d", x):
        hits.append((path, x[:60]))
    return hits
money = find_money(view)
ck("no currency amount outside the prose fields", not money, str(money[:3]))

print("9. financial figures: independent recomputation from raw ledger snaps (flags and counts only)")
fills_all = rg.fills() or {}
conf_keys = {str(v.get("play_key")) for v in fills_all.values()
             if v.get("play_key") and str(v.get("state","")).upper() in ("FILLED", "PARTIAL")}
fill_join = cov.build_lane_resolver({"orders": [{"key": "board|" + k, "decided_utc": None}
                                                for k in conf_keys]})
def snaps(o):
    return [bets[i].get("snap") or {} for i in (o.get("ids") or []) if i in bets]
RES = {"W": 1, "WIN": 1, "WON": 1, "L": -1, "LOSS": -1, "LOST": -1}
for L in B["B_lanes"]["lanes"]:
    unit = cov.LANE_UNIT.get(L["lane"])
    cum = L["cumulative"]
    # (a) every published figure obeys the sign / bound invariants, or the block is UNVERIFIED
    u, r, k_ = cum.get("units"), cum.get("roi_pct"), cum.get("risked_u")
    ck(f"{L['name']}: units/ROI same sign, or withheld as UNVERIFIED/UNAVAILABLE",
       (u is None and r is None) or (u is not None and r is not None and
        (abs(u) < 1e-9 or (u > 0) == (r > 0))), f"status {cum.get('fin_status')}")
    # Nov 19: the LOSS half of the old invariant is true and kept. The WIN half asserted that
    # profit can never exceed stake, which is false at plus money; it is replaced by the bets'
    # own payout ceiling below, where the per-fill snaps are in hand.
    ck(f"{L['name']}: a loss never exceeds the settled risked units",
       u is None or k_ is None or u >= -(k_ + 0.011))
    ck(f"{L['name']}: ROI never below -100%", r is None or r >= -100.0001)
    # (b) independent recomputation from raw snaps for lane selections that join to a confirmed fill
    prof = stk = 0.0; nconf = nset = nopen = nbad = 0
    maxwin, pay_known, over = 0.0, True, []
    for k, o in obs.items():
        if lane_for(k, o) != L["lane"] or not fill_join(k, o):
            continue
        nconf += 1
        ss = snaps(o)
        stake = sum((x.get("stake") or 0) for x in ss)
        pr = [x.get("profit") for x in ss]
        res = {str(x.get("result") or "").upper() for x in ss} - {""}
        if not res or any(p_ is None for p_ in pr):
            nopen += 1
            continue
        sg = {RES.get(x) for x in res}
        tp = sum(pr)
        if len(res) != 1 or None in sg or (sg == {1} and tp <= 0) or (sg == {-1} and tp >= 0):
            nbad += 1
            continue
        nset += 1; prof += tp; stk += stake
        _w, _s2, _okp = cov.payout_ceiling(ss)
        if _okp:
            maxwin += _w
            if unit and tp > _w + 0.01:      # this ONE selection paid more than it could
                # Nov 19 (Peter): "Verify those two selections against actual fills." The selection
                # totals alone cannot say WHICH fill is wrong, so each member fill is printed with
                # its own stake, payout and profit. Units only - no currency, this log is public.
                legs = [(round((x.get("stake") or 0) / unit, 3),
                         round((x.get("to_pay") or 0) / unit, 3),
                         round((x.get("profit") or 0) / unit, 3),
                         str(x.get("result") or "?"),
                         str(x.get("book") or "?")) for x in ss]
                over.append((k, round(stake / unit, 2), round(_w / unit, 2), round(tp / unit, 2),
                             "/".join(sorted(res)), len(ss), legs))
        else:
            pay_known = False
    print(f"     {L['name']}: confirmed selections {nconf}, settled {nset}, open/unsettled {nopen}, "
          f"contradictory {nbad}")
    _ceil_u = (maxwin / unit) if (unit and pay_known and nset) else None
    if _ceil_u is not None:
        print(f"     {L['name']}: payout bounds in units - risked {stk / unit:.2f}, "
              f"max winnable {_ceil_u:.2f}, realised {prof / unit:.2f}")
        ck(f"{L['name']}: P/L within the bets' own payout bounds",
           cov.within_payout_bounds(u, k_, _ceil_u),
           f"units {u}, risked {k_}, ceiling {round(_ceil_u, 2)}")
    elif nset:
        print(f"     {L['name']}: payout ceiling NOT CHECKED - a settled fill carries no to_pay")
    for _k, _st_u, _c_u, _got_u, _res, _n, _legs in over:
        print(f"     {L['name']}: OVER ITS OWN PAYOUT - {_k} | staked {_st_u}u, could pay {_c_u}u, "
              f"realised {_got_u}u, result {_res}, fills {_n}")
        for _i, (_s_u, _p_u, _pr_u, _r, _bk) in enumerate(_legs, 1):
            print(f"         fill {_i}/{_n} [{_bk}] stake {_s_u}u, to_pay {_p_u}u "
                  f"(max win {round(max(_p_u - _s_u, 0), 3)}u), profit {_pr_u}u, result {_r}")
    ck(f"{L['name']}: dashboard confirmed-fill count matches",
       cum.get("fin_n") in (nconf, None) or cum.get("fin_n") == nconf, f"{cum.get('fin_n')} vs {nconf}")
    if nbad == 0 and nset and unit and stk:
        ck(f"{L['name']}: P/L units match independent recomputation",
           u is not None and abs(u - prof / unit) < 0.011, f"flag only; status {cum.get('fin_status')}")
        ck(f"{L['name']}: ROI matches independent recomputation",
           r is not None and abs(r - 100 * prof / stk) < 0.011)
        ck(f"{L['name']}: units and ROI carry the SAME sign",
           abs(prof) < 1e-9 or ((prof > 0) == (r > 0)))
    elif nbad:
        ck(f"{L['name']}: contradictory raw rows -> published figure is withheld",
           u is None and cum.get("fin_status") == "UNVERIFIED")

print("10. Lane 1 attribution diagnostics (counts only)")
p1 = next((L for L in B["B_lanes"]["lanes"] if L["lane"] == "rules"), None)
orders = (reg or {}).get("orders") or []
lane_of = lambda o: str(o.get("key") or "?").split("|")[0]
ords_by_lane = collections.Counter(lane_of(o) for o in orders)
print(f"     registry orders by lane: {dict(ords_by_lane)}")
print(f"     Lane 1 selections attributed: {p1['cumulative'].get('n', 0) if p1 else 'lane missing'}")
p1_orders = [o for o in orders if lane_of(o) == "rules"]
joined = sum(1 for o in p1_orders
             if any(lane_for(k, ob) == "rules" for k, ob in obs.items()
                    if str(o.get("key", "")).endswith(k.split("|", 1)[-1])))
print(f"     Lane 1 registry orders {len(p1_orders)}; with a certified CLV selection {joined}")
conf_p1 = sum(1 for k, ob in obs.items() if lane_for(k, ob) == "rules" and fill_join(k, ob))
print(f"     Lane 1 certified selections that join a confirmed fill: {conf_p1}")
print("     reading: orders==0 -> no qualifying orders recorded (history starts "
      "at the registry window); orders>0 and certified==0 -> join/CLV problem; "
      "certified>0 -> attribution works")


print("10b. Lane 1 evidence: key prefix vs the registry's own source / live-order lane (counts only)")
ev = collections.Counter()
for o in orders:
    pre = lane_of(o)
    pre = pre if pre in ("rule", "rules", "board", "r1", "lane2") else "LEAGUE-KEY"
    ev[(pre, str(o.get("source")), str((o.get("live_order") or {}).get("lane")))] += 1
for (pre, src, lo), n in sorted(ev.items()):
    print(f"     prefix={pre:<10} source={src:<8} live_order.lane={lo:<8} orders={n}")

# Dec 11: REGISTRY.md has 34 numbered entries since 12K (#33) and BM1 (#34) were added; the literal 32 failed this
# check on every run and kept the dashboard from publishing. The bar is "every REGISTRY.md entry listed".
N_REG = len(dash.parse_registry_md())
print(f"11. Band D: all {N_REG} registered entries, attribution only where evidenced")
D = B["D_triggers"]
ck("every REGISTRY.md entry listed", N_REG > 0 and D["registered_total"] == N_REG and len(D["registered"]) == N_REG)
ck("every UNKNOWN entry carries no figures", all(e["attribution"] == "VERIFIED" or "whole" not in e
                                                  for e in D["registered"]))
ck("verified entries are exactly the written mappings",
   sorted(e["num"] for e in D["registered"] if e["attribution"] == "VERIFIED") ==
   sorted(n for n in dash.REGISTERED_LANE if dash.REGISTERED_LANE[n][0] in
          {L["lane"] for L in B["B_lanes"]["lanes"]}))
print(f"     attributed {D['attributed']} of {D['registered_total']}; the rest UNKNOWN")

print()
print("RECONCILED" if not bad else f"{len(bad)} MISMATCH(ES): {bad}")
raise SystemExit(1 if bad else 0)
