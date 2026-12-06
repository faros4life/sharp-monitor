#!/usr/bin/env python3
"""BM1 - BOARD + MOVE, Hard Rock MANUAL-PUSH PILOT  (Dec 6, 2026; Peter: "Ok go")

A controlled live experiment, NOT a proven lane. Peter places every play by hand at Hard Rock; nothing here bets.

FROZEN TERMS (Peter, Dec 6 00:53 ET - no re-choosing after forward results start):
  markets   totals in NBA, NFL and NHL, plus NHL moneylines. No spreads, no college football.
  trigger   1  Bets Board money on a side: an alert on the same game, same market, same side, within the last 24 h
            2  Pinnacle's no-vig % at a line moves >= 1.5 pts that way from its 30-minute low/high (1-minute snapshots)
            3  Hard Rock's no-vig % at the SAME line is still >= 1.5 pts behind Pinnacle's current
            pre-game only; one play per game-direction (the first trigger; any later line on that side is the same play)
  size      $100 to win (in the push only - never in the repo or the log)
  cap       10 pushes per ET day; after the cap a flag is recorded, not sent
  guard     Peter's manual-bet notes (private registry mirror, as the bot reads them): same side held -> no push;
            other side held -> recorded, not pushed. Unreadable holdings -> no push (fail closed).
  switch    repo variable BM_LIVE=on (Peter flips it). Off -> every flag recorded, nothing sent.
  scorecard every flag logged to board_move_plays.jsonl (append-only); graded separately, never merged into a lane
  review    at 30 placed plays: stop if ROI is worse than -10%. No size change or bot version before ~100 games.

Research basis (hr_lag_verify.py verifybreak, Dec 5): the 1-minute causal pre-game watcher, one bet per game-direction,
totals +24.5% on 114, NHL moneylines +20.6% on 54. Unproven by the Nov 27 standard (ranges wide, CLV ~0, markets chosen
after seeing the splits). Probabilities here are no-vig percentages (0-100), as in the test.
Logs print counts only.
"""
import json
import os
import subprocess
import sys
import time
import urllib.parse
from datetime import datetime, timedelta, timezone
from zoneinfo import ZoneInfo

ET = ZoneInfo("America/New_York")
LANE = "BM1"
PLAYS = os.environ.get("BM_PLAYS", "") or "board_move_plays.jsonl"
RESULTS = os.environ.get("BM_RESULTS", "") or "board_move_results.json"
PLACED = os.environ.get("BM_PLACED", "") or "board_move_placed.jsonl"   # Peter's actual placements (venue, net price)
FEED = os.environ.get("BM_FEED", "") or "liquidity/alerts.json"
LIVE = (os.environ.get("BM_LIVE") or "off").strip().lower() in ("on", "true", "1", "yes")
STATUS = os.environ.get("BM_STATUS", "") or "board_move_status.json"   # Dec 6: shows switch/guard/watch state on main
MIN_PTS = 1.5
WIN = timedelta(minutes=30)
BOARD_BACK = timedelta(hours=24)
CAP = 10
UNIT_TEXT = "$100 to win"
WATCH_MAX = int(os.environ.get("BM_WATCH_MAX", "") or "20")
HR = os.environ.get("BM_HR_BOOK", "") or "hardrockbet_fl"      # the monitor's own Hard Rock key (Florida)
SPORT = {"NBA": "basketball_nba", "NFL": "americanfootball_nfl", "NHL": "icehockey_nhl"}
MARKETS = {"NBA": ("total",), "NFL": ("total",), "NHL": ("total", "moneyline")}
STOP = {"total", "points", "vs", "the", "fc", "goals", "runs", "game"}


# ------------------------------------------------------------------ pure pieces (tested)
def novig(a, b):
    """No-vig % for the side priced `a` (decimal odds), from a two-sided quote."""
    if not a or not b or a <= 1 or b <= 1:
        return None
    pa, pb = 1 / a, 1 / b
    return 100 * pa / (pa + pb)


def am(dec):
    return int(round((dec - 1) * 100)) if dec >= 2 else int(round(-100 / (dec - 1)))


def words(s):
    return {w for w in str(s or "").lower().replace(".", " ").replace(":", " ").replace("@", " ").split()
            if len(w) > 2 and w not in STOP}


