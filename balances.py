#!/usr/bin/env python3
"""
Balances email (Oct 29, 2026; Muse request via Peter). PRIVATE: emailed to the Bets inbox (Muse reads it there), never
written to this public repo or printed in the Actions log. One line per book, read-only:
  ProphetX (trading key: balance + open stake), Kalshi (balance + open market exposure), Polymarket US (balances +
  open position cost), Novig main + Novig auto-place (from the home PC's snapshot, which reads Novig because the cloud
  is blocked), Hard Rock: no read path -> "unavailable" (never guessed); Kay's share of Hard Rock from the secret
  KAY_HARDROCK (Peter, Oct 29), shown as a manual figure.
Runs hourly, and the executor sends one right after any live order it places.
"""
import json
import os
import sys
import urllib.request
from datetime import datetime, timezone

import book_live
import executor as ex
import liquidity_monitor as lm
import px_live

ET = lm.ET
PX_OPEN = {"n": None}   # Oct 30: open ProphetX bets from the balance read; 0 -> skip the slow ProphetX positions walk
TOT = {}   # book -> cash + money in open bets (this run); compared with the week's first email (private, Gmail only)
NAMES = {"px": "ProphetX", "kalshi": "Kalshi", "pmus": "Polymarket US", "novig_main": "Novig main",
         "novig_auto": "Novig auto-place", "hardrock": "Hard Rock (manual)"}


def money(x):
    return "n/a" if x is None else f"${x:,.2f}"


def _num(x):
    if isinstance(x, dict):
        x = x.get("value")
    try:
        return float(x)
    except (TypeError, ValueError):
        return None


def prophetx():
    if not px_live.login():
        return "ProphetX: unavailable (login failed)"
    d = px_live._call("/v4/mm/get_balance")
    bal = _num((d.get("data") or {}).get("balance"))
    DONE = ("profit", "loss", "win", "won", "lose", "lost", "push", "void", "refund", "cancel")
    open_ = [t for t in px_live.trades() if not any(w in str(t.get("winning_status") or "").lower() for w in DONE)
             and not any(w in str(t.get("status") or "").lower() for w in ("settled", "cancel", "void"))]
    expo = round(sum(px_live.stake_of(t) for t in open_), 2)
    PX_OPEN["n"] = len(open_)
    PX_OPEN["trades"] = open_
    if bal is not None:
        TOT["px"] = bal + expo
    return f"ProphetX: balance {money(bal)} | open exposure {money(expo)} ({len(open_)} open bet(s))"


def kalshi():
    st, d = book_live._k_call("GET", "/portfolio/balance")
    bal = d.get("balance") / 100 if isinstance(d.get("balance"), (int, float)) else None
    st, p = book_live._k_call("GET", "/portfolio/positions", {"limit": 200, "count_filter": "position"})
    expo, n = 0.0, 0
    for m in p.get("market_positions") or []:
        e = _num(m.get("market_exposure_dollars"))
        if e is None and m.get("market_exposure") is not None:
            e = _num(m.get("market_exposure")) / 100
        if e:
            expo += e
            n += 1
    if bal is not None:
        TOT["kalshi"] = bal + expo
    return f"Kalshi: balance {money(bal)} | open exposure {money(round(expo, 2))} ({n} market(s))"


def pmus():
    st, d = book_live._pm_call("GET", "/v1/account/balances")
    b = ((d.get("balances") or [{}])[0] if isinstance(d, dict) else {})
    parts = []
    cur = _num(b.get("currentBalance"))
    if cur is None:
        cur = _num(b.get("balance"))
    for k in ("currentBalance", "balance", "buyingPower"):
        v = _num(b.get(k))
        if v is not None:
            parts.append(f"{k} {money(v)}")
    try:
        st, pos = book_live._pm_call("GET", "/v1/portfolio/positions")
        items = pos.get("positions") if isinstance(pos, dict) else pos
        if isinstance(items, dict):
            items = list(items.values())
        cost = 0.0
        for x in items or []:
            c = _num(x.get("cost")) or _num(x.get("costBasis")) or 0
            cost += c
        parts.append(f"open cost {money(round(cost, 2))} ({len(items or [])} position(s))")
        if cur is not None:
            TOT["pmus"] = cur + cost
    except Exception:
        parts.append("open cost n/a")
    return "Polymarket US: " + (" | ".join(parts) if parts else "unavailable")


