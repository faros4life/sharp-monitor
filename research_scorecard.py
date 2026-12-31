#!/usr/bin/env python3
"""DAILY RESEARCH SCORECARD (Peter, Dec 17: "Refresh the complete research scorecard today ... Automate the scorecard
refresh daily using existing infrastructure ... No production changes.")

Reporting only. Built from the SAME per-trigger plays last50_report grades for VERDICTS (one list, never a second
reader), so this file cannot disagree with the Monday review on what a play is. It changes no label (labels change
only at the Monday review), writes no repo file, and places nothing. Units only, 1u flat; no dollars.

Per trigger: the exact trigger; last 10/25/50/100 distinct games; ALL with both chronological halves; certified
economic CLV with coverage; executable after-fee ROI where the logged price is raw; forward-only since registration;
weekly volume; maximum drawdown; a bounded trend read; the newest timestamped selection; the producing job's last
successful run and next scheduled run."""
import json
import math
import os
import subprocess
from datetime import datetime, timedelta, timezone

import verdict_core as VC

# Exact triggers, from the code that writes each record. Paper only unless the label says live.
TRIGGERS = {
    "LIQ-SMALL": "NBA full-game TOTAL liquidity alert where the new money on the alert side is $25k-$50k. An alert is new "
                 "money >= max($25k, 10% of the side's existing bids, capped at $100k) within 3c of the best bid, >= 3x the "
                 "new money on the other side, against a reading <= 60 min old, side priced 30-70c, on Kalshi / Novig / "
                 "ProphetX (liquidity_monitor). Bet = the alert side at the alert venue's price; one play per game+market+side "
                 "per day; Polymarket Global excluded",
    "LIQ-BOT": "NBA full-game TOTAL liquidity alert (same alert rule as LIQ-SMALL, any size) fired >= 240 min before start",
    "LIQ - NBA UNDER": "NBA full-game TOTAL liquidity alert on the UNDER side, alert venue Kalshi",
    "SOLO": "LIQ-SOLO (lanes.py, pre-registered Nov 1): a moneyline or total liquidity row at the LAST snapshot >= 60 min "
            "before start, status still there, NOT confirmed by a second book, new money >= $100k. Bet = that side at the "
            "monitor's logged price. Spreads excluded. Forward from Nov 2 00:00 ET",
    "PULL_FADE": "liquidity row with new money >= $100k, confirmed, whose money is PULLED >= 30 min before start; bet the "
                 "OPPOSITE side at 1 - the pulled side's price (lanes.py)",
    "ML_STAY": "moneyline liquidity row at the last snapshot >= 60 min out: still there, confirmed, new money >= $100k, "
               "board call PLAY or LEAN (lanes.py)",
    "STEAM": "every graded sharp alert (sharp_monitor.detect): Pinnacle's line moves inside a 2-hour window AND a "
             "retail/exchange book still offers the old number at an after-fee price >= +2% EV against Pinnacle's new "
             "no-vig fair; a confirm book that disagrees suppresses it. One play per game+market+side",
    "SHARP ALERTS - sent to phone": "the STEAM alerts that were NOT muted (sent_to_phone). Muted = NCAAF non-Top-25 "
                                    "(filter mode) and Hard Rock spread dogs; everything else is sent",
    "SHARP ALERTS - NBA unders": "STEAM alerts, NBA, UNDER side",
    "BOARD V4 (reg 7) - LIVE": "Bets Board v3 PLAY call that a second book confirmed at alert time ($10k, same game, "
                               "market, side and line); graded at the best executable venue's after-fee price at alert time",
    "BOARD V4 (reg 7) - shadow": "every Bets Board v3 PLAY call, confirmed or not (the pre-Nov-17 live rule)",
    "BOARD v2": "v2 PLAY calls from the frozen call log (superseded Nov 6, history only)",
    "EXCHANGE MISPRICE": "a SENT sharp alert offered by an exchange at >= +2% EV vs Pinnacle fair, from Nov 3",
    "LATE UNDER": "first sharp signal on a game's total when it is an UNDER at Hard Rock priced better than Pinnacle's fair "
                  "(edge > 0). Filter found Dec 24 AFTER looking at the data; only the FORWARD line counts",
    "MISPRICE 4-12H": "EXCHANGE MISPRICE signals sent 4 to under 12 hours before the start - the ones pushed to Peter's phone. "
                      "Window chosen Dec 22 AFTER looking at the data; only the FORWARD line counts",
    "CBB KALSHI UNDERDOGS": "every graded STEAM (sharp) alert in NCAAB whose PRICING book is Kalshi and whose bet is a SPREAD "
                            "underdog (the bet's line is +points); moneylines excluded; one observation per game, legs summed; "
                            "after-fee alert price. Defined Dec 22 AFTER looking at the data (Muse/GPT cut, 43 games) - the "
                            "record before Dec 22 21:30 UTC proves arithmetic, not edge; only the FORWARD line counts",
    "BM1": "every BM1 board-move trigger at the Hard Rock trigger price, bet or not",
    "12K": "every registered 12K NFL print ($12k moneyline depth on three books), graded at the print's moneyline price",
    "HR1": "Peter's Hard Rock HR1 bets from Muse's tracker (manual)",
    "STREET VALUE": "Street Value picks from Muse's tracker (manual)",
    "PETER - FEED PLAYS": "Peter's manual bets with a feed alert on the same game+market+side before the bet",
    "SLOW-HR": "Type P moneyline Hard Rock dogs, EV >= +2%, not LATE, first sighting",
    "DOG BAND": "SLOW-HR dogs priced +100 to +299, from Nov 7",
}