def parse_event(ev):
    """{book: {key: entry}}: key ("total", line) -> {"p": P(Over) %, "Over": dec, "Under": dec}
                              key ("moneyline",) -> {"p": P(home) %, "home": dec, "away": dec}"""
    out = {}
    home, away = ev.get("home_team"), ev.get("away_team")
    for bk in ev.get("bookmakers") or []:
        b = out.setdefault(bk.get("key"), {})
        for m in bk.get("markets") or []:
            if m.get("key") in ("totals", "alternate_totals"):
                by = {}
                for o in m.get("outcomes") or []:
                    if o.get("point") is not None and o.get("name") in ("Over", "Under"):
                        by.setdefault(float(o["point"]), {})[o["name"]] = float(o["price"])
                for ln, d in by.items():
                    p = novig(d.get("Over"), d.get("Under"))
                    if p is not None and ("total", ln) not in b:        # the featured line wins a duplicate
                        b[("total", ln)] = {"p": p, "Over": d["Over"], "Under": d["Under"]}
            elif m.get("key") == "h2h":
                pr = {o.get("name"): float(o["price"]) for o in m.get("outcomes") or [] if o.get("price")}
                if home in pr and away in pr and len(pr) == 2:
                    b[("moneyline",)] = {"p": novig(pr[home], pr[away]), "home": pr[home], "away": pr[away]}
    return out


def detect(hist, now, p_now):
    """The test's 1-minute path move: Pinnacle now vs its low/high over snapshots in [now-30m, now).
    (+1 = up, -1 = down, p_open, t_open) or None."""
    w = [(t, p) for t, p in hist if now - WIN <= t < now and p is not None]
    if p_now is None or not w:
        return None
    lo, hi = min(w, key=lambda z: z[1]), max(w, key=lambda z: z[1])
    up, dn = p_now - lo[1], hi[1] - p_now
    if max(up, dn) < MIN_PTS:
        return None
    return (1, lo[1], lo[0]) if up >= dn else (-1, hi[1], hi[0])


def side_of(key, d, ev):
    if key[0] == "total":
        return "OVER" if d > 0 else "UNDER"
    return ev["home_team"] if d > 0 else ev["away_team"]


def board_match(alert, ev, lg):
    """Does this board alert belong to this event? League, start within 3 h, a team word on EACH side."""
    if alert.get("league") != lg:
        return False
    st, cs = tp(alert.get("start_utc")), tp(ev.get("commence_time"))
    if st and cs and abs((st - cs).total_seconds()) > 3 * 3600:
        return False
    g = words(alert.get("game"))
    return bool(g & words(ev.get("home_team"))) and bool(g & words(ev.get("away_team")))


def board_side(alert, ev):
    """OVER / UNDER, or the event's team name for a moneyline alert; None if it cannot be told."""
    if alert.get("market") == "total":
        s = str(alert.get("side") or "").upper()
        return s if s in ("OVER", "UNDER") else None
    w = words(alert.get("side"))
    h, a = len(w & words(ev["home_team"])), len(w & words(ev["away_team"]))
    return ev["home_team"] if h > a else (ev["away_team"] if a > h else None)


def board_ok(alerts, ev, lg, market, side, now):
    """The newest board alert on this game, market and side within the 24 h before now, else None."""
    best = None
    for a in alerts:
        t = tp(a.get("alerted_utc"))
        if not t or not (now - BOARD_BACK <= t <= now) or a.get("market") != market:
            continue
        if board_match(a, ev, lg) and board_side(a, ev) == side and (best is None or t > tp(best["alerted_utc"])):
            best = a
    return best


def bet_text(key, side, dec):
    if key[0] == "total":
        ln = key[1]
        return f"{'Over' if side == 'OVER' else 'Under'} {ln:g} ({am(dec):+d})"
    return f"{side} ML ({am(dec):+d})"


