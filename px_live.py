#!/usr/bin/env python3
"""
ProphetX LIVE order placement for the executor (Oct 26, 2026). The ONLY file with real-money order code.

Every order goes through place(), which refuses unless ALL of these hold (fail closed):
  1. EXEC_LIVE == "on" (GitHub repo variable; the permanent off switch)
  2. no "STOP" on Peter's ntfy topic newer than the last "GO" (quick pause from the phone; ntfy keeps ~12 h)
  3. stake <= MAX_ORDER ($415 hard guard against a bad price/unit; Nov 9, $300 unit: -130 risks $390)
  4. today's ProphetX result for orders placed today is above -DAILY_STOP ($3,000; Peter Nov 11); unreadable = refuse
  5. fillOrKill at a limit price: it fills now at that price or better, or nothing happens; nothing rests
Oct 27: the daily stop counts ONLY the bot's own orders (registry = order ids in the executor's
'Bets LIVE' email ledgers, set by the executor via set_bot_orders); Peter's manual ProphetX bets are ignored. Registry
unreadable = refuse (fail closed).
After the order: reads the fills back (get_trades for the order id) and reports what actually filled. If a fill comes
back bigger than MAX_ORDER, live is paused (ntfy STOP posted) until Peter sends GO.
Keys: PROPHETX_TRADE_ACCESS_KEY / PROPHETX_TRADE_SECRET_KEY (GitHub Secrets only). Public log: no amounts.
PX_QTY_MEANS: "stake" (default) or "to_win" - what submit_order's quantity means; the $1 live test confirms it.
"""
import json
import os
import time
import urllib.error
import urllib.request
import uuid
from datetime import datetime, timezone
from zoneinfo import ZoneInfo

ET = ZoneInfo("America/New_York")
BASE = os.environ.get("PX_BASE", "") or "https://cash.api.prophetx.co/partner"
ACCESS = (os.environ.get("PROPHETX_TRADE_ACCESS_KEY") or "").strip()
SECRET = (os.environ.get("PROPHETX_TRADE_SECRET_KEY") or "").strip()
LIVE = (os.environ.get("EXEC_LIVE") or "off").strip().lower() == "on"
MAX_ORDER = float(os.environ.get("EXEC_MAX_ORDER", "") or "415")   # Nov 9: $300 to win at the -130 cap risks $390
DAILY_STOP = float(os.environ.get("EXEC_DAILY_STOP", "") or "3000")   # Nov 11 (Peter): 2250 -> 3000
# external_id PREFIX (Peter, Nov 10: "make the cleaner fix"). Orders were submitted with a BARE
# uuid4, which carries no mark - so nothing in ProphetX's own order list says "bot", and the only
# way to tell a bot trade from one of Peter's is the Gmail ledger that bot_orders() reads. That
# makes Gmail load-bearing for attribution, and the daily stop depends on attribution: an order
# placed whose ledger email never sent is silently excluded from today_result, so the stop
# undercounts. A kill mid-run (the executor's 20-minute timeout does exactly this) is enough.
#
# A prefix WOULD make the venue self-describing - except it does not work here, so it defaults OFF.
#
# MEASURED, Nov 10, via positions.py's field probe over 100 real trades. A ProphetX trade carries:
#     fee, id, matched_at, order_id, price, profit, quantity, status, strike, strike_id,
#     winning_status
# external_id is NOT among them. So a prefixed external_id is invisible at the point attribution
# actually happens - matching a SETTLED TRADE back to "the bot placed this" - and the only field
# linking a trade to an order is order_id, which is the venue's id and not ours.
#
# Therefore the Gmail registry CANNOT be retired, and this prefix cannot replace it. Defaulting to
# "" keeps what is sent today byte-for-byte unchanged, rather than carrying an untested change to a
# live order field for no benefit: if ProphetX were to reject a longer external_id the order is
# refused, which costs a real play to buy nothing.
#
# The code path stays because it costs nothing and the prefix becomes useful the moment an orders
# endpoint (as opposed to get_trades) is confirmed to return external_id - then order_id could be
# mapped back without Gmail. I am not guessing at such an endpoint; guessing at an undocumented
# route is the mistake that cost hours on Polymarket's cancel path.
EXT_PREFIX = os.environ.get("PX_EXT_PREFIX", "")
# NON-PROPHETX MONEY AT RISK TODAY, and the daily stop's single source of truth.
#
# THE BUG THIS FIXES (Nov 10, Peter's finding). There were two preflights applying the same stop
# to different numbers. book_live.preflight() computed res - EXPO - risk, so a Kalshi, Novig or
# Polymarket US order counted ProphetX's result PLUS every other book's risk PLUS itself. But
# px_live.preflight() tested res alone, so a PROPHETX order saw only ProphetX. With $2,000 at risk
# elsewhere and ProphetX at -$500, a Kalshi order was refused at a -$2,500 worst case while a
# ProphetX order saw -$500 and was ALLOWED - ProphetX could bet straight through the aggregate
# stop.
#
# book_live binds its EXPO to THIS dict (EXPO = px_live.OTHER), so every place that already
# increments exposure writes here and both preflights read the same number with no call sites
# rewritten. The store lives in px_live because book_live imports px_live, not the reverse.
OTHER = {"today": 0.0}


