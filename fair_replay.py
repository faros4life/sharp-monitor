#!/usr/bin/env python3
"""
FAIR-VALUE STALENESS REPLAY (Dec 2, 2026; Peter "Go"; Muse registration + Amendments 1 and 2, all registered before build).
For every finished game since REPLAY_FROM in every cached league, replays each venue's price for each side against
Pinnacle's no-vig fair AT THE VENUE'S EXACT LINE (Pinnacle's own two-sided market at that number = "observed"; otherwise
Pinnacle's main line walked with half_point_value = "walk"; neither = "none", not graded). No line-move condition.

edge_fair = Pinnacle fair probability - venue's implied probability AFTER the venue's fee (the gettable price), in points.
Amendments 3-4: whole-percent bands (<-3 ... >+3) and cumulative cuts (edge >= T, T = -3..+3) DECIDE; the half-percent
ladder is tabulated for shape only, never with a verdict. Same game + market + side + venue counts ONCE (across all its
lines): a BAND row puts the side in the band of the largest edge it showed before start, entered at the first print that
reached the band's floor (the lowest band enters at the first print); a CUT row enters at the first print with edge >= T. Graded flat 1.00u at that after-fee price (ESPN final). CLV = Pinnacle no-vig close fair at the
entry line x entry decimal - 1.

Amendment 1: validation gate first (replay vs known prints), lead split, market and price-sign splits, staleness duration,
lag-driven vs orphan (Pinnacle fair for the side rose >= 1 point in the 30 min before entry), CLV coverage per league/week.
Amendment 2: every venue in the shared history cache (Hard Rock, Novig, ProphetX, Kalshi, Polymarket US), venue as the
primary split, never blended. Exchange size recorded where the history carries a limit; thin = limit under THIN.

Free calls only: the shared history cache (hist_cache.get_hist; misses are fetched with free /historical-odds) and the
fixture lists other jobs already hold. No /fixtures or /markets call is made. Measurement only; nothing touches a bet.
Private email with a CSV attachment (units only, no stakes); the log prints counts only.
"""
import bisect
import csv
import io
import json
import os
import smtplib
import statistics as S
from datetime import datetime, timedelta, timezone
from email.mime.base import MIMEBase
from email.mime.multipart import MIMEMultipart
from email.mime.text import MIMEText
from email import encoders

import clv_ledger as cl
import hist_cache as hc
import sharp_monitor as sm
import tracker_build as tb

ET = tb.ET
FROM = datetime.fromisoformat(os.environ.get("REPLAY_FROM", "") or "2026-10-20").replace(tzinfo=timezone.utc)
LEAGUES = ("NBA", "NFL", "NCAAF", "NHL", "NCAAB")
SID = {"NBA": 11, "NCAAB": 11, "NFL": 14, "NCAAF": 14, "NHL": 15}
VENUES = {"hardrockbet": "hardrockbet", "novig.us": "novig", "prophetx": "prophetx", "kalshi": "kalshi",
          "polymarket.us": "polymarket_us"}            # cache name -> sharp_monitor fee key
MAX_GAMES = int(os.environ.get("REPLAY_MAX", "") or "100000")
BUDGET_MIN = float(os.environ.get("REPLAY_BUDGET_MIN", "") or "300")
THIN = float(os.environ.get("REPLAY_THIN", "") or "100")
# Amendment 4 (Peter): WHOLE percents decide (bands and cumulative cuts); the half-percent ladder of Amendment 3 is
# computed and tabulated for shape only - no verdict is ever printed on a half-percent cell.
def _bands(step):
    edges = [-3 + step * i for i in range(int(6 / step) + 1)]
    return ([(-1e9, -3, "<-3%")] + [(a, b, f"{a:+g} to {b:+g}%") for a, b in zip(edges, edges[1:])]
            + [(3, 1e9, ">+3%")])
BANDS1, BANDS05 = _bands(1.0), _bands(0.5)
CUTS05 = [-3 + 0.5 * i for i in range(13)]
LEADS = [(0, 60, "<1h"), (60, 240, "1-4h"), (240, 720, "4-12h"), (720, 1e9, "12h+")]
LAG_WIN, LAG_MIN = timedelta(minutes=30), 1.0
VALID_TOL_C = 3      # cents
VALID_WIN = timedelta(minutes=3)
VALID_PASS = 0.80


def lead_band(m):
    return next(b[2] for b in LEADS if b[0] <= m < b[1])


def series(outcome):
    out = []
    for t in (outcome.get("players") or {}).get("0") or []:
        ct, pr = tb.tparse(t.get("createdAt")), tb.num(t.get("price"))
        if ct and pr and pr > 1:
            if ct.tzinfo is None:
                ct = ct.replace(tzinfo=timezone.utc)
            out.append((ct, pr, tb.num(t.get("limit"))))
    out.sort(key=lambda x: x[0])
    return out


class Ser:
    def __init__(self, s):
        self.s, self.t = s, [x[0] for x in s]

    def at(self, when):
        i = bisect.bisect_right(self.t, when) - 1
        return self.s[i] if i >= 0 else None


def dec_after_fee(dec, venue, lg):
    am = cl.dec_to_am(dec)
    n = sm.net(am, VENUES[venue], lg)
    return cl.am_to_dec(n)


def fixtures():
    fx = {}
    for path in ("oddspapi/fixtures.json", "oddspapi/fixtures_ncaab.json", "oddspapi/fixtures_recovered.json",
                 "oddspapi/fixtures_nfl_backfill.json"):
        try:
            d = json.load(open(path))
            fx.update({k: v for k, v in (d.get("fixtures") or d).items() if isinstance(v, dict)})
        except Exception:
            pass
    for path in (cl.STATE, "exlag/state.enc", "slowhr/state.enc"):
        try:
            d = tb.dec(json.load(open(path)))
            for k, v in (d.get("fixtures") or {}).items():
                fx.setdefault(k, v)
            for k, v in (d.get("fx") or {}).items():
                fx.setdefault(k, v)
        except Exception:
            pass
    return fx


