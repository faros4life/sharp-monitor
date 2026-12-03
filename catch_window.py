#!/usr/bin/env python3
"""
CATCH-WINDOW LOGGER (Dec 3, 2026; Peter yes, FAST option; Muse spec "catch-window logging"). PAPER ONLY: it logs and
measures, it never alerts, never places, never cancels. The live decision (incl. T-30 vs tip expiry, cancel-on-move) is
Peter's at the Dec 7 review.

Scope: OUR games only - every signal we pushed (alerts.json rows sent to the phone or pushed as HR1), every bot order in
the registry and every manual bet Peter logged - in the last WINDOW_MIN minutes before tip. Inside that window it re-reads
Pinnacle and every venue for those games every POLL_S seconds (The Odds API, eventIds-filtered, 1 credit per market).

For each (our signal x venue) it logs an EVENT whenever the venue's gettable price (after its fee) for OUR side at OUR line
is fair-or-better against Pinnacle no-vig fair at that line (own two-sided Pinnacle quote = "observed", else Pinnacle's
main line walked with half_point_value = "walk"):
  kind STALE = the event opened on a poll where Pinnacle's fair for our side rose and the venue's price did not move;
  kind TOUCH = any other opening. Recorded: open/close time, duration in seconds (poll resolution POLL_S), edge_fair at
  open and max (points of probability), venue + Pinnacle prices, how it ENDED (venue_moved / pinnacle_moved_away /
  tip), and whether a resting bid at our alert price would have been live: current rules (expiry T-30) vs SHADOW (tip).
AGAINST records: each poll where Pinnacle's fair for our side FALLS by >= AGAINST_PTS, with size, and how many seconds
until each venue followed (its implied probability for our side rose), or "never" by tip.

State + events: catchwin/events.jsonl (append only) and catchwin/state.json, committed by the workflow (prices and
public signals only - no stakes, no account data). Credits are counted per ET day so the burn is visible from day one.
Daily readout (private email, once a day): events per venue, median duration, median edge at open, % catchable by a
current-rules bid vs only by the shadow (tip) bid, and the day's credit burn. The log prints counts only.
"""
import json
import os
import smtplib
import statistics as S
import time
from datetime import datetime, timedelta, timezone
from email.mime.text import MIMEText

import sharp_monitor as sm

ET = sm.ET
WINDOW_MIN = float(os.environ.get("CW_WINDOW_MIN", "") or "60")
POLL_S = float(os.environ.get("CW_POLL_S", "") or "45")
RUN_MIN = float(os.environ.get("CW_RUN_MIN", "") or "14")
AGAINST_PTS = float(os.environ.get("CW_AGAINST_PTS", "") or "0.5")
CREDIT_FLOOR = int(os.environ.get("CW_CREDIT_FLOOR", "") or "200000")   # never poll below this many credits left
DIR = "catchwin"
EVENTS, STATE = os.path.join(DIR, "events.jsonl"), os.path.join(DIR, "state.json")
SPORT_KEY = {"NBA": "basketball_nba", "NFL": "americanfootball_nfl", "NCAAF": "americanfootball_ncaaf",
             "NCAAB": "basketball_ncaab", "CBB": "basketball_ncaab", "NHL": "icehockey_nhl"}
VENUES = ("novig", "prophetx", "kalshi", "polymarket_us", "hardrockbet_fl")
MARKET = {"spr": "spreads", "tot": "totals", "ml": "h2h"}


def now_utc():
    return datetime.now(timezone.utc)


def tp(s):
    try:
        d = datetime.fromisoformat(str(s).replace("Z", "+00:00"))
        return d if d.tzinfo else d.replace(tzinfo=timezone.utc)
    except Exception:
        return None


