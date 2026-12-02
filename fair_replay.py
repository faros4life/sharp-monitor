#!/usr/bin/env python3
"""
FAIR-VALUE STALENESS REPLAY (Dec 2, 2026; Peter "Go"; Muse registration + Amendments 1 and 2, all registered before build).
For every finished game since REPLAY_FROM in every cached league, replays each venue's price for each side against
Pinnacle's no-vig fair AT THE VENUE'S EXACT LINE (Pinnacle's own two-sided market at that number = "observed"; otherwise
Pinnacle's main line walked with half_point_value = "walk"; neither = "none", not graded). No line-move condition.

edge_fair = Pinnacle fair probability - venue's implied probability AFTER the venue's fee (the gettable price), in points.
Buckets <0 / 0-1 / 1-2 / 2-3 / 3+. Same game + market + side + venue counts ONCE: the side is assigned the bucket of the
largest edge it ever showed before start, entered at the FIRST print that reached that bucket's floor (the <0 bucket enters
at the first print). Graded flat 1.00u at that after-fee price (ESPN final). CLV = Pinnacle no-vig close fair at the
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
BUCKETS = [(-1e9, 0, "<0%"), (0, 1, "0-1%"), (1, 2, "1-2%"), (2, 3, "2-3%"), (3, 1e9, "3%+")]
LEADS = [(0, 60, "<1h"), (60, 240, "1-4h"), (240, 720, "4-12h"), (720, 1e9, "12h+")]
LAG_WIN, LAG_MIN = timedelta(minutes=30), 1.0
VALID_TOL_C = 3      # cents
VALID_WIN = timedelta(minutes=3)
VALID_PASS = 0.80


def bucket(e):
    return next(b for b in BUCKETS if b[0] <= e < b[1])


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
    for path in ("oddspapi/fixtures.json", "oddspapi/fixtures_ncaab.json", "oddspapi/fixtures_recovered.json"):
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
    memo = {}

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
        for mid, hcap, outs in by_type.get(typ, []):
            if typ == "moneyline" or abs(hcap - line) < 1e-9:
                t = two(mid, outs, typ, when)
                if t:
                    p = p1(*t)
                    return (p if side in ("Over", "1") else 1 - p), "observed"
        if typ == "moneyline" or (typ == "spreads" and lg == "NHL"):
            return None, "none"
        best = None
        for mid, hcap, outs in by_type.get(typ, []):
            t = two(mid, outs, typ, when)
            if t:
                key = (t[0][2] or 0, -abs(1 / t[0][1] - 1 / t[1][1]))
                if best is None or key > best[0]:
                    best = (key, hcap, t)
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

    pin_times = sorted({x[0] for m in pin.values() for o in (m.get("outcomes") or {}).values()
                        for x in series(o) if x[0] < start})
    out, prints = [], {}
    for venue in VENUES:
        vb = cl.book_markets(h, venue)
        if not vb:
            continue
        for mid, (s, typ, hcap, outs) in mkmap.items():
            if s != sid or mid not in vb:
                continue
            for oid, side in outs.items():
                if side not in ("1", "2", "Over", "Under"):
                    continue
                vs = ser(vb, mid, oid)
                if not vs.s:
                    continue
                fline = None if typ == "moneyline" else (hcap if typ == "totals" else (hcap if side == "1" else -hcap))
                # (for spreads the market's handicap is side 1's number; side 2 holds the negation)
                lo = vs.s[0][0]
                times = sorted({x[0] for x in vs.s if x[0] < start}
                               | {t for t in pin_times[bisect.bisect_left(pin_times, lo):]})
                prints.setdefault((venue, typ, side, fline), []).extend(
                    (x[0], x[1]) for x in vs.s if x[0] < start)
                pts = []
                for t in times:
                    v = vs.at(t)
                    if not v or t - v[0] > timedelta(hours=24):
                        continue
                    fp, basis = fair(side, typ, hcap, t)
                    if fp is None:
                        continue
                    d = dec_after_fee(v[1], venue, lg)
                    pts.append((t, 100 * (fp - 1 / d), d, v[2], basis, fp))
                if not pts:
                    continue
                emax = max(p[1] for p in pts)
                blo, bhi, bname = bucket(emax)
                entry = pts[0] if bname == "<0%" else next(p for p in pts if p[1] >= blo)
                t0, e0, d0, lim0, basis0, f0 = entry
                dur_end = start
                for p in pts:
                    if p[0] > t0 and p[1] < (blo if bname != "<0%" else -1e9):
                        dur_end = p[0]
                        break
                prev = fair(side, typ, hcap, t0 - LAG_WIN)[0]
                lag = None if prev is None else (100 * (f0 - prev) >= LAG_MIN)
                cf = fair(side, typ, hcap, start - timedelta(minutes=1))[0]
                out.append({"fixture": fid, "league": lg, "venue": venue, "n1": f.get("n1"), "n2": f.get("n2"),
                            "start_utc": cl.iso(start), "market": typ, "side": side, "line": fline,
                            "entry_utc": cl.iso(t0), "entry_dec_after_fee": round(d0, 4),
                            "entry_am_after_fee": round(cl.dec_to_am(d0)), "edge_entry_pts": round(e0, 2),
                            "edge_max_pts": round(emax, 2), "bucket": bname, "fair_basis": basis0,
                            "lead_min": round((start - t0).total_seconds() / 60), "dur_min": round((dur_end - t0).total_seconds() / 60),
                            "lag_driven": lag, "limit": lim0, "close_fair": None if cf is None else round(cf, 4),
                            "clv_pct": None if cf is None else round(100 * (cf * d0 - 1), 2)})
    return out, prints


def settle(r):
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
    """Known prints = the monitor's own alert quotes (alerts.json; an independent feed) for every venue we replay.
    A print matches when the replay shows that venue, side and number within VALID_WIN of the alert at a price within
    VALID_TOL_C cents (after the same fee). Returns {venue: (matched, checked)}."""
    key = {"hardrockbet": "hardrockbet", "novig": "novig.us", "prophetx": "prophetx", "kalshi": "kalshi",
           "polymarket_us": "polymarket.us"}
    res = {}
    for a in A:
        v = key.get(a.get("book_key"))
        if not v or a.get("kind") not in ("spr", "tot"):
            continue
        t = tb.tparse(a.get("alert_utc"))
        if not t:
            continue
        t = t if t.tzinfo else t.replace(tzinfo=timezone.utc)
        typ = "spreads" if a["kind"] == "spr" else "totals"
        bet = a.get("bet") or ""
        if typ == "totals":
            side = "Over" if bet.startswith("Over") else "Under" if bet.startswith("Under") else None
        else:
            side = None   # spreads: matched against both sides' numbers below
        cand = []
        for (vv, ty, sd, ln), xs in prints.get(a.get("_fixture"), {}).items():
            if vv == v and ty == typ and (side is None or sd == side) and ln is not None and abs(ln - (a.get("point") or 1e9)) < 1e-9:
                cand += xs
        if a.get("_fixture") is None:
            continue
        m, c = res.get(v, (0, 0))
        near = [x for x in cand if abs((x[0] - t).total_seconds()) <= VALID_WIN.total_seconds()]
        ok = any(abs(cl.dec_to_am(x[1]) - (a.get("price") or 0)) <= VALID_TOL_C
                 or abs(sm_c(cl.dec_to_am(x[1])) - sm_c(a.get("price") or 0)) <= VALID_TOL_C for x in near)
        res[v] = (m + int(ok), c + 1)
    return res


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


def fmt(name, s):
    if not s:
        return f"  {name:<40} n 0"
    v = ("CANDIDATE" if s["graded"] >= 50 and s["upp"] is not None and s["upp"] > 0 and s["lo"] is not None and s["lo"] > -0.02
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
        m, c = valid.get(v, (0, 0))
        rate = (m / c) if c else None
        flag = "no known prints - UNVALIDATED" if not c else ("PASS" if rate >= VALID_PASS else "FAIL - NOT GRADED")
        if c and rate < VALID_PASS:
            bad.add(v)
        L.append(f"  {v:<14} {m}/{c} matched" + (f" ({100 * rate:.0f}%)" if c else "") + f" -> {flag}")
    L += ["", "Pass bar per cell: n>=50 graded, units/play > 0 with 95% CI lower bound > -0.02, mean CLV >= 0. n<30 = data only.",
          "Columns: graded/rows, units per play [95% CI], total, CLV mean (rows with a close / rows), size-thin count, verdict.", ""]
    for v in VENUES:
        R = [r for r in rows if r["venue"] == v]
        L.append(f"=== {v} {'(VALIDATION FAILED - shown for the record, not graded)' if v in bad else ''} - {len(R)} sides ===")
        for b in BUCKETS:
            B = [r for r in R if r["bucket"] == b[2]]
            L.append(fmt(f"bucket {b[2]}", stats(B)))
        for b in BUCKETS[1:]:
            B = [r for r in R if r["bucket"] == b[2]]
            if not B:
                continue
            L.append(f"  -- {b[2]} splits --")
            for lg in LEAGUES:
                L.append(fmt(f"   {lg}", stats([r for r in B if r["league"] == lg])))
            for ld in LEADS:
                L.append(fmt(f"   lead {ld[2]}", stats([r for r in B if lead_band(r["lead_min"]) == ld[2]])))
            for mk in ("spreads", "totals", "moneyline"):
                L.append(fmt(f"   {mk}", stats([r for r in B if r["market"] == mk])))
            L.append(fmt("   minus price", stats([r for r in B if r["entry_am_after_fee"] < 0])))
            L.append(fmt("   plus price", stats([r for r in B if r["entry_am_after_fee"] > 0])))
            for lo, hi, nm in ((0, 5, "<5 min"), (5, 30, "5-30 min"), (30, 1e9, "30+ min")):
                L.append(fmt(f"   stale {nm}", stats([r for r in B if lo <= r["dur_min"] < hi])))
            L.append(fmt("   lag-driven", stats([r for r in B if r["lag_driven"] is True])))
            L.append(fmt("   orphan", stats([r for r in B if r["lag_driven"] is False])))
            L.append(fmt("   fair observed (same line)", stats([r for r in B if r["fair_basis"] == "observed"])))
            L.append(fmt("   fair walked", stats([r for r in B if r["fair_basis"] == "walk"])))
        L.append("")
    L += ["CLV COVERAGE (rows with a Pinnacle close at the entry line / rows), by league and ET week:"]
    for lg in LEAGUES:
        R = [r for r in rows if r["league"] == lg]
        if R:
            L.append(f"  {lg:<6} {sum(1 for r in R if r['clv_pct'] is not None)}/{len(R)}")
    wk = {}
    for r in rows:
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
    part = MIMEBase("text", "csv")
    part.set_payload(csv_text.encode())
    encoders.encode_base64(part)
    part.add_header("Content-Disposition", f'attachment; filename="{fname}"')
    msg.attach(part)
    with smtplib.SMTP_SSL("smtp.gmail.com", 465, timeout=60) as s:
        s.login(user, pw)
        s.sendmail(user, [to], msg.as_string())


def main():
    now = datetime.now(timezone.utc)
    t_end = now + timedelta(minutes=BUDGET_MIN)
    mkmap = json.load(open(cl.MKFILE))["m"]
    fx = fixtures()
    todo = sorted((cl.tp(f["start"]), fid, f) for fid, f in fx.items()
                  if f.get("lg") in LEAGUES and cl.tp(f.get("start")) and FROM <= cl.tp(f["start"]) <= now - hc.FINAL_AFTER)
    rows, prints, games, nopin, errs, stopped = [], {}, 0, 0, 0, False
    for s, fid, f in todo[:MAX_GAMES]:
        if datetime.now(timezone.utc) > t_end:
            stopped = True
            break
        h = hc.get_hist(fid, ["pinnacle"] + list(VENUES), s)
        if isinstance(h, dict) and h.get("_error"):
            errs += 1
            continue
        r, p = game_rows(fid, f, f["lg"], h, mkmap, s)
        if not r:
            nopin += 1
            continue
        games += 1
        rows += r
        prints[fid] = p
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
    valid = validate(prints, A["alerts"])
    for r in rows:
        if r["bucket"] != "<0%" or os.environ.get("REPLAY_GRADE_NEG", "on") == "on":
            r["result"] = settle(r)
    meta = (f"Games replayed {games} of {len(todo)} listed (no Pinnacle history: {nopin}, history errors: {errs}"
            + (", STOPPED AT TIME BUDGET - partial" if stopped else "") + f"). Sides: {len(rows)}. Cache hits {hc.STATS}.")
    body = report(rows, valid, meta)
    buf = io.StringIO()
    if rows:
        w = csv.DictWriter(buf, fieldnames=list(rows[0].keys()) + (["result"] if "result" not in rows[0] else []))
        w.writeheader()
        w.writerows(rows)
    send(f"Bets VALUE LAB - FAIR-VALUE REPLAY {now.astimezone(ET).strftime('%Y-%m-%d %H:%M')}", body, buf.getvalue(),
         f"fair_replay_{now.strftime('%Y%m%d')}.csv")
    print(f"fair replay: games {games}/{len(todo)}, sides {len(rows)}, graded {sum(1 for r in rows if r.get('result'))}, "
          f"validation {{{', '.join(f'{k}: {v[0]}/{v[1]}' for k, v in valid.items())}}}" + (", partial" if stopped else ""))


if __name__ == "__main__":
    main()