def game_rows(fid, f, lg, h, mkmap, start):
    pin = cl.book_markets(h, "pinnacle")
    if not pin:
        return [], {}
    sid = SID[lg]
    by_type = {}
    for mid, (s, typ, hcap, outs) in mkmap.items():
        if s == sid:
            by_type.setdefault(typ, []).append((mid, hcap, outs))
    memo, main_memo, own_memo = {}, {}, {}
    pin_by = {}
    for mid, (s_, typ_, hcap_, outs_) in mkmap.items():
        if s_ == sid and mid in pin:
            pin_by.setdefault((typ_, round(hcap_, 2)), (mid, outs_))

    def ser(book, mid, oid):
        k = (id(book), mid, oid)
        if k not in memo:
            memo[k] = Ser(series(((book.get(mid) or {}).get("outcomes") or {}).get(oid) or {}))
        return memo[k]

    def two(mid, outs, typ, when):
        names = {v: k for k, v in outs.items()}
        a, b = (names.get("Over"), names.get("Under")) if typ == "totals" else (names.get("1"), names.get("2"))
        if mid not in pin or not a or not b:
            return None
        pa, pb = ser(pin, mid, a).at(when), ser(pin, mid, b).at(when)
        if not pa or not pb or when - min(pa[0], pb[0]) > timedelta(hours=24):
            return None
        return pa, pb

    def p1(pa, pb):
        ia, ib = 1 / pa[1], 1 / pb[1]
        return ia / (ia + ib)

    def fair(side, typ, line, when):
        """(probability, basis) for a side at a number: own Pinnacle market, else the main line walked."""
        own = pin_by.get((typ, 0.0 if typ == "moneyline" else round(line, 2)))
        if own:
            t = two(own[0], own[1], typ, when)
            if t:
                p = p1(*t)
                return (p if side in ("Over", "1") else 1 - p), "observed"
        if typ == "moneyline" or (typ == "spreads" and lg == "NHL"):
            return None, "none"
        mk_ = (typ, when)
        if mk_ not in main_memo:
            best = None
            for mid, hcap, outs in by_type.get(typ, []):
                if mid not in pin:
                    continue
                t = two(mid, outs, typ, when)
                if t:
                    key = (t[0][2] or 0, -abs(1 / t[0][1] - 1 / t[1][1]))
                    if best is None or key > best[0]:
                        best = (key, hcap, t)
            main_memo[mk_] = best
        best = main_memo[mk_]
        if not best:
            return None, "none"
        _, ml, t = best
        p = p1(*t)
        p = p if side in ("Over", "1") else 1 - p
        if typ == "totals":
            v = sm.half_point_value(lg, "tot", ml, line, ml)
            better = (line < ml) if side == "Over" else (line > ml)
        else:
            mine, want = (ml, line) if side == "1" else (-ml, -line)
            v = sm.half_point_value(lg, "spr", mine, want, mine)
            better = want > mine
        return min(max(p + (v if better else -v), .01), .99), "walk"

    _pt = sorted({x[0] for m in pin.values() for o in (m.get("outcomes") or {}).values()
                  for x in series(o) if x[0] < start})
    pin_times, _last = [], None
    for _t in _pt:   # one evaluation per 2 minutes of Pinnacle movement is enough for a staleness read
        if _last is None or _t - _last >= timedelta(minutes=2):
            pin_times.append(_t)
            _last = _t
    out, prints = [], {}
    for venue in VENUES:
        vb = cl.book_markets(h, venue)
        vd = VDIAG.setdefault(venue, {"games": 0, "with_markets": 0, "mapped_markets": 0, "outcomes_with_ticks": 0})
        vd["games"] += 1
        if not vb:
            continue
        vd["with_markets"] += 1
        vd["mapped_markets"] += sum(1 for mid, (s, *_r) in mkmap.items() if s == sid and mid in vb)
        vd["outcomes_with_ticks"] += sum(1 for mid, (s, _t, _h, outs) in mkmap.items() if s == sid and mid in vb
                                         for oid in outs if series(((vb.get(mid) or {}).get("outcomes") or {}).get(oid) or {}))
        sides = {}      # (market, side) -> {mid: [pts]} ; same game + market + side + venue counts once
        for mid, (s, typ, hcap, outs) in mkmap.items():
            if s != sid or mid not in vb:
                continue
            for oid, side in outs.items():
                if side not in ("1", "2", "Over", "Under"):
                    continue
                vs = ser(vb, mid, oid)
                if not vs.s:
                    continue
                # spreads: the market's handicap is side 1's number; side 2 holds the negation
                fline = None if typ == "moneyline" else (hcap if (typ == "totals" or side == "1") else -hcap)
                prints.setdefault((venue, typ, side, fline), []).extend((x[0], x[1]) for x in vs.s if x[0] < start)
                lo = vs.s[0][0]
                times = sorted({x[0] for x in vs.s if x[0] < start} | set(pin_times[bisect.bisect_left(pin_times, lo):]))
                pts = []
                for t in times:
                    v = vs.at(t)
                    if not v or t - v[0] > timedelta(hours=24):
                        continue
                    fp, basis = fair(side, typ, hcap, t)
                    if fp is None:
                        continue
                    d = dec_after_fee(v[1], venue, lg)
                    pts.append((t, 100 * (fp - 1 / d), d, v[2], basis, fp, hcap, fline))
                if pts:
                    sides.setdefault((typ, side), {})[mid] = pts
        for (typ, side), by_mid in sides.items():
            allp = sorted((p for ps in by_mid.values() for p in ps), key=lambda p: p[0])
            emax = max(p[1] for p in allp)
            mid_of = {id(p): m for m, ps in by_mid.items() for p in ps}

            def entry_row(view, label, floor, first=False):
                e = allp[0] if first else next((p for p in allp if p[1] >= floor), None)
                if e is None:
                    return None
                t0, e0, d0, lim0, basis0, f0, hcap0, fline0 = e
                own = by_mid[mid_of[id(e)]]
                dur_end = start
                for p in own:
                    if p[0] > t0 and not first and p[1] < floor:
                        dur_end = p[0]
                        break
                prev = fair(side, typ, hcap0, t0 - LAG_WIN)[0]
                cf = fair(side, typ, hcap0, start - timedelta(minutes=1))[0]
                return {"view": view, "cell": label, "fixture": fid, "league": lg, "venue": venue,
                        "n1": f.get("n1"), "n2": f.get("n2"), "start_utc": cl.iso(start), "market": typ, "side": side,
                        "line": fline0, "entry_utc": cl.iso(t0), "entry_dec_after_fee": round(d0, 4),
                        "entry_am_after_fee": round(cl.dec_to_am(d0)), "edge_entry_pts": round(e0, 2),
                        "edge_max_pts": round(emax, 2), "fair_basis": basis0,
                        "lead_min": round((start - t0).total_seconds() / 60),
                        "dur_min": round((dur_end - t0).total_seconds() / 60),
                        "lag_driven": None if prev is None else (100 * (f0 - prev) >= LAG_MIN), "limit": lim0,
                        "close_fair": None if cf is None else round(cf, 4),
                        "clv_pct": None if cf is None else round(100 * (cf * d0 - 1), 2)}
            for grid, bands in (("band1", BANDS1), ("band05", BANDS05)):
                lo_, hi_, name = next(b for b in bands if b[0] <= emax < b[1])
                r = entry_row(grid, name, lo_, first=(lo_ < -1e8))
                if r:
                    out.append(r)
            for T in CUTS05:
                if emax >= T:
                    r = entry_row("cut1" if T == int(T) else "cut05", f">={T:+g}%", T)
                    if r:
                        out.append(r)
    return out, prints