def set_other_exposure(d):
    OTHER["today"] = float(d or 0)
QTY_MEANS = (os.environ.get("PX_QTY_MEANS") or "stake").strip().lower()
TOPIC = os.environ.get("NTFY_TOPIC", "")
_T = {"token": None}
BOT = {"ids": None}
LAST = {"res": None}   # today's bot ProphetX result from the last passing preflight (book_live adds other books)   # order ids the bot placed (from the executor's Gmail ledger); None = unknown -> refuse


def set_bot_orders(ids):
    BOT["ids"] = None if ids is None else {str(i) for i in ids}


def add_bot_order(oid):
    if BOT["ids"] is not None and oid:
        BOT["ids"].add(str(oid))


def _mine(tr):
    ids = BOT["ids"] or set()
    return [t for t in tr if str(t.get("order_id")) in ids]


def _call(path, body=None):
    import book_check as _bc   # Oct 31: same global ProphetX pace as the price checks (parallel-safe)
    for i in range(4):
        _bc.px_pace()
        req = urllib.request.Request(BASE + path, data=json.dumps(body).encode() if body is not None else None,
                                     method="POST" if body is not None else "GET",
                                     headers={"Content-Type": "application/json", "Accept": "application/json",
                                              **({"Authorization": f"Bearer {_T['token']}"} if _T["token"] else {})})
        try:
            with urllib.request.urlopen(req, timeout=20) as r:
                out = json.loads(r.read().decode() or "{}")
            return out
        except urllib.error.HTTPError as ex:
            if ex.code == 429 and i < 3:
                time.sleep(int(ex.headers.get("Retry-After") or 0) or 2 * (i + 1))
                continue
            raise


def login():
    if _T["token"]:
        return True
    if not (ACCESS and SECRET):
        return False
    d = _call("/auth/login", {"access_key": ACCESS, "secret_key": SECRET})
    _T["token"] = (d.get("data") or {}).get("access_token")
    return bool(_T["token"])


def trades():
    d = _call("/v4/mm/get_trades")
    return ((d.get("data") or {}).get("trades")) or []


def _ntfy_switch():
    """('STOP'|'GO'|None, when) - the newest STOP/GO message on Peter's ntfy topic. ntfy keeps ~12 h,
    so this ALONE cannot be the pause: see stop_state()."""
    if not TOPIC:
        return None, None
    try:
        with urllib.request.urlopen(f"https://ntfy.sh/{TOPIC}/json?poll=1&since=12h", timeout=15) as r:
            lines = r.read().decode().splitlines()
    except Exception:
        return "UNKNOWN", None
    last = (None, None, None)
    for ln in lines:
        try:
            m = json.loads(ln)
        except Exception:
            continue
        word = (m.get("message") or "").strip().upper()
        if word not in ("STOP", "GO"):
            continue
        # Nov 13 (Peter): "Never treat an automatic STOP notification as a user-issued STOP."
        # push() ALWAYS sets a Title header, and the bot used to publish body "STOP" with title
        # "STOP" from its own over-fill safety branch - so the bot's automatic pause arrived on the
        # same channel, in the same shape, as Peter typing STOP on his phone, and this reader threw
        # away the one field that separated them. A command is now only a command when it carries
        # NO title. The publisher side is fixed too (no bare command word is ever sent), so this is
        # belt and braces: either alone would close it, and an old bot-published STOP still sitting
        # in the retention window is rejected by this half.
        if (m.get("title") or "").strip():
            continue
        last = (word, m.get("time"), str(m.get("id") or ""))
    return last


