#!/usr/bin/env python3
"""
TWIN MONEY - NFL, PAPER ONLY (Dec 20, 2026; Peter: "send me the alert on telegram 50k 25k" / "Let's name it something").

Rule (fixed, as replayed Dec 20 - no more tweaking): an NFL pregame side gets $50k+ of new money on one exchange AND
$25k+ on a second exchange (same game, same market, same side and line, the liquidity monitor's own matching). The
alert fires once, the moment the second exchange completes it.

Replay Oct 22 - Dec 19 (our liquidity alerts; Kalshi, Novig, ProphetX; prices before fee): 64 bets, 42-22,
+11.0% +/- 10.5, both halves positive. NOT proven: one standard error from zero, several versions were tried.

What it does after each liquidity-monitor run (its own step, continue-on-error): reads this run's liquidity/alerts.json,
finds newly completed TWIN MONEY sides, sends one PAPER ONLY note to Telegram (+ ntfy copy), and logs each fire to the
private registry (twin/fired.json) with price and venue so it can be graded on ROI. No order path; nothing here can
place a bet. Public log: counts only.
"""
import hashlib
import json
import os
import sys
from datetime import datetime, timedelta, timezone

import liquidity_monitor as lm

LEAGUE = "NFL"
MIN_EACH = 25e3        # an exchange counts at $25k+ of new money in one alert
MIN_TOP = 50e3         # ... and one of the two must have $50k+
FRESH_S = 30 * 60      # only a side completed in the last 30 minutes alerts (older completions are logged silently)
LOOKBACK_S = 48 * 3600
FIRED = "twin/fired.json"
REPLAY = "Replay: 64 bets, 42-22, +11.0% ± 10.5 (both halves positive) - NOT proven."


def ts(s):
    try:
        return datetime.fromisoformat(str(s).replace("Z", "+00:00")).timestamp()
    except Exception:
        return None


def american(p):
    if not p or not 0 < p < 1:
        return "—"
    return f"{-100 * p / (1 - p):.0f}" if p >= 0.5 else f"+{100 * (1 - p) / p:.0f}"


def candidates(alerts, now_s):
    """NFL pregame alerts of $25k+ new money from the last 48 hours, oldest first."""
    out = []
    for a in alerts:
        if a.get("league") != LEAGUE or a.get("artifact") or not a.get("teams") or a.get("side") is None:
            continue
        t, st = ts(a.get("alerted_utc")), ts(a.get("start_utc"))
        if t is None or st is None or t >= st or st <= now_s or now_s - t > LOOKBACK_S:
            continue
        if (a.get("new_money") or 0) < MIN_EACH:
            continue
        out.append(a)
    return sorted(out, key=lambda a: a["alerted_utc"])


def completions(alerts):
    """Each side whose per-exchange new money reached $50k on one exchange and $25k on another: the alert that
    completed it, plus the per-exchange maximums at that moment."""
    groups = []
    for a in alerts:
        for g in groups:
            r = g["rep"]
            if r["market"] != a["market"]:
                continue
            how = lm.same_game(r, a)
            if how and lm.same_side(r, a, how):
                g["rows"].append(a)
                break
        else:
            groups.append({"rep": a, "rows": [a]})
    out = []
    for g in groups:
        best = {}
        for a in g["rows"]:
            best[a["book"]] = max(best.get(a["book"], 0.0), a["new_money"])
            vals = sorted(best.values(), reverse=True)
            if len(vals) >= 2 and vals[0] >= MIN_TOP and vals[1] >= MIN_EACH:
                out.append({"rep": g["rep"], "at": a, "books": dict(best)})
                break
    return out


def opposite(a, b):
    """b is the other side of a's market (spreads: the mirrored line; totals: the same total)."""
    if a["market"] != b["market"]:
        return False
    how = lm.same_game(a, b)
    if not how or lm.same_side(a, b, how, check_line=False):
        return False
    if a["market"] in ("spread", "total"):
        la, lb = a.get("line"), b.get("line")
        if la is None or lb is None:
            return False
        return abs((la + lb) if a["market"] == "spread" else (la - lb)) < 1e-9
    return True