_SETTLED = {}


def settle(r):
    k = (r["fixture"], r["market"], r["side"], r["line"])
    if k not in _SETTLED:
        _SETTLED[k] = _settle(r)
    return _SETTLED[k]


def _settle(r):
    """W/L/P from ESPN at the entry line; tries both name orders (OddsPapi participant order is not away/home)."""
    side_team = {"1": r["n1"], "2": r["n2"]}.get(r["side"], r["side"])
    kind = {"spreads": "spr", "totals": "tot", "moneyline": "ml"}[r["market"]]
    for away, home in ((r["n2"], r["n1"]), (r["n1"], r["n2"])):
        e = {"game": f"{away} @ {home}", "sport": r["league"], "start": r["start_utc"], "kind": kind,
             "side": side_team, "pt": r["line"] if r["line"] is not None else 0}
        try:
            g = sm.find_game(e)
        except Exception:
            g = None
        if g:
            s = sm.settle(e, g)
            return s[0] if s else None
    return None


def units(r):
    res = r.get("result")
    return None if res is None else (-1.0 if res == "L" else 0.0 if res == "P" else r["entry_dec_after_fee"] - 1)


def validate(prints, A):
    """Known prints = the monitor's own alert quotes (alerts.json; an independent feed). Only alerts on games this run
    REPLAYED are checked (an unreplayed game is not a mismatch). The replay's price for that venue, side and number is
    the last history tick at or before the alert time (+VALID_WIN for clock skew) - history ticks are price CHANGES, so
    the quote standing at a moment is the latest earlier tick, not one stamped near it. Match = within VALID_TOL_C cents.
    Returns {venue: {"matched", "checked", "no_line", "no_tick"}} - mismatch reasons kept apart, never one bucket."""
    key = {"hardrockbet": "hardrockbet", "hardrockbet_fl": "hardrockbet", "novig": "novig.us", "prophetx": "prophetx",
           "kalshi": "kalshi", "polymarket_us": "polymarket.us"}
    res = {}
    for a in A:
        v = key.get(a.get("book_key"))
        fid = a.get("_fixture")
        if not v or a.get("kind") not in ("spr", "tot") or fid not in prints:
            continue
        t = tb.tparse(a.get("alert_utc"))
        if not t:
            continue
        t = t if t.tzinfo else t.replace(tzinfo=timezone.utc)
        typ = "spreads" if a["kind"] == "spr" else "totals"
        bet = a.get("bet") or ""
        side = ("Over" if bet.startswith("Over") else "Under" if bet.startswith("Under") else None) if typ == "totals" else None
        r = res.setdefault(v, {"matched": 0, "checked": 0, "no_line": 0, "no_tick": 0})
        cand = []
        for (vv, ty, sd, ln), xs in prints[fid].items():
            if vv == v and ty == typ and (side is None or sd == side) and ln is not None \
                    and abs(ln - (a.get("point") if a.get("point") is not None else 1e9)) < 1e-9:
                cand.append(sorted(xs))
        if not cand:
            r["no_line"] += 1
            continue
        ok, any_tick = False, False
        for xs in cand:
            before = [x for x in xs if x[0] <= t + VALID_WIN]
            if not before:
                continue
            any_tick = True
            q = before[-1]
            if abs(sm_c(cl.dec_to_am(q[1])) - sm_c(a.get("price") or 0)) <= VALID_TOL_C:
                ok = True
        if not any_tick:
            r["no_tick"] += 1
            continue
        r["checked"] += 1
        r["matched"] += int(ok)
        if len(SAMPLES.setdefault(v, [])) < 10:
            best = min((xs for xs in cand if [x for x in xs if x[0] <= t + VALID_WIN]),
                       key=lambda xs: abs(sm_c(cl.dec_to_am([x for x in xs if x[0] <= t + VALID_WIN][-1][1])) - sm_c(a.get("price") or 0)))
            q = [x for x in best if x[0] <= t + VALID_WIN][-1]
            SAMPLES[v].append(f"{a.get('game')} | {bet[:30]} | monitor {a.get('price')} at {cl.iso(t)} | replay "
                              f"{round(cl.dec_to_am(q[1]))} ticked {cl.iso(q[0])} | {'MATCH' if ok else 'MISS'}")
    return res


SAMPLES = {}
# Dec 2 (Muse: ProphetX 0 rows in 21 replayed games while hcache-fill shows ProphetX history at the same rate as the
# other exchanges): per venue, where do its rows stop - no book data, no market in the map, or no ticks? Counts only.
VDIAG = {}


def sm_c(am):
    return am + 100 if am < 0 else am - 100


def stats(rows):
    u = [x for x in (units(r) for r in rows) if x is not None]
    c = [r["clv_pct"] for r in rows if r.get("clv_pct") is not None]
    if not rows:
        return None
    m = S.mean(u) if u else None
    se = (S.stdev(u) / len(u) ** .5) if len(u) > 1 else None
    return {"n": len(rows), "graded": len(u), "upp": m, "lo": None if se is None else m - 1.96 * se,
            "hi": None if se is None else m + 1.96 * se, "units": sum(u), "clv_n": len(c),
            "clv": S.mean(c) if c else None, "thin": sum(1 for r in rows if r.get("limit") is not None and r["limit"] < THIN)}


def fmt(name, s, decide=True):
    if not s:
        return f"  {name:<40} n 0"
    v = "shape only (half-percent)" if not decide else ("CANDIDATE" if s["graded"] >= 50 and s["upp"] is not None and s["upp"] > 0 and s["lo"] is not None and s["lo"] > -0.02
         and s["clv"] is not None and s["clv"] >= 0 else "UNPROVEN") if s["graded"] >= 30 else "data only (n<30)"
    u = "-" if s["upp"] is None else f"{s['upp']:+.3f}"
    ci = "" if s["lo"] is None else f" [{s['lo']:+.2f},{s['hi']:+.2f}]"
    cl_ = "-" if s["clv"] is None else f"{s['clv']:+.2f}%"
    return (f"  {name:<40} n {s['graded']:>4}/{s['n']:<4} u/play {u}{ci} total {s['units']:+.2f}u | CLV {cl_} "
            f"({s['clv_n']}/{s['n']}) | thin {s['thin']} | {v}")