# Forward-only start = the date the rule's record began (each source's own documented start). None = no documented
# registration; forward is then not separable from the whole record and is shown as such, never invented.
REG_START = {
    "SOLO": "2026-11-02T05:00:00Z", "PULL_FADE": "2026-11-02T05:00:00Z", "ML_STAY": "2026-11-02T05:00:00Z",
    "BOARD V4 (reg 7) - LIVE": "2026-11-17T17:40:00Z", "EXCHANGE MISPRICE": "2026-11-03T05:00:00Z",
    "STEAM": "2026-10-17T04:00:00Z", "SHARP ALERTS - sent to phone": "2026-10-17T04:00:00Z",
    "LIQ-SMALL": "2026-11-11T05:00:00Z", "LIQ-BOT": "2026-11-11T05:00:00Z",   # first scored as registered entries (SCORECARD.md, 11 Nov)
    "12K": "2026-11-28T05:00:00Z", "BM1": "2026-12-06T05:00:00Z",
    "LATE UNDER": "2026-12-24T13:44:00Z",   # Dec 24 (Peter): Telegram alert turned on
    "MISPRICE 4-12H": "2026-12-22T21:30:00Z",   # Dec 24 (Peter): the alerted window as its own line
    "CBB KALSHI UNDERDOGS": "2026-12-22T21:30:00Z",   # Dec 22: post-hoc cut, forward record starts at definition
}

# Which logged prices are RAW venue prices (no fee) - for these, executable after-fee ROI re-prices each play through
# exchange_lag.eff at its own venue. Everything else is already after fees (sharp feed price_after_fee, Board V4's
# executable price, live fills) and its executable ROI is the same figure.
RAW_PRICE = ("LIQ-SMALL", "LIQ-BOT", "LIQ - NBA UNDER", "SOLO", "PULL_FADE", "ML_STAY", "BOARD V4 (reg 7) - shadow", "BOARD v2")

# The job that writes each record, for last successful / next scheduled run.
PRODUCER = [("LIQ", "liquidity-monitor.yml"), ("BOARD", "bets-board.yml"), ("SOLO", "bets-board.yml"),
            ("PULL_FADE", "bets-board.yml"), ("ML_STAY", "bets-board.yml"), ("STEAM", "sharp-monitor.yml"),
            ("SHARP", "sharp-monitor.yml"), ("EXCHANGE MISPRICE", "sharp-monitor.yml"), ("MISPRICE", "sharp-monitor.yml"), ("LATE UNDER", "sharp-monitor.yml"), ("BM1", "board-move.yml"),
            ("12K", "liquidity-monitor.yml"), ("live fills", "executor-dry-run.yml"), ("HR1", "tracker-export"),
            ("STREET VALUE", "tracker-export"), ("PETER", "tracker-export"), ("SLOW-HR", "sharp-monitor.yml"),
            ("DOG BAND", "sharp-monitor.yml")]