def auto_pause(reason, source):
    """Latch an AUTOMATIC safety pause. Never publishes a command word: the bot does not issue
    manual commands to itself. Returns True when the latch was written.

    Fail-closed note: if the registry cannot be written the pause is NOT durable, so the caller's
    own notification is the only record - which is why the push below always goes out regardless."""
    try:
        import registry
        return bool(registry.enabled() and registry.put_auto_pause(reason, source))
    except Exception:
        return False


def _go_after(go_when, pause_ts):
    """True when a GO is strictly NEWER than the automatic pause it would clear.

    go_when is ntfy's epoch seconds; pause_ts is the ISO stamp written when the pause latched.
    UNPARSEABLE EITHER SIDE RETURNS FALSE - an unreadable ordering must leave the safety pause in
    place, because the failure that matters is resuming a bot that paused itself over an oversized
    fill, never refusing to resume one that is safe. Peter can always send a fresh GO."""
    try:
        from datetime import datetime, timezone as _tz
        g = datetime.fromtimestamp(int(go_when), _tz.utc)
        p = datetime.fromisoformat(str(pause_ts).replace("Z", "+00:00"))
        return g > p
    except Exception:
        return False


PAUSE = {"kind": "", "reason": "", "src": "", "at": ""}   # why the last stop_state() said STOP