def report(rows, valid, meta):
    L = ["FAIR-VALUE STALENESS REPLAY (registered Dec 2 + Amendments 1, 2) - paper measurement only",
         f"Era {FROM.date()} - now. {meta}", "",
         "VALIDATION GATE (replay price vs the monitor's own alert quotes, same venue/side/number, +-3 min, +-3 cents):"]
    bad = set()
    for v in VENUES:
        d = valid.get(v) or {}
        m, c = d.get("matched", 0), d.get("checked", 0)
        rate = (m / c) if c else None
        flag = "no comparable prints - UNVALIDATED" if not c else ("PASS" if rate >= VALID_PASS else "FAIL - NOT GRADED")
        if c and rate < VALID_PASS:
            bad.add(v)
        L.append(f"  {v:<14} {m}/{c} priced matches" + (f" ({100 * rate:.0f}%)" if c else "")
                 + f" | alert line absent from history {d.get('no_line', 0)} | no tick before alert {d.get('no_tick', 0)} -> {flag}")
    L.append("  Samples (first 10 checked per venue):")
    for v, xs in SAMPLES.items():
        for x in xs:
            L.append(f"    {v}: {x}")
    L += ["", "Pass bar per cell: n>=50 graded, units/play > 0 with 95% CI lower bound > -0.02, mean CLV >= 0. n<30 = data only.",
          "Columns: graded/rows, units per play [95% CI], total, CLV mean (rows with a close / rows), size-thin count, verdict.", ""]
    for v in VENUES:
        R = [r for r in rows if r["venue"] == v]
        L.append(f"=== {v} {'(VALIDATION FAILED - for the record only, NOT GRADED)' if v in bad else ''} ===")
        L.append(" DECISION GRID - whole-percent bands (side counted once, in the band of its largest edge):")
        for b in BANDS1:
            L.append(fmt(b[2], stats([r for r in R if r["view"] == "band1" and r["cell"] == b[2]])))
        L.append(" DECISION GRID - cumulative cuts (every side whose edge ever reached T, entered at that first print):")
        for T in CUTS05[::2]:
            L.append(fmt(f"edge >= {T:+g}%", stats([r for r in R if r["view"] == "cut1" and r["cell"] == f">={T:+g}%"])))
        for T in (0, 1, 2, 3):
            C = [r for r in R if r["view"] == "cut1" and r["cell"] == f">={T:+g}%"]
            if len(C) < 30:
                continue
            L.append(f"  -- splits for edge >= {T:+g}% --")
            for lg in LEAGUES:
                L.append(fmt(f"   {lg}", stats([r for r in C if r["league"] == lg])))
            for ld in LEADS:
                L.append(fmt(f"   lead {ld[2]}", stats([r for r in C if lead_band(r["lead_min"]) == ld[2]])))
            for mk in ("spreads", "totals", "moneyline"):
                L.append(fmt(f"   {mk}", stats([r for r in C if r["market"] == mk])))
            L.append(fmt("   minus price", stats([r for r in C if r["entry_am_after_fee"] < 0])))
            L.append(fmt("   plus price", stats([r for r in C if r["entry_am_after_fee"] > 0])))
            for lo, hi, nm in ((0, 5, "<5 min"), (5, 30, "5-30 min"), (30, 1e9, "30+ min")):
                L.append(fmt(f"   stayed {nm}", stats([r for r in C if lo <= r["dur_min"] < hi])))
            L.append(fmt("   lag-driven", stats([r for r in C if r["lag_driven"] is True])))
            L.append(fmt("   orphan", stats([r for r in C if r["lag_driven"] is False])))
            L.append(fmt("   fair observed (same line)", stats([r for r in C if r["fair_basis"] == "observed"])))
            L.append(fmt("   fair walked", stats([r for r in C if r["fair_basis"] == "walk"])))
        L.append(" RAW - half-percent ladder (shape only, no verdicts):")
        for b in BANDS05:
            L.append(fmt(b[2], stats([r for r in R if r["view"] == "band05" and r["cell"] == b[2]]), False))
        for T in CUTS05:
            vw = "cut1" if T == int(T) else "cut05"
            L.append(fmt(f"edge >= {T:+g}%", stats([r for r in R if r["view"] == vw and r["cell"] == f">={T:+g}%"]), False))
        L.append("")
    L += ["CLV COVERAGE (sides with a Pinnacle close at the entry line / sides), by league and ET week:"]
    one = [r for r in rows if r["view"] == "band1"]
    for lg in LEAGUES:
        R = [r for r in one if r["league"] == lg]
        if R:
            L.append(f"  {lg:<6} {sum(1 for r in R if r['clv_pct'] is not None)}/{len(R)}")
    wk = {}
    for r in one:
        d = tb.tparse(r["start_utc"]).astimezone(ET)
        k = (d - timedelta(days=d.weekday())).strftime("%Y-%m-%d")
        a, b = wk.get(k, (0, 0))
        wk[k] = (a + (r["clv_pct"] is not None), b + 1)
    for k in sorted(wk):
        L.append(f"  week of {k}: {wk[k][0]}/{wk[k][1]}")
    L += ["", "Notes: gettable price = the venue's history price for that side after its fee (Hard Rock none, Novig 0,",
          "ProphetX 2% of winnings, Kalshi / Polymarket US taker fee). OddsPapi history is one price per side, so for",
          "exchanges it is the listed offer; depth is the history's limit field where present. Retail books other than",
          "Hard Rock and Polymarket Global are not in the shared history cache and are not in this replay."]
    return "\n".join(L)


def send(subject, body, csv_text, fname):
    user, pw, to = os.environ["GMAIL_ADDRESS"], os.environ["GMAIL_APP_PASSWORD"], os.environ.get("EMAIL_TO") or os.environ["GMAIL_ADDRESS"]
    msg = MIMEMultipart()
    msg["Subject"], msg["From"], msg["To"] = subject, user, to
    msg.attach(MIMEText(body, "plain", "utf-8"))
    import gzip
    part = MIMEBase("application", "gzip")
    part.set_payload(gzip.compress(csv_text.encode()))
    encoders.encode_base64(part)
    part.add_header("Content-Disposition", f'attachment; filename="{fname}"')
    msg.attach(part)
    with smtplib.SMTP_SSL("smtp.gmail.com", 465, timeout=60) as s:
        s.login(user, pw)
        s.sendmail(user, [to], msg.as_string())


_MKMAP = None