ARCHIVED = [
    "Money research H1-H11 (Kalshi executed money, 480 cells): walk-forward -4.0% n4,425; H11 at exact prices negative in every league (Dec 16)",
    "#1 Kalshi maker vs taker: profit came from modelled strike fairs; exact-strike fills negative (Dec 16)",
    "#3 news lag, #8 NBA back-to-backs, #9 CBB big favorites/dogs, #10 CBB big line moves, #6 fade Kalshi spikes (Dec 16)",
    "#5 early Pinnacle moves except NCAAB totals; NCAAB big money -> ML (three longshots) (Dec 16)",
    "EV study triggers A / A-qualifying / B / M / MK (CLEAR FAIL, Nov 11); NCAAB openers (Nov 11); Early Board (Dec 9)",
]


def key_for(label, table):
    best = None
    for k in table:
        if label.startswith(k) or k in label:
            if best is None or len(k) > len(best):
                best = k
    return best


def _dec(am):
    am = float(am)
    return 1 + (am / 100 if am > 0 else 100 / -am)


def exec_units(p, eff):
    """1u at the play's own venue after fees. None when the play carries no price or venue."""
    if p.get("am") is None or not p.get("venue") or eff is None:
        return None
    try:
        d = eff(str(p["venue"]).lower().replace("novig", "novig.us").replace("novig.us.us", "novig.us"), _dec(p["am"]), when=p.get("ts"))
    except Exception:
        return None
    u = p.get("units") or 0.0
    return 0.0 if u == 0 else ((d - 1) if u > 0 else -1.0)


def max_drawdown(units):
    peak = cur = dd = 0.0
    for u in units:
        cur += u
        peak = max(peak, cur)
        dd = min(dd, cur - peak)
    return dd, cur - peak     # (max drawdown, current drawdown), both <= 0


def win(obs):
    """n, record, ROI % (1u flat, so units per play x 100), certified CLV mean and count."""
    if not obs:
        return None
    u = [o["units"] for o in obs]
    w = sum(1 for x in u if x > 0)
    l_ = sum(1 for x in u if x < 0)
    c = [o["clv"] for o in obs if o.get("clv") is not None]
    return {"n": len(obs), "rec": f"{w}-{l_}" + (f"-{len(u) - w - l_}" if len(u) - w - l_ else ""),
            "roi": 100 * sum(u) / len(u), "clv": (sum(c) / len(c)) if c else None, "nc": len(c)}


def trend(obs):
    """Bounded: the last 25 against the 75 before them. IMPROVING / DETERIORATING only when the gap exceeds one
    standard error of the difference; this is a direction, not a significance test."""
    if len(obs) < 50:
        return "INSUFFICIENT EVIDENCE", None
    a = [o["units"] for o in obs[-25:]]
    b = [o["units"] for o in obs[-100:-25]]
    ma, mb = sum(a) / len(a), sum(b) / len(b)
    va = sum((x - ma) ** 2 for x in a) / max(1, len(a) - 1)
    vb = sum((x - mb) ** 2 for x in b) / max(1, len(b) - 1)
    se = math.sqrt(va / len(a) + vb / len(b))
    d = ma - mb
    st = "IMPROVING" if d > se else ("DETERIORATING" if d < -se else "STABLE")
    return st, (d * 100, se * 100)


def weekly(obs, weeks=6, now=None):
    now = now or datetime.now(timezone.utc)
    out = []
    for i in range(weeks - 1, -1, -1):
        a = now - timedelta(days=7 * (i + 1))
        b = now - timedelta(days=7 * i)
        n = sum(1 for o in obs if a.isoformat() <= _iso(o["ts"]) < b.isoformat())
        out.append(n)
    return out


def _iso(ts):
    try:
        return datetime.fromisoformat(str(ts).replace("Z", "+00:00")).astimezone(timezone.utc).isoformat()
    except ValueError:
        return str(ts)


def runs_info(wf):
    """(last successful run UTC, schedule text) from the Actions API; ('-', reason) when unreadable."""
    if wf == "tracker-export":
        return "Muse's nightly tracker export (~00:30 UTC)", "nightly"
    try:
        p = subprocess.run(["gh", "api", f"repos/{os.environ.get('GITHUB_REPOSITORY', 'faros4life/sharp-monitor')}/actions/workflows/{wf}/runs?status=success&per_page=1",
                            "--jq", ".workflow_runs[0].updated_at"], capture_output=True, text=True, timeout=60)
        last = (p.stdout or "").strip() or "-"
    except Exception as e:
        last = f"unreadable ({type(e).__name__})"
    try:
        y = open(f".github/workflows/{wf}").read()
        crons = [ln.split("cron:")[1].split("#")[0].strip().strip('"') for ln in y.splitlines() if "cron:" in ln]
    except OSError:
        crons = []
    return last, next_run(crons)


