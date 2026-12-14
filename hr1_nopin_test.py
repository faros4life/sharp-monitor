#!/usr/bin/env python3
"""
HR1 WITHOUT PINNACLE - PAPER-ONLY TEST (Dec 14, 2026; Peter, Dec 13 7:09 AM ET: "Do it Monday").
Question: on NCAAB games where Pinnacle posts NO total, would HR1 (Hard Rock UNDERS) have won if it were judged by the
agreement of the other books (Novig, Kalshi, ProphetX, Polymarket US) instead of by Pinnacle?

PRE-REGISTERED - committed BEFORE any outcome is read. Cells are fixed; nothing is tuned after seeing results.

POPULATION. Every finished NCAAB game in the fixture lists, start >= 2026-11-02 (first Hard Rock NCAAB total in the
alert record), finished = 4 h after start, whose OddsPapi history (free /historical-odds only, via hist_cache) shows
(a) NO Pinnacle totals market with any tick before the start, and (b) a Hard Rock totals market. Games with no history
or no Hard Rock total are counted and dropped, never graded.
TOP 25. hr1() needs an explicit non-Top-25 tag. For a game that has an alert row the row's own `top25` tag is used.
For every other game only ESPN's CURRENT AP poll exists (no history), so the current poll is a proxy; a game with
either team in it is excluded. This proxy is a known imperfection and is reported as a count, not tuned.

ENTRY (mirrors agree_rules.hr1 POOL, not the flag-only cuts). At each Hard Rock tick >= 60 min before the start, Hard
Rock's MAIN total (the totals line whose Over/Under are closest to even) is read, quote <= 24 h old. The Under is a
candidate if its after-fee American price (sharp_monitor.net, "hardrockbet") is within -119..-101. One bet per game
(first qualifying tick), the Under at that line and price.

JUDGE (replaces Pinnacle). At the same instant each other book (novig.us, kalshi, prophetx, polymarket.us) gives its
MAIN total the same way (quote <= 24 h old). The bet qualifies iff >= 2 of those books quote AND the MEDIAN of their
main lines is <= Hard Rock's line - 0.5. Basis for 0.5: the smallest Hard Rock vs Pinnacle gap among the 39 Under
pushes in hr1_pushes.jsonl (so the other books must show Hard Rock at least as slow as Pinnacle had to). No second
cell. Totals dead band, 3 h lead and -110 flag cuts are NOT applied to the primary; they are a labelled SECONDARY row
(the live HR1 flag: lead >= 180 min, total outside 145..155, price -110..-101), reported but never used for the verdict.

GRADING. ESPN final (sharp_monitor.find_game / settle) at Hard Rock's entry line. P = 0u. Peter sizing: price after
fee at plus money risks 1u; at minus money risks to win 1u (risk = |price|/100). ROI = units / units risked.
Report: games covered, W-L-P, ROI, units, two halves split at the median game start, and a LUCK LINE: 200 worlds,
seed 1214, each bet re-drawn as a Bernoulli at the other books' close no-vig fair probability for the Under at the
entry line (median of the books' last two-sided pre-start quote; a book on another line is walked with
sharp_monitor.half_point_value); 95th percentile of simulated ROI. A bet with no close fair is dropped from the luck
line only and counted. CLV (close fair x entry decimal - 1) is a measuring stick only.

VERDICT RULE (fixed now): WORTH TURNING ON only if graded games >= 30 AND ROI > 0 AND both halves > 0 AND actual ROI >
the luck line's 95th percentile. Fewer than 30 graded games = NOT PROVEN (not "no"). Otherwise NOT WORTH IT. At small n
the claim is bounded: the SE and implied 95% range of ROI are printed beside every ROI.

SAFETY. Paper only. Nothing here touches the executor, HR1's rules, alerts, or any live setting. Free calls only
(hist_cache misses use /historical-odds). The log prints counts and units only; the email has units and percentages
only - no stakes, balances, keys or dollar figures.
"""
import bisect
import json
import math
import os
import random
import statistics as S
import sys
from datetime import datetime, timedelta, timezone

import agree_rules as ar
import clv_ledger as cl
import fair_replay as fr
import hist_cache as hc
import sharp_monitor as sm

FROM = datetime(2026, 11, 2, tzinfo=timezone.utc)
OTHERS = ("novig.us", "kalshi", "prophetx", "polymarket.us")
HR = "hardrockbet"
MIN_GAP = 0.5
MIN_BOOKS = 2
MIN_LEAD = 60
STALE = timedelta(hours=24)
PRICE = (-119.0, -101.0)
FLAG = dict(lead=180, dead=(145.0, 155.0), price=(-110.0, -101.0))
WORLDS, SEED, MIN_GAMES = 200, 1214, 30
SID = 11