def check(ev, lg, snap, hist, alerts, now, played):
    """Every play this snapshot produces: [(key, side, row)] - pure, no I/O."""
    if not tp(ev.get("commence_time")) or now >= tp(ev["commence_time"]):
        return []                                                   # pre-game only
    pin = snap.get("pinnacle") or {}
    hr = snap.get(HR) or snap.get("hardrockbet") or {}          # Peter's book is Hard Rock FL
    out = []
    for key, e in pin.items():
        market = key[0]
        if market not in MARKETS[lg]:
            continue
        mv = detect(hist.get(key) or [], now, e["p"])
        if not mv:
            continue
        d, p0, t0 = mv
        side = side_of(key, d, ev)
        gd = (ev["id"], market, side)                               # one play per game-direction
        if gd in played or any(o[2]["gd"] == list(gd) for o in out):
            continue
        h = hr.get(key)
        if not h or h.get("p") is None:
            continue
        behind = (e["p"] - h["p"]) * d
        if behind < MIN_PTS:
            continue
        b = board_ok(alerts, ev, lg, "total" if market == "total" else "moneyline", side, now)
        if not b:
            continue
        dec = h["Over" if side == "OVER" else "Under"] if market == "total" else \
            h["home" if side == ev["home_team"] else "away"]
        out.append((key, side, {
            "utc": iso(now), "lane": LANE, "league": lg, "event_id": ev["id"], "gd": list(gd),
            "game": f"{ev['away_team']} @ {ev['home_team']}", "start_utc": ev["commence_time"],
            "market": market, "side": side, "line": key[1] if market == "total" else None,
            "bet": bet_text(key, side, dec), "hr_dec": round(dec, 4), "hr_price": am(dec),
            "pin_p": round(e["p"], 2), "pin_p_open": round(p0, 2), "pin_open_utc": iso(t0),
            "hr_p": round(h["p"], 2), "behind_pts": round(behind, 2),
            "board_utc": b.get("alerted_utc"), "board_book": b.get("book")}))
    return out


def et_day(s):
    return tp(s).astimezone(ET).strftime("%Y-%m-%d")


def pushes_today(rows, now):
    d = now.astimezone(ET).strftime("%Y-%m-%d")
    return sum(1 for r in rows if r.get("status") == "pushed" and et_day(r["utc"]) == d)


def hold_status(row, held):
    """'same' / 'other' / None against Peter's manual-bet holds, keyed the way executor.derive_key keys them."""
    sport, game = row["league"], row["game"]
    if row["market"] == "total":
        k = f"{sport}|{game}|total|{row['side']}"
        ko = f"{sport}|{game}|total|{'UNDER' if row['side'] == 'OVER' else 'OVER'}"
    else:
        away, home = game.split(" @ ", 1)
        k = f"{sport}|{game}|side|{row['side']}"
        ko = f"{sport}|{game}|side|{home if row['side'] == away else away}"
    if held.get(k) == "duplicate":
        return "same"
    if held.get(ko) == "duplicate" or held.get(k) == "conflict":
        return "other"
    return None


def tp(s):
    try:
        return datetime.fromisoformat(str(s).replace("Z", "+00:00"))
    except (TypeError, ValueError):
        return None