def _thin_file(p_):
    """Thin one pre-thinning cache file in place; True if rewritten. Runs in a recycled child (see main)."""
    import gzip
    try:
        with gzip.open(p_, "rt") as fh:
            d_ = json.load(fh)
        if isinstance(d_, dict) and isinstance(d_.get("markets"), dict) and not d_.get("_thin"):
            hc._thin_markets(d_["markets"])
            d_["_thin"] = hc.THIN_S
            with gzip.open(p_ + ".tmp", "wt") as fh:
                json.dump(d_, fh, separators=(",", ":"))
            os.replace(p_ + ".tmp", p_)
            return True
    except Exception:
        pass
    return False


def _cap_memory():
    """Dec 4: runs kept dying with the runner ('cancelled', save skipped) - one game's exchange history can push the
    download process past the 16 GB machine. Capping the child's address space turns that into a MemoryError for that
    one game (skipped, counted) instead of taking the whole run and its unsaved downloads down."""
    try:
        import resource
        cap = int(float(os.environ.get("REPLAY_CHILD_MEM_GB", "") or "9") * 2**30)
        resource.setrlimit(resource.RLIMIT_AS, (cap, cap))
    except Exception:
        pass


def _dl(item):
    s, fid, f = item
    try:
        h = hc.get_hist(fid, ["pinnacle"] + list(VENUES), s)
        return not (isinstance(h, dict) and h.get("_error"))
    except MemoryError:
        print(f"download: one game too large for the memory cap - skipped ({fid[-6:]})")
        return False
    except Exception:
        return False


def _one(item):
    # Dec 4: VDIAG lives in this forked worker, so the parent's copy stayed empty ("Venue coverage: ." in the report).
    # Each game now returns its own VDIAG counts and the parent sums them.
    s, fid, f = item
    VDIAG.clear()
    try:
        if not all(hc.have(fid, b) for b in ["pinnacle"] + list(VENUES)):
            return fid, None, "not_downloaded", False, {}   # never call the API from a worker; counted apart from no-Pinnacle
        h = hc.get_hist(fid, ["pinnacle"] + list(VENUES), s)
        if isinstance(h, dict) and h.get("_error"):
            return fid, None, None, True, {}
        r, p = game_rows(fid, f, f["lg"], h, _MKMAP, s)
        return fid, r, p, False, {v: dict(d) for v, d in VDIAG.items()}
    except MemoryError:
        return fid, None, None, "mem", {}
    except Exception:
        return fid, None, None, True, {}


def _cap_worker(gb):
    # Dec 4: the compute pool was uncapped - 4 forked workers on one 16 GB runner took the whole run down at game ~600
    # ("The operation was canceled", nothing emailed). A capped worker raises MemoryError for that one game instead;
    # those games are retried afterwards one at a time with a large cap, so none is dropped for size.
    try:
        import resource
        cap = int(gb * 2**30)
        resource.setrlimit(resource.RLIMIT_AS, (cap, cap))
    except Exception:
        pass


def _shard_tag(sn):
    return f"{FROM:%Y%m%d}-{os.environ.get('REPLAY_PER_LEAGUE', '') or 'all'}-{sn}"


CHUNK = 15 * 2**20   # Gmail's 25 MB limit after base64


def _shard_send(si, sn, blob):
    import gzip, pickle
    user, pw = os.environ["GMAIL_ADDRESS"], os.environ["GMAIL_APP_PASSWORD"]
    data = gzip.compress(pickle.dumps(blob))
    parts = [data[i:i + CHUNK] for i in range(0, len(data), CHUNK)] or [b""]
    stamp = datetime.now(timezone.utc).strftime("%Y%m%d%H%M%S")
    print(f"shard {si}: {len(data) // 2**20} MB in {len(parts)} email(s)")
    for k, chunk in enumerate(parts):
        msg = MIMEMultipart()
        msg["Subject"] = f"Bets fair-replay shard {_shard_tag(sn)} {si} {stamp} {k} {len(parts)}"
        msg["From"] = msg["To"] = user
        msg.attach(MIMEText(f"Fair-value replay shard {si} of {sn}, part {k + 1} of {len(parts)} (machine data for the merge run).", "plain"))
        part = MIMEBase("application", "octet-stream")
        part.set_payload(chunk)
        encoders.encode_base64(part)
        part.add_header("Content-Disposition", 'attachment; filename="shard.bin"')
        msg.attach(part)
        with smtplib.SMTP_SSL("smtp.gmail.com", 465, timeout=180) as s_:
            s_.login(user, pw)
            s_.sendmail(user, [user], msg.as_string())


def _shard_load(sn, want_blobs=True):
    """{shard index: blob}, from the newest COMPLETE upload per shard. Only this job's own self-sent emails."""
    import email, gzip, imaplib, pickle
    user, pw = os.environ["GMAIL_ADDRESS"], os.environ["GMAIL_APP_PASSWORD"]
    M = imaplib.IMAP4_SSL("imap.gmail.com")
    M.login(user, pw)
    pre = f"Bets fair-replay shard {_shard_tag(sn)} "
    ups = {}   # (si, stamp) -> {k: (box, uid)}, n
    try:
        # Dec 4: something in the mailbox moves these self-sent emails to Trash (probe: 70 of 70 in Trash, 0 in All
        # Mail - same as the NEW POSITIONS record emails), and All Mail excludes Trash. Read both.
        for box in ('"[Gmail]/All Mail"', '"[Gmail]/Trash"'):
            M.select(box, readonly=True)
            # IMAP SUBJECT is a plain substring match (an X-GM-RAW subject query found 0); the prefix is re-checked.
            typ, data = M.uid("SEARCH", None, "SUBJECT", f'"{pre.strip()}"')
            uids = data[0].split() if typ == "OK" and data and data[0] else []
            for uid in uids:
                typ, d = M.uid("FETCH", uid, "(BODY.PEEK[HEADER.FIELDS (SUBJECT FROM)])")
                h = email.message_from_bytes(d[0][1])
                subj = str(h.get("Subject") or "")
                if not subj.startswith(pre) or user.lower() not in str(h.get("From") or "").lower():
                    continue
                try:
                    si, stamp, k, n = subj[len(pre):].split()
                    si, k, n = int(si), int(k), int(n)
                except ValueError:
                    continue
                u = ups.setdefault((si, stamp), {"n": n, "parts": {}})
                u["parts"].setdefault(k, (box, uid))
        best = {}
        for (si, stamp), u in ups.items():
            if 0 <= si < sn and len(u["parts"]) == u["n"] and (si not in best or stamp > best[si][0]):
                best[si] = (stamp, u)
        if not want_blobs:
            yield from ((si, None) for si in best)
            return
        out = {}
        for si, (stamp, u) in sorted(best.items()):
            buf = b""
            for k in range(u["n"]):
                box, uid = u["parts"][k]
                M.select(box, readonly=True)
                typ, d = M.uid("FETCH", uid, "(RFC822)")
                m = email.message_from_bytes(d[0][1])
                for part in m.walk():
                    if part.get_filename() == "shard.bin":
                        buf += part.get_payload(decode=True)
            blob = pickle.loads(gzip.decompress(buf))
            del buf
            yield si, blob   # one shard in memory at a time (all six at once killed the merge runner)
        return
    finally:
        try:
            M.logout()
        except Exception:
            pass