def stop_state():
    """('STOP'|'GO'|'UNKNOWN'|None, when) - the pause, which PERSISTS until an explicit GO.

    Nov 12 (Peter): "Make STOP persist until explicit GO; message expiration must not resume
    trading." The switch used to be only the newest STOP/GO on ntfy, and ntfy keeps about 12 hours.
    A STOP therefore un-paused the bot by itself once the message aged out - trading resumed with
    no instruction from Peter, which is the opposite of what a kill switch is for.

    The STOP is now LATCHED in the registry. Once seen it is stored; every later run reads the
    stored latch whether or not ntfy still carries the message, and ONLY a GO newer than the
    latched STOP clears it. A GO is also stored, so the two cannot flip back and forth on
    retention alone.

    FAILS CLOSED throughout: an unreadable ntfy returns UNKNOWN (preflight refuses), and if the
    registry cannot be read while ntfy shows no switch at all, this returns UNKNOWN rather than
    None - an unreadable latch must never read as "not paused"."""
    got = _ntfy_switch()
    word, when = (got[0], got[1]) if isinstance(got, tuple) else (got, None)
    mid = got[2] if isinstance(got, tuple) and len(got) > 2 else None
    try:
        import registry
    except Exception:
        return word, when
    if not registry.enabled():
        return word, when          # no store configured: ntfy-only, as before

    stored = None
    try:
        stored = registry.switch_state()
    except Exception:
        stored = "ERROR"
    try:
        auto = registry.auto_pause_state()
    except Exception:
        auto = "ERROR"
    try:
        seen = registry.switch_cursor()
    except Exception:
        seen = "ERROR"

    # CURSOR (Nov 13, Peter: "old commands must never be replayed as new commands after a restart").
    # _ntfy_switch() polls a trailing 12h window with no memory, so the newest command in that
    # window was re-read as current on EVERY run for as long as ntfy retained it. A command is acted
    # on once; after that the LATCH carries its effect forward, which is what the latch is for.
    if word in ("STOP", "GO") and mid and isinstance(seen, list) and mid in seen:
        word, when = None, None    # already processed: fall through to the latches below

    # a fresh ntfy word is authoritative and is latched for later runs
    if word in ("STOP", "GO"):
        latched = False
        try:
            registry.put_switch(word, when)
            latched = True
        except Exception:
            pass                   # the live word still governs this run
        if word == "GO":
            # An explicit human GO is the ONLY thing that clears an automatic safety pause. It is a
            # deliberate decision to resume after seeing the reason, which is why no timer, retry or
            # "condition stopped tripping" path may do it.
            #
            # Nov 13, SECOND PASS (Peter: "a new manual GO must be required after the automatic
            # pause"). The cursor alone was not enough and I had this wrong: with the cursor lost -
            # one failed best-effort write, or a store restored from an older state - a GO still
            # inside ntfy's 12h window was re-processed and cleared an automatic pause that had
            # latched AFTER it. Proven by scenario test before this line existed. The cursor must
            # not be the only thing standing between an oversized fill and a resumed bot, so the
            # ORDER OF EVENTS is now enforced directly: a GO clears the pause only if the GO is
            # strictly NEWER than the pause it would clear. An older GO leaves it latched, and
            # Peter must send a new one.
            try:
                _auto = auto if isinstance(auto, dict) else None
                if _auto and _auto.get("reason") and not _go_after(when, _auto.get("ts")):
                    PAUSE.update(kind="auto", reason=str(_auto.get("reason")),
                                 src=str(_auto.get("source") or ""), at=str(_auto.get("ts") or ""))
                    return "STOP", _auto.get("ts")   # stale GO: the safety pause stands
                registry.clear_auto_pause()
            except Exception:
                pass
        if latched and mid and isinstance(seen, list):
            try:    # recorded ONLY after the latch wrote: a lost latch must not lose the command
                registry.put_switch_cursor(seen + [mid])
            except Exception:
                pass
        PAUSE.update(kind="user" if word == "STOP" else "", reason="")
        return word, when
    if got and got[0] == "UNKNOWN":
        PAUSE.update(kind="unknown", reason="")
        return "UNKNOWN", when     # could not read ntfy: refuse, latch untouched
    if stored == "ERROR" or auto == "ERROR":
        PAUSE.update(kind="unknown", reason="")
        return "UNKNOWN", None     # ntfy silent AND a latch unreadable: refuse
    # AUTOMATIC safety pause is checked BEFORE the user latch and reported separately: it blocks
    # exactly as hard, but "a fill exceeded the per-order maximum" and "Peter pressed STOP" are
    # different events with different remedies, and one message cannot stand for both.
    if isinstance(auto, dict) and auto.get("reason"):
        PAUSE.update(kind="auto", reason=str(auto.get("reason")), src=str(auto.get("source") or ""),
                     at=str(auto.get("ts") or ""))
        return "STOP", auto.get("ts")
    if isinstance(stored, dict) and stored.get("word") == "STOP":
        PAUSE.update(kind="user", reason="", at=str(stored.get("ts") or ""))
        return "STOP", stored.get("when")
    if isinstance(stored, dict) and stored.get("word") == "GO":
        PAUSE.update(kind="", reason="")
        return "GO", stored.get("when")
    PAUSE.update(kind="", reason="")
    return None, None


def tg_mirror(text):
    """Oct 27 (Peter): every ntfy push is mirrored to Telegram (@sharp_fills_bot) so all alerts land in one place.
    Secrets TELEGRAM_BOT_TOKEN / TELEGRAM_CHAT_ID; missing or failing = silently skipped. ntfy is unchanged and always
    fires first. Nothing is printed to the public log."""
    tok, chat = (os.environ.get("TELEGRAM_BOT_TOKEN") or "").strip(), (os.environ.get("TELEGRAM_CHAT_ID") or "").strip()
    if not tok or not chat:
        return
    # Nov 22 (Peter): colour symbol + bold header on EVERY message. Formatting only. HTML first,
    # symbolled plain text as the fallback - a malformed entity must never cost an alert.
    import paid_data
    if paid_data.telegram_off():   # Dec 21 (Peter: "turn all telegram off") - logged, not sent
        print("TELEGRAM OFF: message not sent")
        return
    import tg_format
    rich, plain = tg_format.decorate(text)
    for payload in ({"chat_id": chat, "text": rich[:3500], "parse_mode": "HTML"},
                    {"chat_id": chat, "text": plain[:3500]}):
        try:
            req = urllib.request.Request(f"https://api.telegram.org/bot{tok}/sendMessage",
                                         data=json.dumps(payload).encode(), method="POST",
                                         headers={"Content-Type": "application/json"})
            if bool((json.loads(urllib.request.urlopen(req, timeout=15).read().decode()) or {}).get("ok")):
                return
        except Exception:
            print("telegram mirror failed")