def iso(t):
    return t.astimezone(timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ")


# ------------------------------------------------------------------ I/O
def load_rows():
    try:
        return [json.loads(x) for x in open(PLAYS) if x.strip()]
    except FileNotFoundError:
        return []


def append_row(row):
    with open(PLAYS, "a") as fh:
        fh.write(json.dumps(row, sort_keys=True) + "\n")


def git_sync(msg):
    """Publish the plays and results files (prices and counts only - no stakes). The repo's proven pattern under
    commit contention (sharp-monitor.yml's publish step): fetch, reset hard to origin, lay our files back, commit, push,
    retry. Save-over-upstream is correct: only BM1 writes these two files and its runs are serial."""
    keep = {}
    for f in (PLAYS, RESULTS, STATUS, PLACED):
        try:
            keep[f] = open(f).read()
        except FileNotFoundError:
            pass
    for i in range(6):
        subprocess.run(["git", "fetch", "-q", "origin", "main"], capture_output=True)
        subprocess.run(["git", "reset", "-q", "--hard", "origin/main"], capture_output=True)
        for f, txt in keep.items():
            open(f, "w").write(txt)
        subprocess.run(["git", "add"] + list(keep), capture_output=True)
        if subprocess.run(["git", "diff", "--cached", "--quiet"]).returncode == 0:
            return True
        subprocess.run(["git", "commit", "-q", "-m", msg], capture_output=True)
        if subprocess.run(["git", "push", "-q", "origin", "HEAD:main"], capture_output=True).returncode == 0:
            return True
        time.sleep(3 * (i + 1))
    print(f"{LANE}: plays file could NOT be published after 6 attempts")
    return False


def board_alerts():
    """The Bets Board feed as the test read it (liquidity/alerts.json), freshest copy on main."""
    subprocess.run(["git", "fetch", "-q", "origin", "main"], capture_output=True)
    r = subprocess.run(["git", "show", f"origin/main:{FEED}"], capture_output=True, text=True)
    try:
        d = json.loads(r.stdout if r.returncode == 0 else open(FEED).read())
    except Exception:
        return None
    rows = d if isinstance(d, list) else (d.get("alerts") or [])
    return [a for a in rows if a.get("league") in SPORT and a.get("market") in ("total", "moneyline")]


def manual_holds():
    """Peter's manual-bet holds from the private registry mirror, accounted exactly as the executor does.
    None when unreadable - the caller then withholds pushes (fail closed)."""
    try:
        import executor as ex
        import registry
        notes = registry.manual_notes()
        if notes is None:
            return None
        held = {}
        for n in notes:
            d = n if isinstance(n, dict) else None
            if d is None:
                try:
                    d = json.loads(str(n).split("MANUAL:", 1)[-1])
                except Exception:
                    continue
            ex._apply_manual(d, held)
        return held
    except Exception as e:
        print(f"BM1: manual holds unreadable ({type(e).__name__})")
        return None


def push(row):
    import sharp_monitor as sm
    s = tp(row["start_utc"]).astimezone(ET)
    body = (f"{row['league']} {'total' if row['market'] == 'total' else 'moneyline'} - Bets Board money on this side, "
            f"then Pinnacle {row['pin_p_open']:.1f}% -> {row['pin_p']:.1f}% (30 min); Hard Rock {row['hr_p']:.1f}% "
            f"({row['behind_pts']:.1f} pts behind).\nSize: {UNIT_TEXT}. Starts {s:%-I:%M %p} ET.\n"
            f"PILOT - you place it at Hard Rock; review at 30 placed plays.")
    sm.notify(f"{LANE} MANUAL Board+Move", body, headline=f"{row['game']} - {row['bet']} @ Hard Rock",
              extra_tags=("mag",), live=True)


# ------------------------------------------------------------------ watcher
def odds_get(path, params):
    """(body, cost of THIS call). The Odds API's x-requests-last header is the call's own cost; the remaining-credits
    difference also counts every other workflow on the same key, so it overstates this lane's spend."""
    import urllib.request
    import sharp_monitor as sm
    url = f"{sm.API}{path}?{urllib.parse.urlencode(dict(params, apiKey=sm.KEY))}"
    with urllib.request.urlopen(url, timeout=30) as r:
        last = r.headers.get("x-requests-last")
        return json.loads(r.read().decode()), (int(float(last)) if last is not None else None)


def run(minutes):
    import sharp_monitor as sm
    t_end = time.time() + minutes * 60
    rows = load_rows()
    played = {tuple(r["gd"]) for r in rows}
    hist = {}                      # (event_id, key) -> [(t, p)] Pinnacle, last 35 minutes
    events, alerts, last_ref = {}, [], 0
    calls = credits = new = 0
    seen = {"games_with_both": set(), "pin_lines": 0, "shared_lines": 0, "snaps": 0}   # proof the data is flowing
    print(f"{LANE}: watcher start, switch {'ON' if LIVE else 'OFF (record only)'}, {len(rows)} rows on file", flush=True)
    h0 = manual_holds()           # the guard fails closed, so an unreadable store must be LOUD at start, not discovered later
    print(f"{LANE}: manual-hold guard " + (f"readable ({len(h0)} held keys)" if h0 is not None else
                                           "UNREADABLE - every flag would be withheld"), flush=True)
    status = {"run_started_utc": iso(datetime.now(timezone.utc)), "switch": "ON - pushing" if LIVE else "OFF - record only",
              "guard": "readable" if h0 is not None else "UNREADABLE (pushes withheld)", "cap_per_day": CAP}

    def write_status(extra):
        status.update(extra, updated_utc=iso(datetime.now(timezone.utc)))
        json.dump(status, open(STATUS, "w"), indent=1, sort_keys=True)
    write_status({"watching": 0})
    git_sync(f"{LANE}: watcher started (switch {'ON' if LIVE else 'OFF'})")
    last_status = time.time()
    while time.time() < t_end:
        tick = time.time()
        now = datetime.now(timezone.utc)
        if now.astimezone(ET).hour < 7 and not os.environ.get("BM_ANY_HOUR"):
            seven = now.astimezone(ET).replace(hour=7, minute=0, second=0, microsecond=0)
            wait = (seven - now.astimezone(ET)).total_seconds()
            if time.time() + wait >= t_end:
                print(f"{LANE}: before 7:00 ET and this run ends first - stopping", flush=True)
                return True
            print(f"{LANE}: before 7:00 ET - waiting {wait / 60:.0f} min", flush=True)
            time.sleep(wait)
            continue
        if tick - last_ref > 300:                                  # every 5 minutes: events + board
            last_ref = tick
            a = board_alerts()
            if a is not None:
                alerts = a
            events = {}
            for lg, key in SPORT.items():
                try:
                    evs, _ = sm.http_get(f"/sports/{key}/events", {})          # free endpoint
                except Exception as e:
                    print(f"  {lg} events: {type(e).__name__}", flush=True)
                    continue
                for ev in evs or []:
                    cs = tp(ev.get("commence_time"))
                    if cs and now < cs < now + timedelta(hours=36):
                        mk = MARKETS[lg]
                        if any(x.get("market") in mk and board_match(x, ev, lg) and
                               tp(x.get("alerted_utc")) and tp(x["alerted_utc"]) >= now - BOARD_BACK for x in alerts):
                            events[ev["id"]] = (lg, ev)
            events = dict(sorted(events.items(), key=lambda kv: kv[1][1]["commence_time"])[:WATCH_MAX])
            print(f"  watching {len(events)} games with Board money "
                  f"({', '.join(f'{lg} {sum(1 for v in events.values() if v[0] == lg)}' for lg in SPORT)}); "
                  f"board alerts {len(alerts)}; calls {calls}, credits used {credits}, flags {new}; "
                  f"last 5 min: snapshots {seen['snaps']}, games with Pinnacle AND Hard Rock {len(seen['games_with_both'])}, "
                  f"Pinnacle lines {seen['pin_lines']}, lines both books quote {seen['shared_lines']}", flush=True)
            seen = {"games_with_both": set(), "pin_lines": 0, "shared_lines": 0, "snaps": 0}
            if time.time() - last_status > 1800:                      # status on main every 30 minutes
                write_status({"watching": len(events), "flags_this_run": new, "calls_this_run": calls,
                              "credits_this_run": credits})
                git_sync(f"{LANE}: status")
                last_status = time.time()
        for eid, (lg, ev) in list(events.items()):
            mk = "totals,alternate_totals" + (",h2h" if "moneyline" in MARKETS[lg] else "")
            try:
                d, cost = odds_get(f"/sports/{SPORT[lg]}/events/{eid}/odds",
                                   {"bookmakers": f"pinnacle,{HR}", "markets": mk, "oddsFormat": "decimal"})
            except Exception as e:      # type only: the URL carries the key
                print(f"  odds {lg}: {type(e).__name__}", flush=True)
                continue
            calls += 1
            credits += cost or 0
            try:                                   # Dec 6: keep it - Pinnacle + Hard Rock alternate lines, minute by minute
                import sharp_monitor as _sm
                _sm.archive_snapshot(f"bm1_{SPORT[lg]}_{eid}", iso(now), [d] if d else [])
            except Exception:
                pass
            snap = parse_event(d or {})
            pk, hk_ = set(snap.get("pinnacle") or {}), set(snap.get(HR) or snap.get("hardrockbet") or {})
            seen["snaps"] += 1
            seen["pin_lines"] += len(pk)
            seen["shared_lines"] += len(pk & hk_)
            if pk and hk_:
                seen["games_with_both"].add(eid)
            ev = dict(ev, **{k: d.get(k) for k in ("home_team", "away_team", "commence_time") if d and d.get(k)})
            h = {k[1:]: v for k, v in hist.items() if k[0] == eid}
            found = check(ev, lg, snap, h, alerts, now, played)
            for k, e in (snap.get("pinnacle") or {}).items():         # history AFTER the check (window excludes now)
                hk = (eid,) + k
                hist.setdefault(hk, []).append((now, e["p"]))
                hist[hk] = [x for x in hist[hk] if x[0] >= now - WIN - timedelta(minutes=5)]
            for key, side, row in found:
                played.add(tuple(row["gd"]))
                new += 1
                held = manual_holds()
                hs = None if held is None else hold_status(row, held)
                if held is None:
                    row["status"] = "holds_unreadable"
                elif hs == "same":
                    row["status"] = "held_same_side"
                elif hs == "other":
                    row["status"] = "held_other_side"
                elif not LIVE:
                    row["status"] = "switch_off"
                elif pushes_today(load_rows(), now) >= CAP:
                    row["status"] = "cap"
                else:
                    try:
                        push(row)
                        row["status"] = "pushed"
                    except Exception as e:
                        row["status"] = f"push_failed_{type(e).__name__}"
                append_row(row)
                print(f"  {LANE} flag: {lg} {row['market']} -> {row['status']}", flush=True)
                git_sync(f"{LANE}: flag recorded ({lg} {row['market']}, {row['status']})")
        time.sleep(max(1.0, 60 - (time.time() - tick)))
    print(f"{LANE}: run done - calls {calls}, credits used {credits}, flags {new}; final window: snapshots "
          f"{seen['snaps']}, games with both books {len(seen['games_with_both'])}, shared lines {seen['shared_lines']}",
          flush=True)
    return True


# ------------------------------------------------------------------ scorecard (separate; never merged into a lane)
def grade():
    import sharp_monitor as sm
    rows = load_rows()
    try:
        res = json.load(open(RESULTS))
    except Exception:
        res = {}
    now = datetime.now(timezone.utc)
    for r in rows:
        k = "|".join(map(str, r["gd"]))
        if k in res or not tp(r["start_utc"]) or now < tp(r["start_utc"]) + timedelta(hours=4):
            continue
        e = {"game": r["game"], "sport": r["league"], "start": r["start_utc"],
             "kind": "tot" if r["market"] == "total" else "ml",
             "side": ("Over" if r["side"] == "OVER" else "Under") if r["market"] == "total" else r["side"],
             "pt": r["line"] if r["line"] is not None else 0}
        try:
            g = sm.find_game(e)
            s = sm.settle(e, g) if g else None
        except Exception:
            s = None
        if s:
            res[k] = s[0]
    json.dump(res, open(RESULTS, "w"), indent=1, sort_keys=True)

    def card(xs, label):
        g_ = [(x, res.get("|".join(map(str, x["gd"])))) for x in xs]
        g_ = [(x, w) for x, w in g_ if w in ("W", "L", "P")]
        if not g_:
            print(f"  {label:34s} flags {len(xs):3d}, graded 0")
            return
        u = [(x["hr_dec"] - 1) if w == "W" else (0.0 if w == "P" else -1.0) for x, w in g_]
        m = sum(u) / len(u)
        sd = (sum((v - m) ** 2 for v in u) / (len(u) - 1)) ** .5 if len(u) > 1 else 0
        W, L, P = (sum(1 for _, w in g_ if w == c) for c in "WLP")
        print(f"  {label:34s} flags {len(xs):3d}, graded {len(g_):3d}  {W}-{L}-{P}  {sum(u):+.2f}u  "
              f"ROI {100 * m:+.1f}% [{100 * (m - 1.96 * sd / len(u) ** .5):+.1f},{100 * (m + 1.96 * sd / len(u) ** .5):+.1f}]")
    print(f"{LANE} SCORECARD (separate; flat 1u risked; flags at the pushed Hard Rock price, placed plays at the price taken)")
    card(rows, "every flag")
    card([r for r in rows if r.get("status") == "pushed"], "pushed")
    try:
        placed = {"|".join(map(str, p["gd"])): p for p in (json.loads(x) for x in open(PLACED) if x.strip())}
    except FileNotFoundError:
        placed = {}
    pl = [dict(r, hr_dec=placed["|".join(map(str, r["gd"]))]["net_dec"]) for r in rows
          if "|".join(map(str, r["gd"])) in placed]
    card(pl, "PLACED (kill read at 30)")
    for lg in SPORT:
        for m in MARKETS[lg]:
            card([r for r in rows if r["league"] == lg and r["market"] == m], f"  {lg} {m}")
    return res


def dispatch_next():
    """Keep the watcher running through the day: start the next run before this one ends."""
    r = subprocess.run(["gh", "workflow", "run", "board-move.yml", "--ref", "main"], capture_output=True, text=True)
    print(f"{LANE}: next run {'dispatched' if r.returncode == 0 else 'NOT dispatched (schedule will restart it)'}")


if __name__ == "__main__":
    ph = (os.environ.get("BM_PHASE") or "watch").strip().lower()
    if ph == "grade":
        grade()
        git_sync(f"{LANE}: scorecard graded")
        sys.exit(0)
    grade()
    git_sync(f"{LANE}: scorecard graded")
    mins = float(os.environ.get("BM_MINUTES", "") or "330")
    if run(mins) and mins >= 60:             # a short test run never starts the next one
        dispatch_next()