def next_run(crons, now=None):
    """Next firing of the simplest cron forms used here (minute lists/steps, hour lists/steps, * day fields).
    GitHub's cron is unreliable in this repo; most producers are dispatched every 5-10 min from outside."""
    now = (now or datetime.now(timezone.utc)).replace(second=0, microsecond=0)
    def field(f, lo, hi):
        vals = set()
        for part in f.split(","):
            step = 1
            if "/" in part:
                part, step = part.split("/")
                step = int(step)
            if part in ("*", ""):
                a, b = lo, hi
            elif "-" in part:
                a, b = map(int, part.split("-"))
            else:
                a = b = int(part)
                if step > 1:
                    b = hi
            vals.update(range(a, b + 1, step))
        return vals
    best = None
    for c in crons:
        try:
            mi, hr, dom, mon, dow = c.split()
            M, H = field(mi, 0, 59), field(hr, 0, 23)
            D = field(dow, 0, 6) if dow != "*" else None
        except Exception:
            continue
        t = now + timedelta(minutes=1)
        for _ in range(60 * 24 * 8):
            if t.minute in M and t.hour in H and (D is None or ((t.weekday() + 1) % 7) in D):
                best = t if best is None or t < best else best
                break
            t += timedelta(minutes=1)
    return (best.strftime("%Y-%m-%d %H:%M UTC") + " (GitHub cron; external dispatch usually sooner)") if best else "no cron (dispatched)"