def push(title, body, tags="moneybag"):
    if not TOPIC:
        return
    try:
        req = urllib.request.Request(f"https://ntfy.sh/{TOPIC}", data=body.encode(), method="POST",
                                     headers={"Title": title.encode("ascii", "ignore").decode(), "Priority": "high", "Tags": tags})
        urllib.request.urlopen(req, timeout=15).read()
    except Exception:
        pass
    if body.strip().upper() not in ("STOP", "GO"):   # the switch word itself stays on ntfy only
        tg_mirror(f"{title}\n{body}")


def trade_fields(tr):
    """The FIELD NAMES present on the venue's trade objects. Names only - never values.

    This settles the one unknown blocking removal of the Gmail order registry. Attribution could
    move to the external_id prefix ONLY if the venue returns external_id on a TRADE; today _mine()
    matches on order_id against ids read from Gmail, and nothing in this file ever reads
    external_id back off a trade, so whether it comes back at all is unverified.

    Printing values would put money in a public log, so this returns the key names and the count.
    If "external_id" appears here, attribution can move to the prefix and Gmail stops being
    load-bearing. If it does not, the Gmail registry must stay and the prefix is only useful for
    reading ProphetX's own UI."""
    keys = set()
    for t in (tr or [])[:40]:
        if isinstance(t, dict):
            keys |= set(t.keys())
    return sorted(keys)


def today_result(tr):
    """Result of the BOT's ProphetX trades matched today (ET): settled profit/loss after the 2% fee; open = 0.
    None if the bot-order registry is unknown (fail closed)."""
    if BOT["ids"] is None:
        return None
    today = datetime.now(ET).date()
    tot = 0.0
    for t in _mine(tr):
        try:
            when = datetime.fromisoformat(str(t.get("matched_at")).replace("Z", "+00:00")).astimezone(ET).date()
        except Exception:
            continue
        if when != today:
            continue
        ws = str(t.get("winning_status") or "").lower()
        p = float(t.get("profit") or 0)
        if ws in ("profit", "win", "won"):
            tot += abs(p) * 0.98
        elif ws in ("loss", "lose", "lost"):
            tot -= stake_of(t)   # 'profit' is the potential win (the $1 test showed 0.81 on an open $1 at -123), so a loss = the stake
    return round(tot, 2)


def stake_of(t):
    q = float(t.get("quantity") or 0)
    if QTY_MEANS == "stake":
        return q
    pr = int(t.get("price") or 0)
    return q * abs(pr) / 100 if pr < 0 else (q * 100 / pr if pr else q)


def qty_for(stake, price):
    """submit_order quantity for a stake at this American price."""
    if QTY_MEANS == "stake":
        return round(stake, 2)
    return round(stake * 100 / abs(price), 2) if price < 0 else round(stake * price / 100, 2)


def preflight():
    """(ok, reason). Every check here must pass before any order (fail closed)."""
    if not LIVE:
        return False, "live is off (EXEC_LIVE is not 'on')"
    if not (ACCESS and SECRET):
        return False, "no ProphetX trading key"
    s, _ = stop_state()
    if s == "STOP":
        # Nov 13 (Peter): the reason must say WHICH kind of pause, because the remedies differ.
        # A user STOP is cleared by sending GO. An automatic safety pause names the condition that
        # tripped, and GO still clears it - but only after Peter has seen what tripped.
        if PAUSE.get("kind") == "auto":
            return False, (f"AUTOMATIC SAFETY PAUSE ({PAUSE.get('src') or 'safety'}"
                           f"{', ' + PAUSE['at'] if PAUSE.get('at') else ''}): {PAUSE.get('reason')}"
                           " - this was NOT a STOP from Peter. Check the venue, then send GO to resume.")
        return False, "paused: USER STOP (send GO to resume)"
    if s == "UNKNOWN":
        return False, "couldn't read the STOP switch or its latch (fail closed)"
    try:
        if not login():
            return False, "ProphetX trading login failed"
        res = today_result(trades())
    except Exception as ex:
        return False, f"couldn't read today's ProphetX result ({str(ex)[:60]})"
    if res is None:
        return False, "today's result unreadable (bot-order registry unknown)"
    # The aggregate stop: ProphetX's result AND the money at risk on every other book. Testing
    # res alone is what let ProphetX bet through a stop the other books were already refusing.
    worst = res - OTHER["today"]
    if worst <= -DAILY_STOP:
        return False, (f"daily stop hit (ProphetX today {res:+,.2f}, other books risked "
                       f"${OTHER['today']:,.2f} -> {worst:+,.2f} <= -{DAILY_STOP:,.0f})")
    LAST["res"] = res
    return True, f"ok (today {res:+,.2f})"