def novig():
    """Main + auto-place lines from the home PC's snapshot (it reads Novig; the cloud is often blocked)."""
    tok = book_live._read_token()
    try:
        snap, age = ex._snap_read(tok)
    except Exception as e:
        return [f"Novig: unavailable (home snapshot unreadable: {str(e)[:60]})"]
    b = snap.get("balances")
    if not b:
        return [f"Novig: balances not in the home snapshot yet (snapshot {age:.0f} min old; update novig_positions_snapshot.py)"]
    out = [f"Novig main: balance {money(_num(b.get('main')))} (home snapshot {age:.0f} min old)"]
    nm, na = _num(b.get("main")), 0.0
    for s in b.get("subaccounts") or []:
        out.append(f"Novig {s.get('label') or 'sub-account'}: balance {money(_num(s.get('balance')))}")
        na += _num(s.get("balance")) or 0.0
    expo, unread, names = 0.0, 0, set()
    expo_sub = 0.0   # Nov 2: positions the home snapshot tags wallet='sub' are the bot's (auto-place wallet)
    for p in snap.get("positions") or []:
        names |= set(p.keys())
        c = next((_num(p.get(k)) for k in ("cost", "costBasis", "totalCost", "cost_basis", "openCost", "notional")
                  if _num(p.get(k))), None)
        if c:
            expo += c
            if p.get("wallet") == "sub":
                expo_sub += c
            continue
        q = _num(p.get("qty")) or _num(p.get("quantity"))
        a = next((_num(p.get(k)) for k in ("avgPrice", "avg", "averagePrice", "avg_price", "avgCost", "averageCost",
                                          "entryPrice", "price") if _num(p.get(k))), None)
        if q and a:
            expo += q * (a / 100 if a > 1 else a) / 100   # 1 contract = 1c payout; price as 0.xxx (or cents)
        else:
            unread += 1
    if unread:   # public log: field NAMES only (no values) so the cost field can be wired
        print(f"Novig exposure: {unread} position(s) without a cost field; fields seen: {sorted(names)}")
    if nm is not None:   # Peter's own open Novig bets sit in main (app check Oct 29); the bot's sit in auto-place (Nov 2)
        TOT["novig_main"] = nm + expo - expo_sub
        TOT["novig_auto"] = na + expo_sub
    out.append(f"Novig open exposure (all wallets): {money(round(expo, 2))}, of it auto-place {money(round(expo_sub, 2))} ({len(snap.get('positions') or [])} position(s)"
               + (f"; {unread} without a cost, not counted" if unread else "") + ")")
    return out


def week_start(now):
    d = now.astimezone(ET)
    return (d - __import__("datetime").timedelta(days=d.weekday())).replace(hour=0, minute=0, second=0, microsecond=0)


def baseline(now):
    """The week's FIRST balances email that carries a TOTALS line (private Gmail). Returns (when, {book: total})."""
    import email
    import re
    ws = week_start(now)
    M = ex.imap_open()
    try:
        typ, data = M.search(None, '(SUBJECT "Bets balances" SINCE "%s")' % ws.strftime("%d-%b-%Y"))
        for num in (data[0].split() if data and data[0] else []):
            typ, msg = M.fetch(num, "(RFC822)")
            m = email.message_from_bytes(msg[0][1])
            if not str(m.get("Subject") or "").startswith("Bets balances"):
                continue
            part = m.get_payload(decode=True) if not m.is_multipart() else m.get_payload(0).get_payload(decode=True)
            body = (part or b"").decode("utf-8", "replace")
            t = re.search(r"^TOTALS (\S+) (.*)$", body, re.M)
            if not t:
                continue
            when = datetime.fromisoformat(t.group(1).replace("Z", "+00:00"))
            if when < ws:
                continue
            vals = {k: float(v) for k, v in re.findall(r"(\w+)=(-?[\d.]+)", t.group(2))}
            return when, vals
    finally:
        try:
            ex.imap_close(M)
        except Exception:
            pass
    return None, {}


def hardrock_manual():
    """Newest 'Bets Hard Rock:' email (Peter's figure from his app, logged privately in Gmail). Returns (when, total, line)."""
    import email
    import re
    from email.utils import parsedate_to_datetime
    M = ex.imap_open()
    try:
        typ, data = M.search(None, '(SUBJECT "Bets Hard Rock:")')
        ids = data[0].split() if data and data[0] else []
        for num in reversed(ids[-20:]):
            typ, msg = M.fetch(num, "(RFC822)")
            m = email.message_from_bytes(msg[0][1])
            subj = str(m.get("Subject") or "")
            if not subj.startswith("Bets Hard Rock:"):
                continue
            v = {k: float(x.replace(",", "")) for k, x in re.findall(r"(cash|open|total)=\$?([\d,]+(?:\.\d+)?)", subj)}
            if "total" not in v and "cash" in v:
                v["total"] = v["cash"] + v.get("open", 0.0)
            if "total" in v:
                return parsedate_to_datetime(m.get("Date")), v
    finally:
        try:
            ex.imap_close(M)
        except Exception:
            pass
    return None, {}