def totals_mids(mkmap):
    return [(mid, hcap, outs) for mid, (s, typ, hcap, outs) in mkmap.items() if s == SID and typ == "totals"]


def main_total(book, tmids, when):
    """(line, over_prob_vig_in_both, under_dec) of the book's totals market closest to even at `when`, or None."""
    best = None
    for mid, hcap, outs in tmids:
        if mid not in book:
            continue
        names = {v: k for k, v in outs.items()}
        o, u = names.get("Over"), names.get("Under")
        if not o or not u:
            continue
        so = fr.Ser(fr.series(((book.get(mid) or {}).get("outcomes") or {}).get(o) or {})).at(when)
        su = fr.Ser(fr.series(((book.get(mid) or {}).get("outcomes") or {}).get(u) or {})).at(when)
        if not so or not su or when - min(so[0], su[0]) > STALE:
            continue
        io, iu = 1 / so[1], 1 / su[1]
        key = abs(io / (io + iu) - 0.5)
        if best is None or key < best[0]:
            best = (key, hcap, io / (io + iu), su[1])
    return None if best is None else (best[1], best[2], best[3])


def under_fair(line, mk):
    """No-vig Under probability of a book's main market, walked to `line` (book is on its own main line)."""
    ml, p_over, _ = mk
    p = 1 - p_over
    if abs(ml - line) < 1e-9:
        return p
    v = sm.half_point_value("NCAAB", "tot", ml, line, ml)
    better = line > ml          # Under at a higher number is better than at the market line
    return min(max(p + (v if better else -v), .01), .99)


def play_units(am, res):
    """(units, risked) under Peter's sizing."""
    risk = 1.0 if am > 0 else abs(am) / 100.0
    win = (am / 100.0) if am > 0 else 1.0
    return (win if res == "W" else -risk if res == "L" else 0.0), risk


def pin_has_total(h, start, tmids):
    """True if Pinnacle has ANY totals market with a tick before the start (the game is then out of the population)."""
    pin = cl.book_markets(h, "pinnacle")
    for mid, hcap, outs in tmids:
        for o in ((pin.get(mid) or {}).get("outcomes") or {}).values():
            if any(x[0] < start for x in fr.series(o)):
                return True
    return False


def evaluate(fid, f, h, tmids, top25_alert, poll):
    """None (dropped, reason string) or a bet dict."""
    start = cl.tp(f["start"])
    if pin_has_total(h, start, tmids):
        return "pinnacle_has_total"
    hrb = cl.book_markets(h, HR)
    if not any(mid in hrb for mid, _, _ in tmids):
        return "no_hard_rock_total"
    if top25_alert is True or (top25_alert is None and poll_hit(f, poll)):
        return "top25"
    books = {b: cl.book_markets(h, b) for b in OTHERS}
    times = sorted({x[0] for mid, _, outs in tmids if mid in hrb for o in outs
                    for x in fr.series(((hrb.get(mid) or {}).get("outcomes") or {}).get(o) or {})
                    if x[0] <= start - timedelta(minutes=MIN_LEAD)})
    saw = False
    for t in times:
        hm = main_total(hrb, tmids, t)
        if not hm:
            continue
        line, _, udec = hm
        am_f = sm.net(cl.dec_to_am(udec), HR, "NCAAB")
        if am_f is None or not (PRICE[0] <= am_f <= PRICE[1]):
            continue
        quotes = {b: main_total(bk, tmids, t) for b, bk in books.items()}
        quotes = {b: q for b, q in quotes.items() if q}
        if len(quotes) < MIN_BOOKS:
            continue
        saw = True
        med = S.median([q[0] for q in quotes.values()])
        if med > line - MIN_GAP:
            continue
        lead = (start - t).total_seconds() / 60
        # close fair at the other books: last two-sided quote before the start
        cf = [under_fair(line, q) for q in
              (main_total(bk, tmids, start - timedelta(minutes=1)) for bk in books.values()) if q]
        close = S.median(cf) if cf else None
        d = cl.am_to_dec(am_f)
        flag = (lead >= FLAG["lead"] and not (FLAG["dead"][0] <= line <= FLAG["dead"][1])
                and FLAG["price"][0] <= am_f <= FLAG["price"][1])
        return {"fid": fid, "n1": f.get("n1"), "n2": f.get("n2"), "start": start, "line": line, "am": am_f,
                "dec": d, "lead": round(lead), "books": len(quotes), "med": med, "close": close, "flag": flag,
                "clv": None if close is None else 100 * (close * d - 1)}
    return "judge_never_agreed" if saw else "no_pool_entry"