def iso(d):
    return d.astimezone(timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ")


def parse_bet(bet, kind):
    """(side, point) from 'Team Name -3.5 (-110)' / 'Under 225.5 (-110)' / 'Team ML (+120)'."""
    b = (bet or "").split(" (")[0].strip()
    if kind == "tot":
        w = b.split()
        try:
            return w[0].capitalize(), float(w[1])
        except Exception:
            return None, None
    parts = b.rsplit(" ", 1)
    if kind == "ml":
        return (parts[0] if len(parts) == 2 and parts[1].upper() in ("ML", "MONEYLINE") else b), None
    try:
        return parts[0], float(parts[1])
    except Exception:
        return None, None


def signals(now, st=None):
    """Our signals with tip inside the window (or within the next poll run). One per game + market + side."""
    out = {}

    def add(src, label, game, kind, side, point, start, alert_af):
        st = tp(start)
        if not st or not side or kind not in MARKET or label not in SPORT_KEY:
            return
        if not (now - timedelta(minutes=1) <= st <= now + timedelta(minutes=WINDOW_MIN + RUN_MIN + 1)):
            return
        k = f"{label}|{game}|{kind}|{side}|{point}"
        out.setdefault(k, {"id": k, "src": src, "label": label, "game": game, "kind": kind, "side": side,
                           "point": point, "start": iso(st), "alert_af": alert_af})

    try:
        for a in json.load(open("alerts.json")).get("alerts", []):
            if a.get("sent_to_phone") or a.get("hr1_pushed"):
                side, pt = parse_bet(a.get("bet"), a.get("kind"))
                add("alert", a.get("sport"), a.get("game"), a.get("kind"), side,
                    a.get("point") if a.get("point") is not None else pt, a.get("start_utc"), a.get("price_after_fee"))
    except Exception as x:
        print(f"alerts unreadable: {type(x).__name__}")
    try:
        import registry
        d = registry.load() or {}
        for o in d.get("orders") or []:
            if not o.get("live_order"):
                continue
            parts = str(o.get("key") or "").split("|")
            if len(parts) < 4:
                continue
            lab, game, mk, sd = parts[0], parts[1], parts[2], parts[3]
            kind = {"total": "tot", "spread": "spr", "moneyline": "ml"}.get(mk)
            side = sd.capitalize() if kind == "tot" else sd
            add("order", lab, game, kind, side, o.get("alert_line"), o.get("start_utc"), o.get("alert_price_after_fee"))
        for m in d.get("manual") or []:
            pl = tp(m.get("placed") or m.get("timestamp"))
            if not pl or now - pl > timedelta(hours=30):
                continue
            bet = m.get("bet") or ""
            kind = "tot" if bet.startswith(("Over", "Under")) else ("ml" if " ML" in bet else "spr")
            side, pt = parse_bet(bet, kind)
            # manual rows carry no start time: the first Odds API read of the game stores it (st["starts"])
            sid = f"{m.get('sport')}|{m.get('game')}|{kind}|{side}|{pt}"
            if ((st or {}).get("starts") or {}).get(sid) == "gone":
                continue
            known = tp(((st or {}).get("starts") or {}).get(sid))
            if known and not (now - timedelta(minutes=1) <= known <= now + timedelta(minutes=WINDOW_MIN + RUN_MIN + 1)):
                continue
            if m.get("sport") in SPORT_KEY and side:
                out.setdefault(sid, {"id": sid, "src": "manual", "label": m.get("sport"), "game": m.get("game"),
                                     "kind": kind, "side": side, "point": pt, "start": iso(known) if known else None,
                                     "alert_af": None})
    except Exception as x:
        print(f"registry unreadable: {type(x).__name__}")
    return list(out.values())


def norm_game(g):
    return sm._norm(g or "")


def fetch(sport_key, label, credits):
    """One eventIds-free odds read for a sport, our venues + Pinnacle. Returns (events, remaining)."""
    books = ",".join(["pinnacle"] + list(VENUES))
    mk = ",".join(dict.fromkeys(MARKET[k] for k in ("spr", "tot", "ml")))
    body, rem = sm.http_get(f"/sports/{sport_key}/odds", {"bookmakers": books, "markets": mk, "oddsFormat": "american"})
    credits["used"] += 3
    return body if isinstance(body, list) else [], rem


def quotes(ev):
    """{book: {market: [(name, point, price)]}}"""
    q = {}
    for bk in ev.get("bookmakers") or []:
        for m in bk.get("markets") or []:
            q.setdefault(bk["key"], {})[m["key"]] = [(o.get("name"), o.get("point"), o.get("price"))
                                                     for o in m.get("outcomes") or []]
    return q


def side_match(name, side, kind):
    if kind == "tot":
        return (name or "").lower() == (side or "").lower()
    return sm._norm(name or "") == sm._norm(side or "") or sm._norm(side or "").startswith(sm._norm(name or ""))


def our_price(q, book, sig):
    """(point, price) the book shows for our side; spreads/totals only at OUR exact line (else None)."""
    for name, pt, pr in (q.get(book) or {}).get(MARKET[sig["kind"]], []):
        if side_match(name, sig["side"], sig["kind"]):
            if sig["kind"] != "ml" and (pt is None or sig["point"] is None or abs(float(pt) - float(sig["point"])) > 1e-9):
                return None
            return pt, pr
    return None


def fair(q, sig):
    """(fair probability of our side at our line, basis) from Pinnacle."""
    outs = (q.get("pinnacle") or {}).get(MARKET[sig["kind"]], [])
    if len(outs) != 2:
        return None, "none"
    mine = [o for o in outs if side_match(o[0], sig["side"], sig["kind"])]
    other = [o for o in outs if o not in mine]
    if not mine or not other:
        return None, "none"
    (n1, p1, a1), (n2, p2, a2) = mine[0], other[0]
    pm, po = sm.am_to_prob(a1), sm.am_to_prob(a2)
    p = pm / (pm + po)
    if sig["kind"] == "ml" or p1 is None or abs(float(p1) - float(sig["point"])) < 1e-9:
        return p, "observed"
    kind = sig["kind"]
    pin_line, ours = float(p1), float(sig["point"])
    if kind == "tot":
        better = (ours < pin_line) if sig["side"].lower() == "over" else (ours > pin_line)
        v = sm.half_point_value(sig["label"], "tot", pin_line, ours, pin_line)
    else:
        better = ours > pin_line          # a spread number is better for its own side when it is higher
        v = sm.half_point_value(sig["label"], "spr", pin_line, ours, pin_line)
    return min(max(p + (v if better else -v), 0.01), 0.99), "walk"


def implied_af(price, book, label):
    return sm.am_to_prob(sm.net(price, book, label))


def append(rec):
    os.makedirs(DIR, exist_ok=True)
    with open(EVENTS, "a") as fh:
        fh.write(json.dumps(rec, separators=(",", ":")) + "\n")


def close_event(ev, t, how, st):
    ev.update(close_utc=iso(t), ended=how,
              duration_s=int((t - tp(ev["open_utc"])).total_seconds()), resolution_s=int(POLL_S))
    append({"type": "event", **ev})
    st["counts"]["events"] = st["counts"].get("events", 0) + 1


def poll_once(sigs, st, credits, now):
    by_sport = {}
    for s in sigs:
        by_sport.setdefault(SPORT_KEY[s["label"]], []).append(s)
    for sport_key, ss in by_sport.items():
        try:
            evs, rem = fetch(sport_key, ss[0]["label"], credits)
        except Exception as x:
            print(f"read failed {sport_key}: {type(x).__name__}")
            continue
        credits["remaining"] = rem
        idx = {norm_game(f"{e.get('away_team')} @ {e.get('home_team')}"): e for e in evs}
        for s in ss:
            e = idx.get(norm_game(s["game"]))
            if not e:
                if s["src"] == "manual":
                    st.setdefault("starts", {})[s["id"]] = "gone"   # not on the board any more: stop polling for it
                continue
            tip = tp(e.get("commence_time"))
            if tip:
                st.setdefault("starts", {})[s["id"]] = iso(tip)
            if not tip or not (now <= tip <= now + timedelta(minutes=WINDOW_MIN)):
                continue
            q = quotes(e)
            fp, basis = fair(q, s)
            if fp is None:
                continue
            key = s["id"]
            prev = st["last"].get(key, {})
            pin_rose = prev.get("fair") is not None and fp - prev["fair"] >= 0.0005
            drop = None if prev.get("fair") is None else 100 * (prev["fair"] - fp)
            if drop is not None and drop >= AGAINST_PTS:
                st["against"].append({"sig": key, "t": iso(now), "drop_pts": round(drop, 2), "tip": iso(tip),
                                      "venue_ip": {b: prev.get("ip", {}).get(b) for b in VENUES}, "followed": {}})
            cur_ip = {}
            for b in VENUES:
                pq = our_price(q, b, s)
                if not pq:
                    continue
                pt, pr = pq
                ip = implied_af(pr, b, s["label"])
                cur_ip[b] = ip
                edge = 100 * (fp - ip)
                ek = f"{key}|{b}"
                open_ev = st["open"].get(ek)
                venue_moved = prev.get("ip", {}).get(b) is not None and abs(ip - prev["ip"][b]) > 1e-6
                if edge >= 0:
                    if not open_ev:
                        alert_ok = None
                        if s.get("alert_af") is not None:
                            alert_ok = sm.net(pr, b, s["label"]) >= float(s["alert_af"]) - 1e-9
                        st["open"][ek] = {
                            "sig": key, "src": s["src"], "league": s["label"], "game": s["game"], "market": s["kind"],
                            "side": s["side"], "line": s["point"], "venue": b, "kind": "STALE" if (pin_rose and not venue_moved) else "TOUCH",
                            "open_utc": iso(now), "tip_utc": iso(tip), "mins_to_tip": round((tip - now).total_seconds() / 60, 1),
                            "venue_price": pr, "venue_after_fee": round(sm.net(pr, b, s["label"]), 1),
                            "pin": (q.get("pinnacle") or {}).get(MARKET[s["kind"]]), "fair": round(fp, 4), "fair_basis": basis,
                            "edge_open_pts": round(edge, 2), "edge_max_pts": round(edge, 2),
                            "alert_after_fee": s.get("alert_af"), "alert_price_reached": alert_ok,
                            "bid_live_current_rules": bool(alert_ok) and now <= tip - timedelta(minutes=30),
                            "bid_live_shadow_tip": bool(alert_ok) and now <= tip}
                    else:
                        open_ev["edge_max_pts"] = round(max(open_ev["edge_max_pts"], edge), 2)
                elif open_ev:
                    close_event(st["open"].pop(ek), now, "venue_moved" if venue_moved else "pinnacle_moved_away", st)
            for ag in st["against"]:
                if ag["sig"] != key:
                    continue
                for b, ip in cur_ip.items():
                    base = ag["venue_ip"].get(b)
                    if b not in ag["followed"] and base is not None and ip > base + 1e-6:
                        ag["followed"][b] = int((now - tp(ag["t"])).total_seconds())
            st["last"][key] = {"fair": fp, "ip": cur_ip, "tip": iso(tip)}


def sweep_tips(st, now):
    """Close everything whose game has tipped."""
    for ek in list(st["open"]):
        ev = st["open"][ek]
        if tp(ev["tip_utc"]) <= now:
            close_event(st["open"].pop(ek), tp(ev["tip_utc"]), "tip", st)
    keep = []
    for ag in st["against"]:
        if tp(ag["tip"]) <= now:
            append({"type": "against", **ag, "never_followed": [b for b in ag["venue_ip"] if ag["venue_ip"][b] is not None
                                                                and b not in ag["followed"]]})
            st["counts"]["against"] = st["counts"].get("against", 0) + 1
        else:
            keep.append(ag)
    st["against"] = keep
    st["starts"] = {k: v for k, v in (st.get("starts") or {}).items() if v == "gone" or (tp(v) and tp(v) > now - timedelta(days=2))}
    st["last"] = {k: v for k, v in st["last"].items() if tp(v.get("tip")) and tp(v["tip"]) > now - timedelta(hours=2)}


def readout(st, now):
    """Once a day after 9 AM ET: the previous ET day's events, privately by email."""
    day = (now.astimezone(ET) - timedelta(days=1)).date().isoformat()
    if now.astimezone(ET).hour < 9 or st.get("readout_day") == day:
        return
    ev = []
    try:
        for line in open(EVENTS):
            r = json.loads(line)
            if tp(r.get("open_utc") or r.get("t") or "") and tp(r.get("open_utc") or r.get("t")).astimezone(ET).date().isoformat() == day:
                ev.append(r)
    except FileNotFoundError:
        pass
    E = [r for r in ev if r["type"] == "event"]
    A = [r for r in ev if r["type"] == "against"]
    L = [f"CATCH-WINDOW READOUT (paper only) - {day} ET, last {int(WINDOW_MIN)} min before tip, polls every {int(POLL_S)} s", ""]
    if not E:
        L.append("No fair-or-better events on our games. A dead window is also an answer.")
    for v in sorted({r["venue"] for r in E}):
        R = [r for r in E if r["venue"] == v]
        L.append(f"{v}: {len(R)} events (STALE {sum(r['kind'] == 'STALE' for r in R)}, TOUCH {sum(r['kind'] == 'TOUCH' for r in R)}) | "
                 f"median open {S.median(r['duration_s'] for r in R)} s | median edge at open {S.median(r['edge_open_pts'] for r in R):+.2f} pts | "
                 f"current-rules bid live {sum(r['bid_live_current_rules'] for r in R)} | shadow-only (tip expiry) "
                 f"{sum(r['bid_live_shadow_tip'] and not r['bid_live_current_rules'] for r in R)} | ended: "
                 + ", ".join(f"{k} {sum(r['ended'] == k for r in R)}" for k in ('venue_moved', 'pinnacle_moved_away', 'tip')))
    L += ["", f"Pinnacle moves against our side (>= {AGAINST_PTS} pts): {len(A)}"]
    for r in A[:40]:
        L.append(f"  {r['sig']} {r['t']} drop {r['drop_pts']:+.2f} pts | followed after (s): {r['followed'] or '-'} | never: {r['never_followed'] or '-'}")
    c = st.get("credits_by_day", {}).get(day)
    L += ["", f"Odds API credits used by this logger on {day}: {c if c is not None else 'n/a'}; remaining at last read: {st.get('credits_left')}"]
    body = "\n".join(L)
    try:
        user, pw = os.environ["GMAIL_ADDRESS"], os.environ["GMAIL_APP_PASSWORD"]
        to = os.environ.get("EMAIL_TO") or user
        msg = MIMEText(body, "plain", "utf-8")
        msg["Subject"], msg["From"], msg["To"] = f"Bets VALUE LAB - CATCH-WINDOW READOUT {day}", user, to
        with smtplib.SMTP_SSL("smtp.gmail.com", 465, timeout=60) as s:
            s.login(user, pw)
            s.sendmail(user, [to], msg.as_string())
        st["readout_day"] = day
    except Exception as x:
        print(f"readout email failed: {type(x).__name__}")


def main():
    os.makedirs(DIR, exist_ok=True)
    try:
        st = json.load(open(STATE))
    except Exception:
        st = {}
    for k, v in (("open", {}), ("against", []), ("last", {}), ("counts", {}), ("credits_by_day", {})):
        st.setdefault(k, v)
    t0 = now_utc()
    credits = {"used": 0, "remaining": None}
    polls = 0
    while True:
        now = now_utc()
        sweep_tips(st, now)
        sigs = signals(now, st)
        live = [s for s in sigs if s["start"] is None or tp(s["start"]) <= now + timedelta(minutes=WINDOW_MIN)]
        if live and (credits["remaining"] is None or credits["remaining"] > CREDIT_FLOOR):
            poll_once(live, st, credits, now)
            polls += 1
        if now - t0 >= timedelta(minutes=RUN_MIN):
            break   # each run covers RUN_MIN minutes, then the workflow starts the next one (a chain, not a cron)
        time.sleep(POLL_S)
    day = now_utc().astimezone(ET).date().isoformat()
    st["credits_by_day"][day] = st["credits_by_day"].get(day, 0) + credits["used"]
    st["credits_by_day"] = dict(sorted(st["credits_by_day"].items())[-30:])
    if credits["remaining"] is not None:
        st["credits_left"] = credits["remaining"]
    readout(st, now_utc())
    json.dump(st, open(STATE, "w"), separators=(",", ":"))
    print(f"catch window: signals in range {len(sigs)}, polls {polls}, open events {len(st['open'])}, "
          f"open against {len(st['against'])}, totals {st['counts']}, credits this run {credits['used']}")


if __name__ == "__main__":
    main()