def week_compare(now):
    if not TOT:
        return []
    out = ["", "Totals (cash + open bets):"]
    try:
        when, base = baseline(now)
    except Exception as e:
        when, base = None, {}
        out.append(f"(baseline unreadable: {str(e)[:60]})")
    label = when.astimezone(ET).strftime("%a %I:%M %p") if when else "this run (first of the week)"
    tn = tb = tc = 0.0   # tc = today's total over the books the baseline also has (like-for-like change)
    for k, nm in NAMES.items():
        if k not in TOT:
            out.append(f"{nm}: n/a")
            continue
        v = TOT[k]
        tn += v
        if k in base:
            tb += base[k]
            tc += v
            out.append(f"{nm}: {money(v)} | vs {label}: {'+' if v >= base[k] else '-'}"
                       f"{money(abs(v - base[k]))}")
        else:
            out.append(f"{nm}: {money(v)}")
    out.append(f"ALL{'' if 'hardrock' in TOT else ' (ex Hard Rock)'}: {money(tn)}" + (f" | vs {label} (same books): {'+' if tc >= tb else '-'}{money(abs(tc - tb))}"
                                                    if base else ""))
    out.append("Change includes deposits/withdrawals. Hard Rock = Peter's latest manual figure (its change moves only when he sends a new one).")
    out.append("TOTALS " + now.strftime("%Y-%m-%dT%H:%M:%SZ") + " " +
               " ".join(f"{k}={TOT[k]:.2f}" for k in NAMES if k in TOT))
    return out


def _nv_label(p):
    """Novig position -> 'HELD side (market ...)' from the public catalog (no key); falls back to the market id.

    Dec 8 (Peter: "Doesn't tell you the play" / "telegram not clear"): this used to read
    '{market description} | {side}'. On a Novig SPREAD market the description is itself named after
    ONE side, so a correct message came out as "SEA -7.5 | NYG +7.5" - indistinguishable from a
    two-sided quote. The held side now leads and is labelled; the market is parenthesised behind it."""
    try:
        mk = lm.get(f"{lm.NOVIG}/v3/public/catalog/markets/{p.get('marketId')}")
        side = next((o.get("name") for o in mk.get("outcomes") or [] if o.get("outcomeId") == p.get("outcomeId")), "?")
        mkt = mk.get("description") or mk.get("title") or mk.get("marketType") or "market"
        return f"HELD {side}" + (f" (market {mkt})" if str(mkt).strip() != str(side).strip() else "")
    except Exception:
        return f"market {str(p.get('marketId'))[:8]}"