def build(entries, eff=None, now=None, runs=runs_info):
    """entries: [{label, basis, plays}] exactly as last50_report.run() saw them (bettable plays). Returns (lines, rows)."""
    now = now or datetime.now(timezone.utc)
    L, rows, cards = [], [], []
    for e in entries:
        games, _x = VC.collapse_games(e["plays"])
        if not games:
            continue
        label = e["label"]
        tk = key_for(label, TRIGGERS)
        raw = key_for(label, {k: 1 for k in RAW_PRICE}) is not None
        # executable after-fee units per game: each leg re-priced at its venue, summed like collapse_games does
        ex = {}
        if raw and eff is not None:
            for p in e["plays"]:
                u = exec_units(p, eff)
                if u is None or p.get("units") is None or not p.get("ts"):
                    continue
                ex[str(p.get("game"))] = ex.get(str(p.get("game")), 0.0) + u
        reg = REG_START.get(key_for(label, REG_START) or "")
        fwd = [o for o in games if reg and _iso(o["ts"]) >= _iso(reg)]
        h = len(games) // 2
        W = {k: win(v) for k, v in (("L10", games[-10:]), ("L25", games[-25:]), ("L50", games[-50:]),
                                     ("L100", games[-100:]), ("ALL", games), ("H1", games[:h]), ("H2", games[h:]))}
        if raw and ex:
            xs = [ex[o["game"]] for o in games if o["game"] in ex]
            xr = 100 * sum(xs) / len(xs) if xs else None
            x50 = [ex[o["game"]] for o in games[-50:] if o["game"] in ex]
            xr50 = 100 * sum(x50) / len(x50) if x50 else None
            exs = f"executable after-fee ROI ALL {xr:+.1f}% (n{len(xs)}), L50 {xr50:+.1f}% - re-priced at each play's venue fee; fill at the logged price is ASSUMED, depth not verified"
        elif raw:
            exs = "executable after-fee ROI UNAVAILABLE (no venue on the logged rows)"
        else:
            exs = "executable after-fee ROI = the ROI above (logged price is already after fees" + (
                "; actual fills" if e["basis"] == "fill" else "; fill at that price is ASSUMED") + ")"
        dd, cur = max_drawdown([o["units"] for o in games])
        st, td = trend(games)
        wk = weekly(games, now=now)
        prod = next((wf for k, wf in PRODUCER if k.lower() in label.lower()), None)
        last_ok, nxt = runs(prod) if prod else ("-", "-")
        newest = games[-1]["ts"]
        lead_ok = sum(1 for p in e["plays"] if (p.get("lead_min") or 0) > 0)
        cards.append((label, W, st))
        L.append("")
        L.append(f"{label}  [{e['basis']} basis]")
        L.append(f"  TRIGGER: {TRIGGERS.get(tk, 'not documented in research_scorecard.TRIGGERS')}")
        def fmt(k):
            w = W[k]
            if not w:
                return f"{k} -"
            c = f"CLV {w['clv']:+.2f}% ({w['nc']}/{w['n']})" if w["clv"] is not None else f"CLV - (0/{w['n']})"
            return f"{k} n{w['n']} {w['rec']} ROI {w['roi']:+.1f}% {c}"
        for k in ("L10", "L25", "L50", "L100"):
            L.append("  " + fmt(k))
        L.append("  " + fmt("ALL") + " | " + fmt("H1") + " | " + fmt("H2"))
        L.append(f"  {exs}")
        fw = win(fwd)
        L.append(f"  FORWARD since {reg[:10]}: " + (fmt_w(fw) if fw else "no games yet") if reg else
                 "  FORWARD: no documented registration date - the whole record is shown; not split")
        L.append(f"  weekly volume (games, oldest->newest, last 6 weeks): {wk} | max drawdown {dd:+.1f}u, now {cur:+.1f}u from peak")
        L.append(f"  TREND: {st}" + (f" (last 25 minus the 75 before: {td[0]:+.1f} pts ROI, 1 SE {td[1]:.1f})" if td else " (fewer than 50 games)"))
        L.append(f"  prospective: newest selection {newest[:16]}Z; {lead_ok}/{len(e['plays'])} selections timestamped before start"
                 f" | producer {prod or '-'}: last success {last_ok}; next {nxt}")
        rows.append({"label": label, "basis": e["basis"], "n": W["ALL"]["n"], "roi_all": round(W["ALL"]["roi"], 2),
                     "roi_h1": round(W["H1"]["roi"], 2) if W["H1"] else None, "roi_h2": round(W["H2"]["roi"], 2) if W["H2"] else None,
                     **{f"roi_{k.lower()}": round(W[k]["roi"], 2) for k in ("L10", "L25", "L50", "L100")},
                     "clv_all": None if W["ALL"]["clv"] is None else round(W["ALL"]["clv"], 3), "clv_n": W["ALL"]["nc"],
                     "max_dd_u": round(dd, 2), "trend": st, "newest": newest})
    # ranking: lower 95% bound of units/play over the last 50 games (day-clustered), alert and fill basis alike
    rank = []
    for e in entries:
        games, _x = VC.collapse_games(e["plays"])
        if len(games) >= 50:
            s = VC.stats(games[-50:])
            rank.append((s["lo"] if s["lo"] is not None else -9, e["label"], s))
    rank.sort(reverse=True)
    head = [f"DAILY RESEARCH SCORECARD - {now.strftime('%Y-%m-%d %H:%M UTC')} (reporting only; labels change only at the Monday review)",
            "1u flat; ROI = units per play x 100; CLV = certified economic CLV vs Pinnacle's no-vig close, (certified/games).",
            "Distinct games: one observation per game (legs summed), chronological. Archived failures are listed separately at the end.",
            "", "FIVE STRONGEST RIGHT NOW (last 50 games, ranked by the LOWER 95% bound of units/play; all still UNPROVEN unless VERDICTS says otherwise):"]
    for lo, label, s in rank[:5]:
        tr = next((c[2] for c in cards if c[0] == label), "-")
        head.append(f"  {label}: L50 {s['units_per_play']*100:+.1f}% [{s['lo']*100:+.1f}, {s['hi']*100:+.1f}] | trend {tr}")
    tail = ["", "ARCHIVED - failed, closed, not re-run:"] + [f"  - {a}" for a in ARCHIVED]
    return head + L + tail, rows


def fmt_w(w):
    c = f"CLV {w['clv']:+.2f}% ({w['nc']}/{w['n']})" if w["clv"] is not None else f"CLV - (0/{w['n']})"
    return f"n{w['n']} {w['rec']} ROI {w['roi']:+.1f}% {c}"


FIELDS = ["label", "basis", "n", "roi_all", "roi_h1", "roi_h2", "roi_l10", "roi_l25", "roi_l50", "roi_l100", "clv_all", "clv_n",
          "max_dd_u", "trend", "newest"]