def _maybe_merge(sn):
    """The last shard to finish starts the merge run (an extra merge is harmless: same report)."""
    import time
    have = {}
    for _ in range(6):   # Gmail can take a moment to index the email this run just sent
        try:
            have = dict(_shard_load(sn, want_blobs=False))
        except Exception as x:
            print(f"merge check failed: {type(x).__name__}")
        if len(have) == sn:
            break
        time.sleep(30)
    print(f"shards emailed: {len(have)}/{sn}")
    if len(have) == sn and os.environ.get("GH_TOKEN"):
        import subprocess
        r = subprocess.run(["gh", "workflow", "run", "fair-replay.yml", "--repo", os.environ.get("GITHUB_REPOSITORY", ""),
                            "--ref", "main", "-f", f"replay_from={FROM:%Y-%m-%d}", "-f", "phase=merge",
                            "-f", f"per_league={os.environ.get('REPLAY_PER_LEAGUE', '')}", "-f", f"shard=0/{sn}"])
        print(f"merge run started: {r.returncode == 0}")


def _map_alerts(todo):
    # validation: map each alert to a fixture by team names and start
    try:
        A = json.load(open("alerts.json"))
        idx = {}
        for s, fid, f in todo:
            idx.setdefault(s.strftime("%Y-%m-%dT%H"), []).append((fid, f))
        for a in A["alerts"]:
            st_ = tb.tparse(a.get("start_utc"))
            if not st_:
                continue
            st_ = st_ if st_.tzinfo else st_.replace(tzinfo=timezone.utc)
            g = sm._norm(a.get("game") or "")
            for fid, f in idx.get(st_.strftime("%Y-%m-%dT%H"), []):
                n1, n2 = sm._norm(f.get("n1") or ""), sm._norm(f.get("n2") or "")
                if n1 and n2 and n1.split(" ")[0] in g and n2.split(" ")[0] in g:
                    a["_fixture"] = fid
                    break
    except Exception as x:
        A = {"alerts": []}
        print(f"validation mapping skipped: {type(x).__name__}")
    return A


MERGED_VALID = {}


def _winit(gb, mkmap):
    """Dec 4: spawned (not forked) compute worker - a forked worker inherits the parent's address space, so a memory cap
    on it failed at random, and an uncapped one let 4 workers take the whole runner down (no log at all). A spawned
    worker starts small, so its cap means what it says."""
    global _MKMAP
    _MKMAP = mkmap
    _cap_worker(gb)


BM1_MARKETS = {"NBA": ("totals",), "NFL": ("totals",), "NHL": ("totals", "moneyline")}


def bm1_board_fids(fx=None):
    """Fixture ids with any Bets Board alert in a BM1 market (the board alert feed, matched by respected.board_index)."""
    import respected as rm
    fx = fixtures() if fx is None else fx
    idx, _ = rm.board_index()
    return {fid for (fid, typ, _sd) in idx
            if typ in BM1_MARKETS.get((fx.get(fid) or {}).get("lg"), ())}