def new_positions():
    """Oct 30 (Peter): report NEW open positions on the 4 exchanges every hour, without Peter telling anyone (manual
    plays included). Each position is reported once (Gmail token = the record). The first run only records what is
    already open (no flood). Bot fills also show here; the bot's own FILLED message comes first."""
    import hashlib
    import positions as ps
    cur = []   # (token, line)
    import time as _t
    # ProphetX: one entry per open trade from the balance read (trading key), so a bet is never missed even when its
    # game can't be named; the name comes from the positions walk when it matches.
    px_names = {}
    if PX_OPEN.get("n"):
        try:
            for h in ps.px_positions() or []:
                px_names[str(h.get("strike_id") or "")] = f"{h.get('game')} | {h.get('label')}"
        except Exception:
            pass
    for t in PX_OPEN.get("trades") or []:
        nm = px_names.get(str(t.get("strike_id"))) or f"open bet (strike {str(t.get('strike_id'))[:8]})"
        cur.append((f"ProphetX|trade|{t.get('id')}",
                    f"ProphetX: {nm} | stake {money(px_live.stake_of(t))} at {int(t.get('price') or 0):+d}"))
    for book, fn in (("Kalshi", ps.kalshi_positions), ("Polymarket US", ps.pmus_positions)):
        t0 = _t.time()
        try:
            for h in fn() or []:
                side = h.get("label") or "?"
                if h.get("flip"):
                    side = ("NO " if h.get("mtype") != "total" else "") + side
                    if h.get("mtype") == "total":
                        side = side.replace("Over", "Under") if "Over" in side else side.replace("Under", "Over")
                cur.append((f"{book}|{h.get('game')}|{h.get('label')}|{h.get('flip')}", f"{book}: {h.get('game')} | {side}"))
        except Exception:
            pass
        print(f"positions read {book}: {_t.time() - t0:.0f}s")   # timing only in the public log
    try:
        snap, age = ex._snap_read(book_live._read_token())
        for p in snap.get("positions") or []:
            c = _num(p.get("cost"))
            # Dec 8 (Peter): cost alone cannot be checked against the $300-to-win unit, and twice today the
            # payout was the only field that identified which side a ticket was on. The snapshot already
            # carries it; carry it through. to-win = payout - cost, so a full unit reads "to win $300".
            w = _num(p.get("payout"))
            cur.append((f"Novig|{p.get('marketId')}|{p.get('outcomeId')}",
                        (lambda p=p, c=c, w=w: f"Novig: {_nv_label(p)}"
                         + (f" | cost {money(c)}" if c else "")
                         + (f" to win {money(w - c)}" if (w and c and w > c) else ""))))   # label only if new
    except Exception:
        pass
    M = ex.imap_open()
    out = []
    try:
        seeded = bool(ex.gsearch(M, "xmfseed"))
        fresh = []
        for k, line in cur:
            tok = "xmf" + hashlib.sha1(k.encode()).hexdigest()[:12]
            if not ex.gsearch(M, tok):
                fresh.append((tok, line))
        # Dec 4: the "Bets new positions" record emails get moved to Trash, and All Mail excludes Trash, so
        # the same ProphetX bet was re-reported every hour (diag: token 0/1 in All Mail, 1/1 in Trash).
        if fresh:
            try:
                M.select('"[Gmail]/Trash"', readonly=True)
                fresh = [(t, l) for t, l in fresh if not ex.gsearch(M, t)]
            except Exception:
                pass
    finally:
        ex.imap_close(M)
    fresh = [(t, l() if callable(l) else l) for t, l in fresh]
    cur = [(k, (l() if callable(l) else l) if not seeded else "") for k, l in cur]
    if not seeded:
        ex.send("Bets new positions: baseline", "Already open (recorded, not reported):\n" +
                "\n".join(l for _, l in cur) + "\n\nxmfseed " + " ".join(t for t, _ in fresh))
        return ["", f"New positions: baseline recorded ({len(cur)} open)."]
    if fresh:
        msg = "NEW POSITIONS (last hour, manual or bot):\n" + "\n".join(l for _, l in fresh)
        # Nov 12 (Peter: "i want if something gets filled"): a fill must reach the phone. This is the only notice for
        # fills the bot does not report itself (manual exchange bets, a Polymarket US resting bid that fills later);
        # a bot fill also has its own FILLED message. Same text on ntfy and Telegram.
        ex.tg(msg)
        ex.push("New positions: " + str(len(fresh)), msg, mirror=False)
        ex.send(f"Bets new positions: {len(fresh)}", msg + "\n\n" + " ".join(t for t, _ in fresh))
        out = ["", msg]
    return out


def main():
    import time as _t
    now = datetime.now(timezone.utc)
    lines = [f"BALANCES as of {now.astimezone(ET).strftime('%a %b %d %I:%M %p ET')} ({now.strftime('%Y-%m-%dT%H:%M:%SZ')})", ""]
    for fn in (prophetx, kalshi, pmus):
        t0 = _t.time()
        try:
            lines.append(fn())
        except Exception as e:
            lines.append(f"{fn.__name__}: unavailable ({str(e)[:80]})")
        print(f"balance read {fn.__name__}: {_t.time() - t0:.0f}s")   # timing only
    try:
        lines += novig()
    except Exception as e:
        lines.append(f"Novig: unavailable ({str(e)[:80]})")
    kay = _num(os.environ.get("KAY_HARDROCK"))
    try:
        hw, hv = hardrock_manual()
    except Exception:
        hw, hv = None, {}
    if hv:
        TOT["hardrock"] = hv["total"]
        lines.append(f"Hard Rock (manual, from Peter's app {hw.astimezone(ET).strftime('%a %b %d %I:%M %p')}): "
                     f"cash {money(hv.get('cash'))} | open bets {money(hv.get('open'))} | total {money(hv['total'])}"
                     + (f" | Kay's bucket inside: {money(kay)}" if kay is not None else ""))
    else:
        lines.append("Hard Rock: unavailable (no read path; never guessed)"
                     + (f" | Kay's bucket (Hard Rock only): {money(kay)}, manual figure from Peter" if kay is not None else ""))
    lines += week_compare(now)
    try:
        lines += new_positions()
    except Exception as e:
        lines.append(f"New positions: check failed ({str(e)[:60]})")
    lines += ["", "Read-only. Exposure = money in open bets (cost); Kalshi = market exposure; ProphetX = open stake.",
              "Sent hourly and right after any live bot order."]
    reason = os.environ.get("BAL_REASON", "hourly")
    ex.send(f"Bets balances ({reason})", "\n".join(lines))
    print(f"Balances emailed ({reason}); {len(lines)} lines.")   # nothing financial in the public log


if __name__ == "__main__":
    main()