_POLL = None


def load_poll():
    try:
        return sm.load_top25({}, datetime.now(timezone.utc), "basketball_ncaab")
    except Exception:
        return None


def poll_hit(f, poll):
    if not poll:
        return False
    return any(sm.top25_rank(f.get(k) or "", poll) for k in ("n1", "n2"))


def alert_tags():
    try:
        a = json.load(open("alerts.json"))["alerts"]
    except Exception:
        return {}
    out = {}
    for x in a:
        if x.get("sport") == "NCAAB" and x.get("top25") is not None:
            out[(x.get("game") or "").lower()] = x["top25"]
    return out


def grade(b):
    r = {"fixture": b["fid"], "market": "totals", "side": "Under", "line": b["line"], "n1": b["n1"], "n2": b["n2"],
         "league": "NCAAB", "start_utc": cl.iso(b["start"]), "entry_dec_after_fee": b["dec"]}
    return fr._settle(r)


def roi_stats(bets):
    us = [(b["u"], b["risk"]) for b in bets]
    risked = sum(r for _, r in us)
    if not us or not risked:
        return None
    u = sum(x for x, _ in us)
    roi = 100 * u / risked
    # SE of pooled ROI = SE of the mean per-bet units / mean risk (bounded claim; NaN at n = 1)
    se_pct = (100 * S.stdev([x for x, _ in us]) / math.sqrt(len(us)) / (risked / len(us))) if len(us) > 1 else float("nan")
    return {"n": len(us), "w": sum(1 for b in bets if b["res"] == "W"), "l": sum(1 for b in bets if b["res"] == "L"),
            "p": sum(1 for b in bets if b["res"] == "P"), "units": u, "roi": roi, "se": se_pct}


def fmt(name, s):
    if not s:
        return f"{name}: no graded games"
    lo, hi = s["roi"] - 1.96 * s["se"], s["roi"] + 1.96 * s["se"]
    return (f"{name}: {s['n']} games, {s['w']}-{s['l']}-{s['p']}, {s['units']:+.2f}u, ROI {s['roi']:+.1f}% "
            f"(SE {s['se']:.1f}, 95% range {lo:+.0f}..{hi:+.0f}%)")


def luck(bets):
    rnd = random.Random(SEED)
    usable = [b for b in bets if b["close"] is not None]
    if not usable:
        return None, 0
    sims = []
    for _ in range(WORLDS):
        u = r_ = 0.0
        for b in usable:
            win = rnd.random() < b["close"]
            x, rk = play_units(b["am"], "W" if win else "L")
            u += x
            r_ += rk
        sims.append(100 * u / r_)
    sims.sort()
    return sims[int(0.95 * WORLDS) - 1], len(bets) - len(usable)


def send_short(verdict, graded, allst, lines):
    """Short units-and-percentages email to Peter (private mailbox; no stakes, balances or keys)."""
    if not os.environ.get("GMAIL_ADDRESS") or os.environ.get("HR1NP_EMAIL", "1") != "1":
        return
    import smtplib
    from email.mime.text import MIMEText
    rows = [l for l in lines[2:] if not l.startswith("Verdict")]
    body = (f"{verdict}\n\n" + "\n".join(rows) + "\n\nPaper only. Nothing live changed; HR1 stays on.\n\n"
            "Epaminondas Goranites\nSent by Claude")
    user, pw = os.environ["GMAIL_ADDRESS"], os.environ["GMAIL_APP_PASSWORD"]
    to = os.environ.get("EMAIL_TO") or user
    msg = MIMEText(body, "plain", "utf-8")
    msg["Subject"], msg["From"], msg["To"] = "HR1 without Pinnacle - paper test: " + verdict.split(" (")[0], user, to
    with smtplib.SMTP_SSL("smtp.gmail.com", 465, timeout=60) as s:
        s.login(user, pw)
        s.sendmail(user, [to], msg.as_string())
    print("short email sent")