def place(strike_id, limit_price, stake, label=""):
    """One fillOrKill order. Returns {"status": placed|refused|error, ...}. Never retries a placed order."""
    ok, why = preflight()
    if not ok:
        return {"status": "refused", "reason": why}
    if stake <= 0 or stake > MAX_ORDER + 1e-9:
        return {"status": "refused", "reason": f"stake {stake:.2f} outside 0-{MAX_ORDER:.0f}"}
    if not strike_id or not limit_price:
        return {"status": "refused", "reason": "missing strike or price"}
    ext = EXT_PREFIX + str(uuid.uuid4())
    order = {"external_id": ext, "strike_id": strike_id, "price": int(limit_price), "quantity": qty_for(stake, int(limit_price)),
             "order_strategy": "fillOrKill"}
    try:
        resp = _call("/v4/mm/submit_order", order)
    except urllib.error.HTTPError as ex:
        try:
            msg = ex.read().decode()[:300]
        except Exception:
            msg = str(ex)
        return {"status": "error", "reason": f"submit_order HTTP {ex.code}: {msg}", "order": order}
    except Exception as ex:   # timeout etc.: the order MAY exist - never resubmit blindly
        return {"status": "error", "reason": f"submit_order unclear ({str(ex)[:80]}); check My Trades before any retry",
                "order": order}
    o = ((resp.get("data") or {}).get("order") or {})
    oid = o.get("order_id") or o.get("id")
    time.sleep(3)
    filled, avg = 0.0, None
    try:
        mine = [t for t in trades() if str(t.get("order_id")) == str(oid)] if oid else []
        for _ in range(2):   # Oct 28: get_trades can lag the match - read twice more before calling it "no fill"
            if mine or not oid:
                break
            time.sleep(5)
            mine = [t for t in trades() if str(t.get("order_id")) == str(oid)]
        filled = round(sum(stake_of(t) for t in mine), 2)
        if mine:
            avg = round(sum(int(t.get("price") or 0) * stake_of(t) for t in mine) / max(filled, 1e-9))
    except Exception:
        mine = None
    add_bot_order(oid)
    out = {"status": "placed", "order_id": oid, "external_id": ext, "order": order, "filled_stake": filled,
           "avg_price": avg, "fills_read": mine is not None, "response": json.dumps(resp)[:400]}
    if filled > MAX_ORDER + 0.5:   # fill bigger than allowed: pause everything
        # Nov 13 (Peter): this used to publish body "STOP" to the COMMAND channel, which the switch
        # reader then read back as a user-issued STOP. The bot must never issue a manual command to
        # itself. The pause is now LATCHED IN THE REGISTRY with its reason, so it still blocks every
        # lane exactly as hard - the safety behaviour is unchanged, only its provenance is honest.
        auto_pause(f"ProphetX fill ${filled:,.2f} exceeded the ${MAX_ORDER:,.0f} per-order maximum", "prophetx")
        push("Live PAUSED: fill too big", f"{label}\nFilled ${filled:,.2f} > ${MAX_ORDER:,.0f} max. Live is paused "
             "(AUTOMATIC SAFETY PAUSE, not a STOP from you). Check My Trades, then send GO to resume.", "rotating_light")
        out["paused"] = True
    return out
