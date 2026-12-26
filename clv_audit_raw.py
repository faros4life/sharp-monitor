#!/usr/bin/env python3
"""CLV AUDIT FROM THE RAW RECORDS (Dec 26, 2026; Peter: "Independently audit CLV from scratch. Do not assume existing
calculations or certifications are correct."). MANUAL ONLY. READ-ONLY, CACHE-ONLY: no API call, no email, no repo
write, no change to any ledger, rule or certification. It reads the tracker, the CLV ledger's stored state and the
Pinnacle tick history ALREADY on disk, and for every graded tracker row writes one audit record to the PRIVATE store
(novig-runner audit/clv_audit_raw.json): the timestamps the exports leave out, and the close RE-READ here from the raw
ticks with this file's own tick selection and no-vig arithmetic (not clv_ledger.close_for). No stakes, payouts or
balances. The public log prints counts only."""
import gzip
import json
import os
import re
import sys
from collections import Counter
from datetime import datetime, timedelta, timezone

import tracker_store  # noqa: E402
import certified_clv_export as cx
import clv_ledger as cl
import live_ledger as ll
import registry
import tracker_build as tb

OUT = "audit/clv_audit_raw.json"
DIRS = [d for d in ("frcache", "hcache") if os.path.isdir(d)]


def tp(x):
    try:
        t = datetime.fromisoformat(str(x).replace("Z", "+00:00"))
        return t if t.tzinfo else t.replace(tzinfo=timezone.utc)
    except Exception:
        return None


def iso(t):
    return t.strftime("%Y-%m-%dT%H:%M:%SZ") if t else None


def hist(fid):
    """Pinnacle's stored markets for a fixture, from disk only. None when not cached."""
    for d in DIRS:
        p = os.path.join(d, f"{fid}__pinnacle.json.gz")
        if os.path.exists(p):
            try:
                with gzip.open(p, "rt") as fh:
                    h = json.load(fh)
                return (h or {}).get("markets") or {}
            except Exception:
                return None
    return None


def ticks(pm, mid, oid):
    out = []
    for t in ((((pm.get(str(mid)) or {}).get("outcomes") or {}).get(str(oid)) or {}).get("players") or {}).get("0") or []:
        ct, pr = tp(t.get("createdAt")), tb.num(t.get("price"))
        if ct and pr and pr > 1:
            out.append((ct, float(pr), tb.num(t.get("limit")) or 0.0))
    return sorted(out)


def last(tk, when, strict):
    best = None
    for t in tk:
        if (t[0] < when) if strict else (t[0] <= when):
            best = t
    return best


def two(pm, mid, a, b, when, strict=True):
    """(p of outcome a no-vig, a tick, b tick) at `when`, both sides required; else None."""
    ta, tbk = last(ticks(pm, mid, a), when, strict), last(ticks(pm, mid, b), when, strict)
    if not ta or not tbk:
        return None
    ia, ib = 1 / ta[1], 1 / tbk[1]
    return ia / (ia + ib), ta, tbk


def my_line(bet):
    """Independent read of the bet text: ('total', 'OVER'|'UNDER', n) / ('spread', None, n) / ('ml', None, None)."""
    s = re.sub(r"\([^)]*\)", "", str(bet or ""))
    n = re.findall(r"[+-]?\d+(?:\.\d+)?", s)
    m = re.search(r"\b(over|under)\b", s, re.I)
    if m and n:
        return "total", m.group(1).upper(), abs(float(n[-1]))
    if n:
        return "spread", None, float(n[-1])
    return "ml", None, None


def side_of(f, bet):
    """'1' | '2' | None: which participant the bet text names, by this file's own token overlap."""
    w = {x for x in re.findall(r"[a-z]+", re.sub(r"\([^)]*\)", "", str(bet or "")).lower()) if len(x) > 1}
    a = {x for x in re.findall(r"[a-z]+", str(f.get("p1") or "").lower()) if len(x) > 1}
    c = {x for x in re.findall(r"[a-z]+", str(f.get("p2") or "").lower()) if len(x) > 1}
    x, y = len((a - c) & w), len((c - a) & w)
    return "1" if x > y else "2" if y > x else None