def main():
    now = datetime.now(timezone.utc)
    mkmap = json.load(open(cl.MKFILE))["m"]
    tmids = totals_mids(mkmap)
    fx = fr.fixtures()
    games = sorted((cl.tp(f["start"]), fid, f) for fid, f in fx.items()
                   if f.get("lg") == "NCAAB" and cl.tp(f.get("start")) and FROM <= cl.tp(f["start"]) <= now - hc.FINAL_AFTER)
    tags, poll = alert_tags(), load_poll()
    print(f"NCAAB finished games listed: {len(games)}; Top 25 poll available: {bool(poll)}")
    drop, bets = {}, []
    books = ["pinnacle", HR] + list(OTHERS)
    t_end = now + timedelta(minutes=float(os.environ.get("HR1NP_BUDGET_MIN", "") or "140"))
    stopped, done = False, 0
    for s_, fid, f in games:
        if datetime.now(timezone.utc) > t_end:
            stopped = True
            break
        try:
            h = hc.get_hist(fid, ["pinnacle"], s_)      # stage 1: one call; Pinnacle quoting a total ends it
            if isinstance(h, dict) and not h.get("_error") and pin_has_total(h, s_, tmids):
                drop["pinnacle_has_total"] = drop.get("pinnacle_has_total", 0) + 1
                done += 1
                continue
            h = hc.get_hist(fid, books, s_)
        except Exception:
            drop["history_error"] = drop.get("history_error", 0) + 1
            continue
        if not isinstance(h, dict) or h.get("_error"):
            drop["history_error"] = drop.get("history_error", 0) + 1
            continue
        tag = tags.get(f"{f.get('n2')} @ {f.get('n1')}".lower(), tags.get(f"{f.get('n1')} @ {f.get('n2')}".lower()))
        r = evaluate(fid, f, h, tmids, tag, poll)
        done += 1
        if isinstance(r, str):
            drop[r] = drop.get(r, 0) + 1
        else:
            bets.append(r)
        if done % 100 == 0:
            print(f"progress: {done}/{len(games)} games, qualified {len(bets)}, drops {dict(sorted(drop.items()))}, minutes "
                  f"{(datetime.now(timezone.utc) - now).total_seconds() / 60:.0f}", flush=True)
    print(f"stage done: {done}/{len(games)} games, stopped_at_budget {stopped}, qualified {len(bets)}, drops {dict(sorted(drop.items()))}", flush=True)
    if os.environ.get("GITHUB_OUTPUT"):
        with open(os.environ["GITHUB_OUTPUT"], "a") as fh:
            fh.write(f"more={'1' if stopped else '0'}\n")
    if stopped:
        return 0        # the next chained run resumes from the saved cache; nothing is reported on a partial pass
    graded, ungraded = [], 0
    for b in bets:
        res = grade(b)
        if res is None:
            ungraded += 1
            continue
        b["res"] = res
        b["u"], b["risk"] = play_units(b["am"], res)
        graded.append(b)
    print("counts: " + ", ".join(f"{k} {v}" for k, v in sorted(drop.items())) + f"; qualified {len(bets)}, graded {len(graded)}")
    graded.sort(key=lambda b: b["start"])
    lines = [f"HR1 WITHOUT PINNACLE (NCAAB unders; judge = other books) - paper only",
             f"Listed {len(games)} NCAAB games; Pinnacle had a total in {drop.get('pinnacle_has_total', 0)} (out); "
             f"no history {drop.get('history_error', 0)}; qualified {len(bets)}; graded {len(graded)}; ungraded {ungraded}."]
    allst = roi_stats(graded)
    lines.append(fmt("ALL", allst))
    verdict = "NOT PROVEN (fewer than 30 graded games)"
    if graded:
        half = len(graded) // 2
        mid_t = S.median([b["start"].timestamp() for b in graded])
        h1 = [b for b in graded if b["start"].timestamp() <= mid_t]
        h2 = [b for b in graded if b["start"].timestamp() > mid_t]
        s1, s2 = roi_stats(h1), roi_stats(h2)
        lines += [fmt("First half", s1), fmt("Second half", s2)]
        p95, dropped = luck(graded)
        if p95 is not None:
            lines.append(f"Luck line (200 worlds at other-books close fair, 95th pct ROI): {p95:+.1f}% "
                         f"({dropped} bets without a close, left out of the luck line only)")
        clv = [b["clv"] for b in graded if b["clv"] is not None]
        if clv:
            lines.append(f"CLV (measuring stick only): mean {S.mean(clv):+.1f}% over {len(clv)} bets")
        fl = roi_stats([b for b in graded if b["flag"]])
        lines.append(fmt("Secondary, live HR1 flag cuts (not used for the verdict)", fl))
        if len(graded) >= MIN_GAMES:
            ok = (allst["roi"] > 0 and s1 and s2 and s1["roi"] > 0 and s2["roi"] > 0 and p95 is not None
                  and allst["roi"] > p95)
            verdict = "WORTH TURNING ON" if ok else "NOT WORTH IT"
    lines.append(f"Verdict (rule fixed in the docstring): {verdict}. Nothing goes live from this; HR1 is unchanged.")
    body = "\n".join(lines)
    print(body)
    send_short(verdict, graded, allst, lines)
    return 0


if __name__ == "__main__":
    sys.exit(main())