def main():
    now = datetime.now(timezone.utc)
    t_end = now + timedelta(minutes=BUDGET_MIN)
    mkmap = json.load(open(cl.MKFILE))["m"]
    fx = fixtures()
    todo = sorted((cl.tp(f["start"]), fid, f) for fid, f in fx.items()
                  if f.get("lg") in LEAGUES and cl.tp(f.get("start")) and FROM <= cl.tp(f["start"]) <= now - hc.FINAL_AFTER)
    # Dec 7 (Peter: "only get data for bm1 triggers should be a lot less"): REPLAY_ONLY=bm1board keeps only the games
    # where the Bets Board had money in one of BM1's markets (NBA/NFL/NHL totals, NHL moneylines). BM1 cannot trigger
    # without that money, so no BM1 trigger is lost - about 7% of the games.
    if os.environ.get("REPLAY_ONLY", "") == "bm1board":
        keep_ = bm1_board_fids(fx)
        todo = [x for x in todo if x[1] in keep_]
        print(f"BM1 board games only: {len(todo)} games ("
              + ", ".join(f"{lg} {sum(1 for x in todo if x[2].get('lg') == lg)}" for lg in LEAGUES) + ")")
    # Dec 3 (Peter: "a certain number of games per league"): the most recent N finished games in each league, so every
    # league gets a full-size sample without waiting on the whole era. Unset = every game since REPLAY_FROM.
    per = int(os.environ.get("REPLAY_PER_LEAGUE", "") or "0")
    if per > 0:
        keep = []
        for lg in LEAGUES:
            keep += sorted((x for x in todo if x[2].get("lg") == lg), key=lambda x: x[0], reverse=True)[:per]
        todo = sorted(keep, key=lambda x: x[0])
        print(f"sample: newest {per} finished games per league -> {len(todo)} games "
              f"({', '.join(f'{lg} {sum(1 for x in todo if x[2].get(chr(108)+chr(103)) == lg)}' for lg in LEAGUES)})")
    # Dec 2 (Peter: "there has to be a way to be more efficient"). The shared 7.6 GB cache held only 441 games, and the
    # job that fills it has died for days (runner lost). So this replay keeps its OWN small cache (HCACHE_DIR, trimmed
    # markets only) and works in two phases across chained runs: DOWNLOAD every missing game until the time budget
    # (no computing - the API's per-call wait is the bottleneck), save, start the next run; once nothing is missing
    # (or a run made no progress), COMPUTE and report on everything.
    books = ["pinnacle"] + list(VENUES)
    if hc.THIN_S:   # Dec 4: shrink files downloaded before thinning existed, so the saved cache stays well under 10 GB
        # Dec 4: run 47283075850 lost its runner 3 minutes after thinning in-process, with download children already
        # peaking at 15 GB of 16. Decoding every old file here left that heap in the parent, which each forked download
        # child then starts from. Thin in a recycled child instead so the parent stays small.
        import multiprocessing as mp
        names_ = [os.path.join(hc.DIR, n) for n in os.listdir(hc.DIR)] if os.path.isdir(hc.DIR) else []
        with mp.get_context("fork").Pool(1, maxtasksperchild=25) as pool:
            n_thin = sum(1 for ok in pool.imap(_thin_file, names_) if ok)
        try:
            import resource
            prss = resource.getrusage(resource.RUSAGE_SELF).ru_maxrss // 1024
        except Exception:
            prss = None
        print(f"parent max RSS after thinning {prss} MB")
        sz = sum(os.path.getsize(os.path.join(hc.DIR, n)) for n in os.listdir(hc.DIR)) // 2**20 if os.path.isdir(hc.DIR) else 0
        print(f"cache thinning: {n_thin} older files thinned to {hc.THIN_S}s ticks; cache now {sz} MB")
    missing = [(s, fid, f) for s, fid, f in todo[:MAX_GAMES] if not all(hc.have(fid, b) for b in books)][::-1]   # newest first
    # Dec 7 (Peter: BM1 pricing comparison first): the priority leagues download first, newest first within each group.
    _pri = [x.strip() for x in (os.environ.get("REPLAY_PRIORITY", "") or "").split(",") if x.strip()]
    if _pri:
        missing.sort(key=lambda x: (x[2].get("lg") not in _pri, -x[0].timestamp()))
    print("per league (downloaded / in sample): " + ", ".join(
        f"{lg} {sum(1 for x in todo if x[2].get('lg') == lg) - sum(1 for x in missing if x[2].get('lg') == lg)}"
        f"/{sum(1 for x in todo if x[2].get('lg') == lg)}" for lg in LEAGUES))
    if missing and os.environ.get("REPLAY_PHASE", "auto") not in ("compute", "merge"):
        # Dec 3: one run peaked at 15 GB RSS (runner has 16) - exchange history responses are huge and the
        # interpreter never hands the memory back. Downloads now run in a child process that is replaced every 15
        # games, so memory is returned to the OS and a lost runner is no longer the likely end of a run.
        got = 0
        import multiprocessing as mp
        # Dec 4: two runs hung past the job timeout (a stuck download), were killed, and lost their downloads. Each
        # game now gets at most 240 s; a stuck one ends the download phase cleanly so the cache still saves.
        with mp.get_context("fork").Pool(1, initializer=_cap_memory, maxtasksperchild=15) as pool:
            it = pool.imap(_dl, missing)
            while True:
                try:
                    ok = it.next(timeout=240)
                except StopIteration:
                    break
                except mp.TimeoutError:
                    print("download phase: one game exceeded 240 s - stopping this run's downloads so the cache saves")
                    pool.terminate()
                    break
                got += int(ok)
                # Dec 7 (Peter: "save every hour so data is not lost"): finished files go to permanent storage every
                # FRSTORE_CHECKPOINT_MIN minutes while the download runs, not only at the end of the run.
                if os.environ.get("FRSTORE") == "1":
                    import frstore
                    if frstore.checkpoint_due():
                        frstore.checkpoint()
                if got and got % 50 == 0:
                    try:
                        import resource, shutil
                        rss = resource.getrusage(resource.RUSAGE_CHILDREN).ru_maxrss // 1024
                        free = shutil.disk_usage(".").free // 2**30
                    except Exception:
                        rss = free = None
                    print(f"download progress: {got} fetched, child max RSS {rss} MB, disk free {free} GB, "
                          f"minutes {(datetime.now(timezone.utc) - now).total_seconds() / 60:.0f}")
                if datetime.now(timezone.utc) > t_end:
                    pool.terminate()
                    break
        left = sum(1 for s, fid, f in missing if not all(hc.have(fid, b) for b in books))
        mins_left = (t_end - datetime.now(timezone.utc)).total_seconds() / 60
        more = (left > 0 and got > 0) or (left == 0 and mins_left < 150)   # compute in a fresh run if time is short
        print(f"download phase: missing {len(missing)}, fetched {got}, still missing {left}, next run {'download' if more else 'compute'}")
        if os.environ.get("GITHUB_OUTPUT"):
            with open(os.environ["GITHUB_OUTPUT"], "a") as fh:
                fh.write(f"more={'1' if more else '0'}\n")
        if more:
            return
    # Dec 7: a download run holds only the stored-file LIST. Computing needs the data itself, so unpack it all first.
    if os.environ.get("FRSTORE") == "1" and os.environ.get("HCACHE_REMOTE_LIST"):
        import frstore
        frstore.restore("full")
        hc._REMOTE["set"] = set()
    # counts-only cache diagnosis (Dec 2: the first trial read 0 hits / 336 downloads from a 7.6 GB restored cache)
    try:
        names = os.listdir(hc.DIR)
        have_fid = {n.split("__")[0] for n in names}
        print(f"cache dir {hc.DIR}: {len(names)} files, {len(have_fid)} games; listed games with any cached file: "
              f"{sum(1 for _, fid, _ in todo if fid in have_fid)}/{len(todo)}; sample names {names[:3]}")
    except Exception as x:
        print(f"cache dir unreadable: {type(x).__name__}")
    rows, prints, games, nopin, errs, stopped = [], {}, 0, 0, 0, False
    nodl = 0   # Dec 4: not-yet-downloaded was counted as "no Pinnacle history" (889 = ~763 not downloaded + the rest)
    # Dec 2 (Peter: "make it faster"): computing is CPU-bound once the history is on disk, so the games run on every core.
    global _MKMAP
    _MKMAP = mkmap
    import multiprocessing as mp
    nw = max(1, min(4, os.cpu_count() or 2))

    def _avail_mb():
        try:
            for ln in open("/proc/meminfo"):
                if ln.startswith("MemAvailable"):
                    return int(ln.split()[1]) // 1024
        except Exception:
            return -1

    nw = max(1, min(3, os.cpu_count() or 2))
    wgb = float(os.environ.get("REPLAY_WORKER_MEM_GB", "") or "4.5")

    def _run(items, width, gb):
        # A dead worker raises BrokenProcessPool (multiprocessing.Pool hung forever instead); unfinished games are
        # re-run with fewer workers, and alone at the end. A game over the worker cap comes back as "mem" and is
        # re-run alone with a large cap after the main pass, so no game is dropped for size.
        from concurrent.futures import ProcessPoolExecutor, as_completed
        pending, tries, big = list(items), {}, []
        while pending:
            exe = ProcessPoolExecutor(width, mp_context=mp.get_context("spawn"), initializer=_winit, initargs=(gb, mkmap))
            futs = {exe.submit(_one, it): it for it in (pending if width > 1 else pending[:1])}
            left = [] if width > 1 else pending[1:]
            for fu in as_completed(futs):
                it = futs[fu]
                try:
                    x = fu.result()
                except Exception:
                    tries[it[1]] = tries.get(it[1], 0) + 1
                    if width == 1 and tries[it[1]] >= 2:
                        yield (it[1], None, None, True, {}), exe
                    else:
                        left.append(it)
                    continue
                if x[3] == "mem" and gb < 12:
                    big.append(it)
                    continue
                yield x, exe
            exe.shutdown(wait=False, cancel_futures=True)
            if left and width > 1:
                print(f"worker pool broke (memory available {_avail_mb()} MB); {len(left)} games re-run with "
                      f"{max(1, width // 2)} worker(s)")
                width = max(1, width // 2)
            pending = left
        if big:
            print(f"re-running {len(big)} large games alone")
            yield from _run(big, 1, 13.0)

    # Dec 4 (Peter: "make them shorter ... this way you save it"): the compute is split into SHARDS - each run does every
    # Nth game, emails its rows to the private mailbox, and is done in ~20 min; a MERGE run reads all shard emails and
    # sends the one report. A lost runner now costs one shard, not the whole report.
    phase = os.environ.get("REPLAY_PHASE", "auto")
    shard = os.environ.get("REPLAY_SHARD", "").strip()
    work = todo[:MAX_GAMES]
    if phase == "merge":
        work = []
    elif shard:
        si, sn = (int(x) for x in shard.split("/"))
        work = work[si::sn]
        print(f"shard {si}/{sn}: {len(work)} games")

    def _passes():
        yield from _run(work, nw, wgb)
    for (fid, r, p, err, vdg), pool in _passes():
        if True:
            for v, d in vdg.items():
                tot = VDIAG.setdefault(v, {"games": 0, "with_markets": 0, "mapped_markets": 0, "outcomes_with_ticks": 0})
                for k in tot:
                    tot[k] += d.get(k, 0)
            if datetime.now(timezone.utc) > t_end:
                stopped = True
                pool.shutdown(wait=False, cancel_futures=True)
                break
            if err:
                errs += 1
                continue
            if not r:
                if p == "not_downloaded":
                    nodl += 1
                else:
                    nopin += 1
                continue
            games += 1
            rows += r
            prints[fid] = p
            if games % 200 == 0:
                print(f"progress: games {games}, minutes {(datetime.now(timezone.utc) - now).total_seconds() / 60:.1f}, "
                      f"memory available {_avail_mb()} MB, parent RSS {__import__("resource").getrusage(0).ru_maxrss // 1024} MB")
    if shard and phase != "merge":
        si, sn = (int(x) for x in shard.split("/"))
        blob = {"rows": rows, "prints": prints, "games": games, "nopin": nopin, "errs": errs, "nodl": nodl,
                "stopped": stopped, "vdiag": VDIAG, "n": len(work)}
        _shard_send(si, sn, blob)
        print(f"shard {si}/{sn} done: games {games}/{len(work)}, errors {errs}" + (", partial" if stopped else ""))
        _maybe_merge(sn)
        return
    if phase == "merge":
        sn_ = int(os.environ.get("REPLAY_SHARDS", "6"))
        Am = _map_alerts(todo)
        got = []
        for si, b in _shard_load(sn_):
            got.append(si)
            for v, d in validate(b.pop("prints"), Am["alerts"]).items():
                t_ = MERGED_VALID.setdefault(v, {"matched": 0, "checked": 0, "no_line": 0, "no_tick": 0})
                for k in t_:
                    t_[k] += d.get(k, 0)
            rows += b["rows"]
            games += b["games"]; nopin += b["nopin"]; errs += b["errs"]; nodl += b["nodl"]
            stopped = stopped or b["stopped"]
            for v, d in b["vdiag"].items():
                tot = VDIAG.setdefault(v, {"games": 0, "with_markets": 0, "mapped_markets": 0, "outcomes_with_ticks": 0})
                for k in tot:
                    tot[k] += d.get(k, 0)
            del b
            print(f"merge: shard {si} loaded, games so far {games}, memory available {_avail_mb()} MB")
        print(f"merge: {len(got)} shards, games {games}")
        if not got:
            print("merge: no shard found - no report sent")
            return
        if len(got) < sn_:
            stopped = True
            print(f"missing shards: {sorted(set(range(sn_)) - set(got))}")
    A = _map_alerts(todo)
    valid = MERGED_VALID if phase == "merge" else validate(prints, A["alerts"])
    for r in rows:
        r["result"] = settle(r)
    meta = (f"Games replayed {games} of {len(todo)} listed (no Pinnacle history: {nopin}, history errors: {errs}, not yet downloaded: {nodl}"
            + (" - INTERIM: sample incomplete, the download chain is still running" if nodl else "")
            + (", STOPPED AT TIME BUDGET - partial" if stopped else "") + f"). Sides: {sum(1 for r in rows if r["view"] == "band1")}. Cache hits {hc.STATS}.")
    meta += ("\nVenue coverage (games with Pinnacle / with venue markets / mapped markets / outcomes with ticks): "
             + ", ".join(f"{v} {d['games']}/{d['with_markets']}/{d['mapped_markets']}/{d['outcomes_with_ticks']}"
                         for v, d in VDIAG.items()) + ".")
    body = report(rows, valid, meta)
    buf = io.StringIO()
    keep = [r for r in rows if r["view"] == "band1"]   # one row per side; cuts are in the report (size limit)
    if keep:
        w = csv.DictWriter(buf, fieldnames=list(keep[0].keys()))
        w.writeheader()
        w.writerows(keep)
    send(f"Bets VALUE LAB - FAIR-VALUE REPLAY {now.astimezone(ET).strftime('%Y-%m-%d %H:%M')}", body, buf.getvalue(),
         f"fair_replay_{now.strftime('%Y%m%d')}.csv.gz")
    print("venue coverage (games with Pinnacle / with book markets / mapped markets / outcomes with ticks): " + ", ".join(
        f"{v} {d['games']}/{d['with_markets']}/{d['mapped_markets']}/{d['outcomes_with_ticks']}" for v, d in VDIAG.items()))   # counts only
    vtxt = ", ".join(f"{k}: {v['matched']}/{v['checked']} (no line {v['no_line']}, no tick {v['no_tick']})" for k, v in valid.items())
    print(f"fair replay: games {games}/{len(todo)}, sides {sum(1 for r in rows if r['view'] == 'band1')}, "
          f"graded {sum(1 for r in rows if r['view'] == 'band1' and r.get('result'))}, validation {{{vtxt}}}"
          + (", partial" if stopped else ""))


if __name__ == "__main__":
    main()