def reread(b, rec, f, pm, mkmap, start, lg, entry):
    """The close, re-read. Returns a dict of what was found; 'why' set when no independent close could be read."""
    o = {}
    kind, ou, n = my_line(b.get("side_verified") or b.get("bet"))
    pz = cl.parsed(dict(b, bet=b["side_verified"], flip=None) if b.get("side_verified") else b)
    o["kind"], o["parser_agrees"] = kind, bool(pz) and pz[0] == kind and (kind == "ml" or abs(abs(float(pz[2])) - abs(n)) < 1e-9)
    sid = cl.SCORE_SPORT.get(lg)
    cands = []
    if kind == "ml":
        mid = cl.ML_MARKET.get(sid)
        outs = (mkmap.get(mid) or [0, 0, 0, {}])[3]
        nm = {v: k for k, v in outs.items()} or {"1": str(mid), "2": str(int(mid) + 1)}
        cands = [(None, mid, nm.get("1"), nm.get("2"))]
    else:
        typ = "totals" if kind == "total" else "spreads"
        for mid, (s, t, hcap, outs) in mkmap.items():
            if s == sid and t == typ and str(mid) in pm:
                nm = {v: k for k, v in outs.items()}
                cands.append((hcap, mid, nm.get("Over" if typ == "totals" else "1"), nm.get("Under" if typ == "totals" else "2")))
    side = None if kind == "total" else side_of(f, b.get("side_verified") or b.get("bet"))
    o["side"] = ou if kind == "total" else side
    flip = bool(pz and len(pz) > 3 and pz[3])
    o["flip"] = flip
    if kind != "total" and side is None:
        o["why"] = "side not resolved independently"
        return o
    if kind == "spread":
        s2, want = (("2" if side == "1" else "1"), -n) if flip else (side, n)
        t1 = want if s2 == "1" else -want
        heldA = s2 == "1"
    elif kind == "total":
        t1, heldA = n, ou == "OVER"
    else:
        t1, heldA = None, ((side == "1") != flip)
    rows = []
    for hcap, mid, a, bb in cands:
        r = two(pm, mid, a, bb, start, True) if a and bb else None
        if r:
            rows.append((hcap, mid, a, bb, r))
    o["lines_quoted_at_close"] = len(rows)
    ex = next((x for x in rows if kind == "ml" or abs(float(x[0]) - t1) < 1e-9), None)
    if not ex:
        o["why"] = "no two-sided Pinnacle quote at this exact line before the start"
        return o
    hcap, mid, a, bb, (pa, ta, tbk) = ex
    p = pa if heldA else 1 - pa
    held, oth = (ta, tbk) if heldA else (tbk, ta)
    o.update(p=round(p, 5), p_other=round(1 - p, 5), held_dec=held[1], other_dec=oth[1],
             overround=round(1 / held[1] + 1 / oth[1] - 1, 5), held_tick=iso(held[0]), other_tick=iso(oth[0]),
             older_min=round((start - min(held[0], oth[0])).total_seconds() / 60, 2),
             newer_min=round((start - max(held[0], oth[0])).total_seconds() / 60, 2))
    for mins in (2, 5, 30):                                       # the same line shortly before: a jump would mean in-play ticks
        e2 = two(pm, mid, a, bb, start - timedelta(minutes=mins), False)
        o[f"p_m{mins}"] = round(e2[0] if heldA else 1 - e2[0], 5) if e2 else None
    le = two(pm, mid, a, bb, start, False)                       # the ledger's "at or before" reading
    o["p_at_or_before"] = round(le[0] if heldA else 1 - le[0], 5) if le else None
    o["tick_exactly_at_start"] = any(t[0] == start for t in ticks(pm, mid, a) + ticks(pm, mid, bb))
    aft = [t[0] for t in ticks(pm, mid, a) + ticks(pm, mid, bb) if t[0] > start]
    o["ticks_after_start"] = len(aft)
    if rows and kind != "ml":                                     # the main line = the biggest limit at the close
        mn = max(rows, key=lambda x: (min(x[4][1][2], x[4][2][2]), -abs(x[4][0] - 0.5)))
        o["main_line"], o["at_main"] = mn[0], abs(float(mn[0]) - t1) < 1e-9
        o["main_newer_min"] = round((start - max(mn[4][1][0], mn[4][2][0])).total_seconds() / 60, 2)
    if entry and entry < start:
        r = two(pm, mid, a, bb, entry, False)
        if r:
            o["p_at_entry"] = round(r[0] if heldA else 1 - r[0], 5)
            o["entry_quote_older_min"] = round((entry - min(r[1][0], r[2][0])).total_seconds() / 60, 1)
        o["ticks_entry_to_start"] = sum(1 for t in ticks(pm, mid, a) + ticks(pm, mid, bb) if entry < t[0] < start)
    return o