def mark_conflicts(comps):
    """Dec 20 replay: the rule fired BOTH sides of two games this week. Flag it in the note instead of hiding it."""
    for c in comps:
        c["conflict"] = any(o is not c and opposite(c["rep"], o["rep"]) for o in comps)
    return comps


def key_of(c):
    r = c["rep"]
    raw = f'{r.get("league")}|{r.get("date")}|{"/".join(sorted(r.get("teams") or []))}|{r["market"]}|{r.get("side")}|{r.get("line")}'
    return hashlib.sha1(raw.encode()).hexdigest()[:16]


def note(c):
    a, r = c["at"], c["rep"]
    st = datetime.fromtimestamp(ts(a["start_utc"]), timezone.utc).astimezone(lm.ET).strftime("%a %-I:%M %p ET")
    side = a.get("side_label") or r.get("side_label") or str(r.get("side"))
    books = " · ".join(f"{b.replace('_', ' ').title()} ${v / 1e3:.0f}k" for b, v in
                       sorted(c["books"].items(), key=lambda kv: -kv[1]))
    p = a.get("best_price")
    venue = (a.get("best_price_book") or a.get("book") or "").replace("_", " ").title()
    price = f"{american(p)} {venue} ({100 * p:.1f}% implied, before fee)" if p and 0 < p < 1 else "price not read"
    return (f"TWIN MONEY - PAPER ONLY (no bet placed)\n"
            f"{side} - {a.get('game')}\n"
            f"{st} · {a['market']}\n"
            f"New money: {books}\n"
            f"Best price now: {price}\n"
            + ("WARNING: the OTHER side of this market also has TWIN MONEY - conflicting signal.\n" if c.get("conflict") else "")
            + f"{REPLAY}")


def main(path=None):
    now_s = lm.now_utc().timestamp()
    try:
        with open(path or os.path.join(lm.OUT_DIR, "alerts.json")) as f:
            al = json.load(f)
        al = al if isinstance(al, list) else al.get("alerts") or []
    except Exception as ex:
        print(f"twin money: alerts unreadable ({type(ex).__name__})")
        return 1
    import registry
    fired, why = registry.read_json(FIRED)
    if fired is None and why == "http 404":
        fired = {}
    if not isinstance(fired, dict):
        print(f"twin money: fired log unreadable ({why}) - no alerts this run (never double-send)")
        return 1
    comps = mark_conflicts(completions(candidates(al, now_s)))
    sent = silent = failed = 0
    for c in comps:
        k = key_of(c)
        if k in fired:
            continue
        a = c["at"]
        fresh = now_s - ts(a["alerted_utc"]) <= FRESH_S
        rec = {"fired_utc": datetime.now(timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ"), "alert_utc": a["alerted_utc"],
               "start_utc": a["start_utc"], "game": a.get("game"), "market": a["market"],
               "side": a.get("side_label"), "line": a.get("line"), "books": {b: round(v) for b, v in c["books"].items()},
               "price": a.get("best_price"), "venue": a.get("best_price_book") or a.get("book"), "notified": False,
               "conflict": bool(c.get("conflict")),
               "fresh": fresh}
        if fresh:
            try:
                import executor as ex
                t, n = ex.tg_push("TWIN MONEY - PAPER ONLY", note(c))
            except Exception:
                t = n = False
            rec["notified"] = bool(t or n)
            rec["telegram"], rec["ntfy"] = bool(t), bool(n)
            if not (t or n):
                failed += 1
                continue          # not logged: the next run (inside the 30-minute window) tries again
            sent += 1
        else:
            silent += 1
        fired[k] = rec
    cutoff = (datetime.now(timezone.utc) - timedelta(days=120)).strftime("%Y-%m-%d")
    for k in [k for k, v in fired.items() if (v.get("start_utc") or "9")[:10] < cutoff]:
        del fired[k]
    ok = registry.put_json(FIRED, fired, message="twin money") if (sent or silent or failed) else True
    print(f"twin money: {len(comps)} completed sides in window, {sent} alerts sent, {failed} not delivered, "
          f"{silent} logged without alert (completed >30 min ago); log write {'ok' if ok else 'FAILED'}")
    return 0 if ok and not failed else 1


if __name__ == "__main__":
    sys.exit(main(sys.argv[1] if len(sys.argv) > 1 else None))