def main():
    now = datetime.now(timezone.utc)
    trk = tracker_store.load().get("bets") or {}
    st = tb.dec(json.load(open(cl.STATE)))
    bets = st.get("bets") or {}
    mkmap = (json.load(open(cl.MKFILE)).get("m") or {})
    cert = {r["tracker_key"]: r for r in cx.rows(trk, st)}
    try:
        src = ll.load()
        acct = ll.account(*src, ll.feed_alerts()) if src else None
    except Exception as e:
        print(f"ledger attribution unavailable ({type(e).__name__})")
        acct = None
    play_of = {i: p for p in ((acct or {}).get("plays") or []) for i in (p.get("rows") or [])}
    lane_of = ll.report_lane_of_rows(acct) if acct else {}
    out, n = [], Counter()
    for k, b in trk.items():
        if b.get("result") not in ("W", "L", "P"):
            continue
        n["graded"] += 1
        rec = bets.get(k) or {}
        s = rec.get("snap") or {}
        c = cert.get(k) or {}
        pl = play_of.get(k) or {}
        fid = rec.get("fixture")
        f = (st.get("fixtures") or {}).get(fid) if fid else None
        start = tp((f or {}).get("start")) or tp(b.get("game_start") or s.get("game_start"))
        placed, seen, bot_t = tp(b.get("placed") or s.get("placed")), tp(b.get("first_seen")), tp(pl.get("t"))
        entry = placed or bot_t or seen
        r = {"key": k, "book": b.get("book"), "source": b.get("source"), "league": b.get("league") or s.get("league"),
             "game": b.get("game") or s.get("game"), "bet": b.get("bet"), "side_verified": b.get("side_verified"),
             "price": b.get("price"), "price_af": b.get("price_af"), "result": b.get("result"),
             "placed": iso(placed), "first_seen": iso(seen), "bot_decision": iso(bot_t), "settled": b.get("settled"),
             "row_game_start": b.get("game_start") or s.get("game_start"), "fixture": fid,
             "fixture_start": (f or {}).get("start"), "fixture_p1": (f or {}).get("p1"), "fixture_p2": (f or {}).get("p2"),
             "strike": b.get("strike"), "order_ref": b.get("order_ref"), "lane": lane_of.get(k), "play_key": pl.get("key"),
             "site": b.get("site"), "live_flag": b.get("live"),
             "certified": c.get("certified"), "not_certified_reason": c.get("not_certified_reason"),
             "led_clv": rec.get("clv"), "led_close_p": rec.get("close_p"), "led_how": rec.get("how"),
             "led_age_min": rec.get("age_min"), "led_eff_am": rec.get("eff_am"), "led_entry_dec": rec.get("entry_dec"),
             "led_entry_src": rec.get("entry_src"), "led_fee_model": rec.get("fee_model"), "led_ts_ages": rec.get("ts_ages"),
             "led_at_main": rec.get("at_main"), "led_main_line": rec.get("main_line"), "led_fixture_doubt": bool(rec.get("fixture_doubt")),
             "eff_dec_now": None, "has_stake_to_pay": bool(tb.num(b.get("stake")) and tb.num(b.get("to_pay")))}
        try:
            d = cl.eff_dec(s or b)
            r["eff_dec_now"] = round(d, 6) if d else None
        except Exception:
            pass
        if f and start:
            pm = hist(fid)
            if pm is None:
                r["reread"] = {"why": "Pinnacle history not on disk"}
                n["no_history"] += 1
            else:
                try:
                    r["reread"] = reread(dict(s or {}, **{x: b.get(x) for x in ("bet", "side_verified", "flip") if b.get(x) is not None}),
                                         rec, f, pm, mkmap, start, r["league"], entry)
                    n["reread"] += 1
                    n["reread_with_p"] += "p" in r["reread"]
                except Exception as e:
                    r["reread"] = {"why": f"error {type(e).__name__}"}
                    n["reread_error"] += 1
        else:
            r["reread"] = {"why": "no fixture or start"}
            n["no_fixture"] += 1
        n["certified"] += c.get("certified") == "Y"
        out.append(r)
    ok = registry.put_json(OUT, {"generated_utc": iso(now), "rows": out, "history_dirs": DIRS,
                                 "note": "audit only; no stakes; re-read = this script's own tick selection (strictly before start) and no-vig"},
                           message="CLV audit from raw records")
    print("clv audit:", dict(n), "| write", "ok" if ok else "FAILED")
    return 0 if ok else 1


if __name__ == "__main__":
    sys.exit(main())
