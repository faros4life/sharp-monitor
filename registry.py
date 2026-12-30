"""The bot's own durable registry, in a PRIVATE GitHub repo instead of Gmail.

Nov 11 (Peter: "we need to get rid of checking emails", "private on github", "only important
things go in it", "lets keep it the same so we can compare apples to apples").

WHY THIS EXISTS. Gmail became the registry because sharp-monitor is public and the repo rules keep
money out of it. The cost, measured on Nov 11: bot_orders() spent 79.3s - 90% of everything PERF
could see - doing one SEARCH plus a full RFC822 fetch per email across four days of ~200 run
emails, and already_handled() spent roughly 30s per candidate on unbounded X-GM-RAW searches. All
four exchanges together took 5s. Gmail was never a database and it was the entire bottleneck.

WHAT IS STORED - only what must survive a run, nothing else:
  orders   placed orders: client_id, order_id, book, stake, filled_stake, et_day, key
  intents  write-ahead records: client_id, book, stake, et_day, key, ts, cleared
  handled  dedupe: token -> {outcome, ts}
No prices, no fee models, no ledger detail, no run reports. Those stay in email, where Peter reads
them and no machine depends on them.

WINDOW: KEEP_DAYS = 4
STRIKE_KEEP_DAYS = 30   # identities are immutable; this only bounds the file size, the same window bot_orders() uses on Gmail. Peter asked for a week and then
chose to keep it at four so the before/after speed comparison stays apples to apples; in this store
the window costs nothing, so widening it later is a one-line change with no performance effect.

SAFETY. Nothing here can place or price a bet. It is a store.
  - Absent token  -> enabled() is False and every read returns None, which callers must treat
                     exactly as an unreadable Gmail registry: fail closed. Shipping this module
                     before the secret exists therefore changes no behaviour at all.
  - Unreadable    -> load() returns None. Never an empty registry, because an empty registry reads
                     as "no exposure today" and that is fail-OPEN on money.
  - Concurrent    -> writes use the blob sha as an optimistic lock and retry on conflict, because
                     overlapping executor runs are normal here (cancel-in-progress is false).
  - Lossless      -> a write merges into what is already there; it never replaces the file wholesale.
"""
import base64
import json
import os
import random
import time
import urllib.error
import urllib.request
from datetime import datetime, timedelta, timezone

REPO = os.environ.get("REGISTRY_REPO") or "faros4life/novig-runner"
PATH = os.environ.get("REGISTRY_PATH") or "registry/bot_registry.json"
KEEP_DAYS = 4
STRIKE_KEEP_DAYS = 30   # identities are immutable; this only bounds the file size
API = "https://api.github.com"
EMPTY = {"orders": [], "intents": [], "handled": {}, "strikes": {}, "manual": []}


def token():
    return (os.environ.get("REGISTRY_TOKEN") or "").strip()


def enabled():
    """False until Peter creates the secret. Callers then stay on the Gmail path unchanged."""
    return bool(token())


def _call(method, url, body=None, timeout=20):
    req = urllib.request.Request(
        url, data=json.dumps(body).encode() if body is not None else None, method=method,
        headers={"Authorization": f"Bearer {token()}", "Accept": "application/vnd.github+json",
                 "X-GitHub-Api-Version": "2022-11-28", "User-Agent": "sharp-monitor",
                 # Nov 12 (Peter, Priority 1): the contents API is served through a cache, and this
                 # GET carried no cache directive, so a read taken straight after a PUT could be
                 # answered with the PRE-WRITE blob. That is a candidate cause of the intermittent
                 # "read-back FAILED", and it is strictly a STRENGTHENING of the read: it can only
                 # make the store harder to believe, never easier. The read-back requirement itself
                 # is untouched - a probe that does not come back still FAILS.
                 "Cache-Control": "no-cache",
                 **({"Content-Type": "application/json"} if body is not None else {})})
    try:
        with urllib.request.urlopen(req, timeout=timeout) as r:
            raw = r.read()
            return r.status, (json.loads(raw) if raw else {})
    except urllib.error.HTTPError as e:
        raw = e.read()
        try:
            return e.code, json.loads(raw) if raw else {}
        except Exception:
            return e.code, {}
    except Exception:
        return 0, {}


def _fetch():
    """(data, sha). (None, None) if the store cannot be read - NEVER ({}, None)."""
    st, r = _call("GET", f"{API}/repos/{REPO}/contents/{PATH}")
    if st == 404:
        return dict(EMPTY), None          # not created yet: a genuinely empty store, no sha
    if st != 200 or not isinstance(r, dict) or "content" in r and not isinstance(r.get("content"), str):
        return None, None
    try:
        data = json.loads(base64.b64decode(r["content"]).decode())
    except Exception:
        return None, None
    if not isinstance(data, dict):
        return None, None
    for k, v in EMPTY.items():
        data.setdefault(k, type(v)())
    return data, r.get("sha")


def read_json(path, timeout=15):
    """Any JSON file in the registry repo, read-only. (data, None) or (None, reason).

    Nov 18 (Peter): the Novig venue snapshots (snapshot/novig_orders.json, snapshot/novig_fills.json)
    live in this same private repo and are written by the home runner. The exposure reconciliation
    reads them through the credential that already exists rather than opening a second path to the
    venue. A failure returns a REASON, never an empty document: the caller must be able to tell
    "no orders" from "could not read", because the second one must release nothing.
    """
    if not token():
        return None, "no registry token"
    try:
        st, r = _call("GET", f"{API}/repos/{REPO}/contents/{path}", timeout=timeout)
    except Exception as ex:
        return None, f"call failed: {str(ex)[:60]}"
    if st != 200 or not isinstance(r, dict) or not isinstance(r.get("content"), str):
        return None, f"http {st}"
    if r.get("encoding") == "none" and not r["content"] and r.get("sha"):
        # Dec 20: the contents API sends NO content for files over 1 MB (encoding "none") - prints/state.json crossed
        # it and every poll read "unparseable". Such files are read through the git blob of the same sha instead.
        try:
            st, r = _call("GET", f"{API}/repos/{REPO}/git/blobs/{r['sha']}", timeout=timeout)
        except Exception as ex:
            return None, f"blob call failed: {str(ex)[:50]}"
        if st != 200 or not isinstance(r, dict) or not isinstance(r.get("content"), str):
            return None, f"blob http {st}"
    try:
        return json.loads(base64.b64decode(r["content"]).decode()), None
    except Exception as ex:
        return None, f"unparseable: {str(ex)[:40]}"


def _now_s(now=None):
    return (now or datetime.now(timezone.utc)).strftime("%Y-%m-%dT%H:%M:%SZ")


def _cutoff():
    return (datetime.now(timezone.utc) - timedelta(days=KEEP_DAYS)).strftime("%Y-%m-%d")


def _row_day(r):
    """The day a stored row belongs to. Ledger rows carry decided_utc (an ISO timestamp); the
    narrower order and intent records carry et_day. Accepting both matters: pruning on et_day alone
    silently dropped every backfilled ledger row the moment it was written."""
    # Nov 29 (Peter): run_start_utc and alert_utc added. 16 ledger rows had no decided_utc and were
    # therefore KEPT forever as "undated" - and charged to every day by the daily stop. Every one of
    # them carries both of these, so the row was never undated, only read from an empty field.
    for k in ("et_day", "decided_utc", "run_start_utc", "alert_utc"):
        v = str((r or {}).get(k) or "")
        if v:
            return v[:10]
    return ""


PAST_GRACE_H = 6   # a leg is cleared this long after its game starts - nothing pre-game can follow


def _clear_past_legs(data, now=None):
    """Drop unit-reservation legs for games that have STARTED (Peter, Nov 29: "all games that have
    passed should be cleared daily"). Returns (dropped, stamped, kept). Mutates data; idempotent, so
    _commit may re-apply it on a conflict.

    Legs were never pruned at all, so every open leg lived forever - and because a play key carries no
    date, a rematch (division games, a playoff series) would inherit the old game's open leg and find
    its per-play budget already spent. Clearing after the start cannot release live exposure: the bot
    only bets pre-game, resting bids expire at T-30, and P&L and the daily stop read order rows and
    fills, never these legs.

    The start comes from the stored order rows (start_utc), matched on the play key with or without a
    lane prefix. A leg whose start cannot be found is KEPT and stamped seen_utc; it is cleared only once
    it has been seen for KEEP_DAYS, longer than any lead time the lanes allow. Unknown is never dropped
    on first sight."""
    now = now or datetime.now(timezone.utc)
    starts = {}
    for o in data.get("orders") or []:
        k, st = str((o or {}).get("key") or "").lower(), str((o or {}).get("start_utc") or "")
        if not k or not st:
            continue
        for kk in {k, k.split("|", 1)[1] if k.count("|") >= 4 else k}:
            starts[kk] = max(starts.get(kk, ""), st)
    ur = data.get("unit_reservations")
    if not isinstance(ur, dict):
        return 0, 0, 0
    keep, dropped, stamped = [], 0, 0
    cut_start = now - timedelta(hours=PAST_GRACE_H)
    cut_seen = now - timedelta(days=KEEP_DAYS)
    for leg in ur.get("legs") or []:
        st = starts.get(str((leg or {}).get("key") or "").lower(), "")
        try:
            past = bool(st) and datetime.fromisoformat(st.replace("Z", "+00:00")) < cut_start
        except ValueError:
            past = False
        if past:
            dropped += 1
            continue
        if not st:
            seen = str(leg.get("seen_utc") or "")
            if not seen:
                leg["seen_utc"] = now.strftime("%Y-%m-%dT%H:%M:%SZ")
                stamped += 1
            else:
                try:
                    if datetime.fromisoformat(seen.replace("Z", "+00:00")) < cut_seen:
                        dropped += 1
                        continue
                except ValueError:
                    pass
        keep.append(leg)
    ur["legs"] = keep
    return dropped, stamped, len(keep)


def clear_past_games():
    """Persist the daily clear of past-game legs. CAS-safe through _commit. Returns counts or None.

    Legs ONLY. The order/intent window is deliberately NOT written back: reporting_ledger.py reads the
    raw file ("no prune") for reporting history, so persisting the 4-day window would delete rows a
    report depends on. Orders stay hidden-on-read exactly as before."""
    out = {}

    def merge(d):
        out["dropped"], out["stamped"], out["kept"] = _clear_past_legs(d)
    return out if _commit(merge) else None


def _prune(data):
    """Drop rows outside the window. Small and bounded: ~10 orders a day keeps this a few KB.

    A row with NO usable date is KEPT, not dropped: losing a row under-counts exposure, and
    over-keeping only costs a few bytes."""
    cut = _cutoff()
    data["orders"] = [o for o in data.get("orders") or [] if _row_day(o) == "" or _row_day(o) >= cut]
    data["intents"] = [i for i in data.get("intents") or [] if _row_day(i) == "" or _row_day(i) >= cut]
    data["handled"] = {k: v for k, v in (data.get("handled") or {}).items()
                       if str((v or {}).get("ts") or "")[:10] >= cut}
    # Strike identities never go stale - a strike_id means one selection in one market forever - so
    # they are kept far longer than the order window; the cap exists only to bound the file.
    scut = (datetime.now(timezone.utc) - timedelta(days=STRIKE_KEEP_DAYS)).strftime("%Y-%m-%d")
    data["strikes"] = {k: v for k, v in (data.get("strikes") or {}).items()
                       if str((v or {}).get("ts") or "")[:10] >= scut}
    return data


def load():
    """The whole registry, pruned. None if unreadable or not configured - callers FAIL CLOSED."""
    if not enabled():
        return None
    data, _ = _fetch()
    return None if data is None else _prune(data)


def _commit(merge, tries=4):
    """Read, merge, write, with the sha as an optimistic lock. True only on a confirmed write.

    Overlapping runs are routine here, so a conflict is expected rather than exceptional: on 409
    or 422 the file is re-read and the merge re-applied to whatever is there now. The merge
    function must be additive - it is called again on retry, so it has to be safe to repeat."""
    if not enabled():
        return False
    for attempt in range(tries):
        data, sha = _fetch()
        if data is None:
            return False                   # unreadable: never write over what we cannot see
        # Nov 12 (Peter): a merge may return False to mean "nothing to change" - the PUT is then
        # skipped and the call still succeeds. claim_token() asks about up to 30 tokens a run and
        # wrote the file EVERY time, winner or not: ~60 read-modify-writes a run against the one
        # file duplicate blocking reads, which is contention it does not need. Atomicity is intact
        # because a claim that does not win has nothing to store.
        if merge(data) is False:
            return True
        _prune(data)
        body = {"message": "registry update", "branch": os.environ.get("REGISTRY_BRANCH") or "main",
                "content": base64.b64encode(json.dumps(data, separators=(",", ":"),
                                                       sort_keys=True).encode()).decode()}
        if sha:
            body["sha"] = sha
        st, _ = _call("PUT", f"{API}/repos/{REPO}/contents/{PATH}", body)
        if st in (200, 201):
            return True
        if st not in (409, 422):
            return False
        time.sleep(0.4 * (attempt + 1))
    return False



def put_json(path, obj, message="health update", tries=6):
    """Dec 10 (Peter, lane health): write ONE small JSON document at `path` in the registry repo (overwrite), e.g. the
    BM1 watcher's 5-minute window and the lane-health heartbeat. Never the order registry itself (PATH is refused) -
    those writes keep their own merge and reservation rules. True only when GitHub confirms the write.
    Dec 29 (Peter: "Yes"): over 100 saves an hour share this repo and three back-to-back tries lost the race 25-30 times a
    day. It now waits between tries (random, so two jobs do not collide again; about 13 seconds at most in all) and a save
    that still fails prints the HTTP codes it got - codes only, never content."""
    if not enabled() or not path or path == PATH:
        return False
    url = f"{API}/repos/{REPO}/contents/{path}"
    content = base64.b64encode(json.dumps(obj, separators=(",", ":"), sort_keys=True).encode()).decode()
    codes = []
    for n in range(tries):
        if n:
            time.sleep(min(0.5 * 2 ** (n - 1), 4) * random.uniform(0.5, 1.0))
        st, r = _call("GET", url)
        sha = r.get("sha") if st == 200 and isinstance(r, dict) else None
        if st not in (200, 404):
            codes.append(f"read {st}")
            continue
        body = {"message": message, "branch": os.environ.get("REGISTRY_BRANCH") or "main", "content": content,
                **({"sha": sha} if sha else {})}
        st2, _ = _call("PUT", url, body)
        if st2 in (200, 201):
            return True
        codes.append(f"write {st2}")
    print(f"registry save failed after {tries} tries: {', '.join(codes)}", flush=True)
    return False


def _put_with_sha(data, sha):
    """ONE conditional registry write for atomic reservations (review branch only).

    No automatic retry or merge. A lost SHA race returns False, so the caller
    must re-read and re-evaluate its exposure budget before trying again.
    An unreadable store, no token or missing SHA fails closed. Existing _commit()
    retains its separate additive merge/retry semantics.
    """
    if not enabled() or not isinstance(data, dict) or not sha:
        return False
    try:
        body = {"message": "registry atomic reservation update",
                "branch": os.environ.get("REGISTRY_BRANCH") or "main",
                "content": base64.b64encode(json.dumps(
                    data, separators=(",", ":"), sort_keys=True).encode()).decode(),
                "sha": sha}
        st, _ = _call("PUT", f"{API}/repos/{REPO}/contents/{PATH}", body)
        return st in (200, 201)
    except Exception:
        return False


def _upsert(rows, row, key="client_id"):
    """Replace the row with the same money identity, else append. Keeps one row per order."""
    ident = row.get(key)
    for i, existing in enumerate(rows):
        if ident is not None and existing.get(key) == ident:
            rows[i] = {**existing, **row}
            return
    rows.append(row)


def _rid(row):
    """Stable identity of a ledger row: the money identity (client_id) when there is one, else the
    venue order id. Matches bot_orders()'s own `cid or oid` rule, so dedupe agrees across stores."""
    for key in ("live_order", "live_rest"):
        lo = row.get(key) or {}
        if lo.get("order_id") or lo.get("client_id"):
            return str(lo.get("client_id") or lo.get("order_id"))
    for x in row.get("live_more") or []:
        x = x or {}
        if x.get("order_id") or x.get("client_id"):
            return str(x.get("client_id") or x.get("order_id"))
    return None


def put_rows(rows):
    """Store LEDGER ROWS verbatim - the same shape bot_orders() already parses out of Gmail.

    Stored rather than a narrower schema on purpose: no translation layer means no second place for
    the accounting rules to drift. A row carries exactly what the daily stop and duplicate blocking
    need (key, source, decided_utc and the live_order / live_rest / live_more records with their
    status, book, stakes, order_id and client_id) and nothing else."""
    keep = [r for r in rows if _rid(r)]
    if not keep:
        return True

    def merge(d):
        cur = d.setdefault("orders", [])
        for r in keep:
            rr = dict(r, _rid=_rid(r))
            # Dec 7 (Peter: "Fix it"): a write-ahead INTENT row and its CONFIRMED order row share one _rid (the client
            # id). A Gmail backfill writes rows in IMAP order, not time order, and at 3:35 AM ET it wrote the Dec 4
            # Spurs-Mavericks intent AFTER its confirmation: the merge replaced the placed leg with the intent leg,
            # the order looked lost, and every lane was blocked for a $300 order that had filled and settled.
            # A confirmed order is never demoted back to its intent. The other direction is unchanged.
            if _is_intent_leg(rr):
                ex = next((x for x in cur if x.get("_rid") == rr["_rid"]), None)
                if ex is not None and not _is_intent_leg(ex):
                    continue
            _upsert(cur, rr, key="_rid")
    return _commit(merge)


def _is_intent_leg(row):
    """True when the row's order leg is a write-ahead intent - the leg flag bot_orders() itself reads, not the
    row-level flag (a confirmed row merged over its intent keeps the row-level one)."""
    return bool((row.get("live_order") or {}).get("intent"))


def rows():
    """The stored ledger rows, or None if the store cannot be read."""
    d = load()
    return None if d is None else (d.get("orders") or [])


FRESH_MIN = 12   # a completeness claim older than this is not trusted (schedule fires every ~5 min)


def complete_through():
    """The date through which this store is known to hold EVERY row Gmail holds, or '' if unknown."""
    d = load()
    return "" if d is None else str((d.get("meta") or {}).get("complete_through") or "")


def is_complete(cut, now=None):
    """True only if the store claims completeness for `cut` AND that claim was refreshed recently.

    The freshness half exists because invalidate() is itself a WRITE. When writes are failing - the
    exact situation in which a newly placed order is missing from the store - invalidate() fails too
    and a stale marker would survive, sending the next run down the fast path on an incomplete store
    and UNDER-COUNTING exposure. A claim that must be re-asserted every run cannot outlive the
    ability to write it: one failed refresh and the next run is back on Gmail, which is always
    complete. Worst case is a single run on a store that is at most one run behind, and that run's
    own read happened before it placed anything."""
    d = load()
    if d is None:
        return False
    meta = d.get("meta") or {}
    if str(meta.get("complete_through") or "") < cut:
        return False
    stamp = str(meta.get("complete_at") or "")
    if not stamp:
        return False
    try:
        at = datetime.fromisoformat(stamp.replace("Z", "+00:00"))
    except Exception:
        return False
    age = ((now or datetime.now(timezone.utc)) - at).total_seconds()
    return 0 <= age <= FRESH_MIN * 60


def set_complete_through(day):
    """Assert completeness through `day`, stamped now. Must be re-asserted by every run that uses
    the fast path, or is_complete() stops trusting it."""
    stamp = datetime.now(timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ")

    def merge(d):
        d.setdefault("meta", {}).update({"complete_through": day, "complete_at": stamp})
    return _commit(merge)


def invalidate():
    """Clear the completeness marker, forcing the next run back onto Gmail.

    Called whenever a write to this store fails. Without it a failed write would leave an order
    missing from a store that still claimed to be complete, and the daily stop would UNDERCOUNT -
    fail-open on the one guard that caps a losing day. Falling back to a slow, complete Gmail read
    is always the right trade against that."""
    # Dec 7: also stamps WHEN, so a rebuild that started before this invalidation can see it and refuse to assert
    # completeness over it (assert_complete_since). Additive; complete_through is cleared exactly as before.
    return _commit(lambda d: d.setdefault("meta", {}).update({"complete_through": "", "invalidated_at": _now_s()}))


STRIKE_FIELDS = ("book", "game", "date", "mtype", "label")
# Kept when present, never REQUIRED: adding one of these to STRIKE_FIELDS would invalidate every
# record already cached, because strike_map() rejects a record missing any required field.
STRIKE_OPTIONAL = ("league", "start")


def strike_map():
    """{strike_id: {book, game, date, mtype, label, ...}} previously resolved, or {} if unreadable.

    Nov 11 (Peter): px_positions resolved every open strike_id on EVERY run by walking the whole
    ProphetX catalogue - one px_markets call per event across six leagues. Measured at 177.4s for
    45 calls when ProphetX was answering at 3.94s each, and it is pure repeated work: a strike_id
    names one selection in one market and never changes meaning.

    An ENTITY MAP ONLY. It answers "what IS this strike", never "what do you hold" or "what is it
    worth" - open trades and prices are always read live. A malformed entry is treated as a miss,
    so a corrupt cache degrades to the walk rather than to a wrong identity.

    Unreadable returns {} rather than None on purpose: here a miss costs a lookup, not safety, and
    the caller still blinds the venue if a strike ends up unresolved by an incomplete walk."""
    d = load()
    if d is None:
        return {}
    out = {}
    for sid, rec in (d.get("strikes") or {}).items():
        if isinstance(rec, dict) and all(rec.get(f) is not None for f in STRIKE_FIELDS):
            out[str(sid)] = rec
    return out


def put_strikes(newly):
    """Store newly resolved strike identities. Only complete records are written."""
    keep = {str(k): {f: v.get(f) for f in STRIKE_FIELDS}
                    | {f: v[f] for f in STRIKE_OPTIONAL if v.get(f) is not None}
            for k, v in (newly or {}).items()
            if isinstance(v, dict) and all(v.get(f) is not None for f in STRIKE_FIELDS)}
    if not keep:
        return True
    ts = datetime.now(timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ")
    for v in keep.values():
        v["ts"] = ts

    def merge(d):
        d.setdefault("strikes", {}).update(keep)
    return _commit(merge)


def tokens_complete(now=None):
    """True when the token store (xpid dedupe, xrty retry, xwp side-taken) is known to hold
    everything Gmail holds for the window AND that claim was refreshed recently.

    Same two-part rule as is_complete() for orders, and for the same reason: invalidate() is itself
    a write, so a claim that must be re-asserted every run cannot outlive the ability to write it.
    One failed refresh and the next run reads Gmail, which is always complete."""
    d = load()
    if d is None:
        return False
    meta = d.get("meta") or {}
    cut = (datetime.now(timezone.utc) - timedelta(days=KEEP_DAYS)).strftime("%Y-%m-%d")
    if str(meta.get("tok_complete_through") or "") < cut:
        return False
    stamp = str(meta.get("tok_complete_at") or "")
    if not stamp:
        return False
    try:
        at = datetime.fromisoformat(stamp.replace("Z", "+00:00"))
    except Exception:
        return False
    age = ((now or datetime.now(timezone.utc)) - at).total_seconds()
    return 0 <= age <= FRESH_MIN * 60


def set_tokens_complete():
    stamp = datetime.now(timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ")
    day = datetime.now(timezone.utc).strftime("%Y-%m-%d")

    def merge(d):
        d.setdefault("meta", {}).update({"tok_complete_through": day, "tok_complete_at": stamp})
    return _commit(merge)


def _stamp_fresh(stamp, now=None):
    """True when a completeness stamp is present, parseable and still inside FRESH_MIN.

    Nov 12 (Peter): the single freshness test, so touch_complete() and touch_tokens_complete()
    cannot disagree with is_complete() and tokens_complete() about what "still valid" means. A
    future stamp (negative age) is rejected too - a clock skew must not extend a claim.
    """
    stamp = str(stamp or "")
    if not stamp:
        return False
    try:
        at = datetime.fromisoformat(stamp.replace("Z", "+00:00"))
    except Exception:
        return False
    age = ((now or datetime.now(timezone.utc)) - at).total_seconds()
    return 0 <= age <= FRESH_MIN * 60


def touch_complete(now=None):
    """ORDERS twin of touch_tokens_complete(): refresh an ALREADY VALID claim, never create one.

    Nov 12 (Peter). bot_orders() re-asserts completeness at the end of its FAST path, so the claim
    stays alive while it is being used - but nothing refreshes it once it has gone stale, and only
    the Gmail backfill can set it again. That backfill lives in the run that is being killed for
    taking too long, so a single stale minute put the system on Gmail indefinitely: 495.6s inside
    held_sides(), ~79s in the executor.

    SAFETY. This is the claim the $2,000 per-lane daily risk and the global stop read through, so a
    falsely complete store is fail-OPEN on exposure, not merely slow. Three things make that
    impossible here: it refuses when no valid claim exists (which is exactly what invalidate()
    leaves behind after ANY failed order write), it re-checks under the optimistic lock in case
    another run invalidated in between, and it never touches complete_through - so it cannot widen
    the window the claim covers. An incomplete store still answers "not complete" and the caller
    still reads Gmail.
    """
    # Nov 12 (Peter, second pass). TWO DEFECTS, both fail-OPEN on exposure.
    #
    # 1. This checked only the WINDOW half (complete_through) and never the FRESHNESS half
    #    (complete_at), so a claim whose stamp had expired hours ago was re-stamped to now -
    #    resurrecting a claim nothing had re-verified. is_complete()'s own docstring names the
    #    scenario that makes this dangerous: when writes are failing, a newly placed order is
    #    missing from the store AND invalidate() fails too, so complete_through survives while the
    #    stamp goes stale. is_complete() then correctly answers "not complete" - and re-stamping
    #    undoes exactly that protection, declaring a store complete that is missing an order. The
    #    $2,000 per-lane risk and the global stop read through this, so that is fail-open, not slow.
    #
    # 2. _commit() treats a merge returning False as "nothing to change" and returns True, so the
    #    concurrent-invalidation branch reported SUCCESS to the caller. An aborted refresh must not
    #    look like a completed one, so the abort is recorded and returned as False.
    d = load()
    if d is None:
        return False                      # unreadable: assert nothing about it
    meta = d.get("meta") or {}
    cut = ((now or datetime.now(timezone.utc)) - timedelta(days=KEEP_DAYS)).strftime("%Y-%m-%d")
    if str(meta.get("complete_through") or "") < cut:
        return False                      # no valid claim - a refresh must never create one
    if not _stamp_fresh(meta.get("complete_at"), now):
        return False                      # EXPIRED: only the backfill may assert completeness again
    stamp = (now or datetime.now(timezone.utc)).strftime("%Y-%m-%dT%H:%M:%SZ")
    aborted = []

    def merge(d2):
        m2 = d2.setdefault("meta", {})
        # Re-checked under the optimistic lock: another run may have invalidated the claim, or let
        # it expire, between the pre-check and this write.
        if str(m2.get("complete_through") or "") < cut:
            aborted.append("invalidated")
            return False
        if not _stamp_fresh(m2.get("complete_at"), now):
            aborted.append("expired")
            return False
        m2["complete_at"] = stamp
    ok = _commit(merge)
    return bool(ok) and not aborted


def touch_tokens_complete(now=None):
    """Refresh the freshness stamp on an ALREADY VALID completeness claim. Never creates one.

    Nov 12 (Peter). set_tokens_complete() is only reachable inside bot_orders()' backfill, which
    main() reaches ~150 lines AFTER handled_pids() - the one caller that would use the claim. So the
    claim could only ever be consumed by the NEXT run, and FRESH_MIN is 12 minutes while the gap
    between the two points is the tail of one run plus up to a 10-minute schedule gap plus ~90s of
    the next. It was reliably stale, so every run fell back to Gmail (110.7s), which made runs slower
    and likelier to be killed, which meant the backfill never ran to set the claim. A loop that fed
    itself.

    The fix is NOT a longer window - FRESH_MIN stays 12. This only re-stamps a claim that is already
    valid for the window, after this run has durably written its own tokens. It cannot manufacture
    completeness: if tok_complete_through is missing or older than the window (which is what
    invalidate_tokens() leaves behind, and what a failed backfill causes), this returns False and
    changes nothing, so the next run reads Gmail exactly as it does today.
    """
    # Nov 12 (Peter, second pass): same two defects as touch_complete(), same fixes. The freshness
    # half was never checked, so an expired claim was resurrected; and the concurrent-abort branch
    # reported success because _commit() reads a False merge as "nothing to change".
    d = load()
    if d is None:
        return False                      # unreadable: never assert anything about it
    meta = d.get("meta") or {}
    cut = ((now or datetime.now(timezone.utc)) - timedelta(days=KEEP_DAYS)).strftime("%Y-%m-%d")
    if str(meta.get("tok_complete_through") or "") < cut:
        return False                      # no valid claim to refresh - do not create one
    if not _stamp_fresh(meta.get("tok_complete_at"), now):
        return False                      # EXPIRED: only the backfill may assert completeness again
    stamp = (now or datetime.now(timezone.utc)).strftime("%Y-%m-%dT%H:%M:%SZ")
    aborted = []

    def merge(d2):
        m2 = d2.setdefault("meta", {})
        if str(m2.get("tok_complete_through") or "") < cut:
            aborted.append("invalidated")
            return False
        if not _stamp_fresh(m2.get("tok_complete_at"), now):
            aborted.append("expired")
            return False
        m2["tok_complete_at"] = stamp
    ok = _commit(merge)
    return bool(ok) and not aborted


def invalidate_tokens():
    return _commit(lambda d: d.setdefault("meta", {}).update({"tok_complete_through": "", "invalidated_at": _now_s()}))


# ------------------------------------------------------- manual notes (Nov 12, Peter: "Phase 1 only")
# Peter's Hard Rock bets, which the bot has no read path for, arrive as "Bets manual:" notes and are
# the only thing standing between a manual position and a duplicate or opposite bot bet. Mirrored
# here so the Gmail read can eventually move off the pre-order path - but Gmail stays AUTHORITATIVE
# until the two are independently proven to agree. Nothing in this section gates a bet yet.
MANUAL_DAYS = 5   # read_manual()'s own Gmail window. NOT KEEP_DAYS, and the claim is tested against this.
# Dec 6 (Peter ruling, via Muse): 3 -> 5. The bot forgot Dec 1 manual notes after three days, could not
# see Peter's Jacksonville +3.5 hold and auto-placed the opposite side. Wider = more holds gate bets.


def manual_notes():
    """The mirrored notes, in the order Gmail returned them.

    None - never [] - when the store cannot be read, because the caller must fall back to Gmail
    rather than read an empty result as "Peter holds no manual positions"."""
    d = load()
    return None if d is None else list(d.get("manual") or [])


def put_manual(notes):
    """Mirror read_manual()'s parsed notes as a WHOLE-WINDOW SNAPSHOT, replacing what was stored.

    Deliberately NOT an upsert like put_rows(). A manual note carries no id, and Peter can correct
    or DELETE one: an additive mirror would keep a deleted note alive for the length of the window
    and report a conflict Gmail no longer reports - a phantom position blocking a real bet. The
    snapshot reproduces corrections and deletions exactly, because it is whatever Gmail's window
    held at the moment of the scan.

    Order is preserved, and it matters: replay order decides the outcome, since MANUAL_HELD[k]
    OVERWRITES for the bet's own side while setdefault() does NOT for the opposite side."""
    keep = [n for n in (notes or []) if isinstance(n, dict)]

    def merge(d):
        d["manual"] = keep
    return _commit(merge)


# Nov 19 (Peter): the BOARD's window, which is not the executor's. MANUAL_DAYS bounds what
# read_manual() applies to MANUAL_HELD and must not change - it decides which manual positions
# gate a live bet. tracker_build needs ten days, asked a three-day store for it, got a truthful
# empty answer for days 0-3, read that as "store unusable" and fell back to an eight-minute Gmail
# scan every run. So the board gets its own snapshot over its own window, written by the same
# pass, with its own completeness claim. Nothing here is read by the executor.
MANUAL_BOARD_DAYS = 10


def put_manual_board(notes):
    """Whole-window snapshot for the board, replacing what was stored - same rule and the same
    reason as put_manual(): Peter can correct or delete a note, and an additive mirror would keep
    a deleted one alive. Order preserved."""
    keep = [n for n in (notes or []) if isinstance(n, dict)]

    def merge(d):
        d["manual_board"] = keep
    return _commit(merge)


def manual_board_notes():
    """The board's mirrored notes. None - never [] - when the store cannot be read, so the caller
    can tell "unreadable" from "genuinely no notes in the window"."""
    d = load()
    return None if d is None else list(d.get("manual_board") or [])


def set_manual_board_complete():
    """Claim the board window as fully read, as of now."""
    def merge(d):
        meta = d.setdefault("meta", {})
        meta["man_board_complete_through"] = datetime.now(timezone.utc).strftime("%Y-%m-%d")
        meta["man_board_complete_at"] = datetime.now(timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ")
    return _commit(merge)


def invalidate_manual_board():
    """Drop the claim. A partial window proves nothing, so it must not look complete."""
    def merge(d):
        meta = d.setdefault("meta", {})
        meta.pop("man_board_complete_through", None)
        meta.pop("man_board_complete_at", None)
    return _commit(merge)


def manual_board_complete(now=None):
    """Same two-part rule as manual_complete(), tested against MANUAL_BOARD_DAYS."""
    d = load()
    if d is None:
        return False
    meta = d.get("meta") or {}
    cut = (datetime.now(timezone.utc) - timedelta(days=MANUAL_BOARD_DAYS)).strftime("%Y-%m-%d")
    if str(meta.get("man_board_complete_through") or "") < cut:
        return False
    stamp = str(meta.get("man_board_complete_at") or "")
    if not stamp:
        return False
    try:
        at = datetime.fromisoformat(stamp.replace("Z", "+00:00"))
    except Exception:
        return False
    age = ((now or datetime.now(timezone.utc)) - at).total_seconds()
    return 0 <= age <= FRESH_MIN * 60


def manual_complete(now=None):
    """Same two-part rule as is_complete() and tokens_complete(), tested against MANUAL_DAYS: the
    snapshot covers the manual window AND the claim was refreshed inside FRESH_MIN. One failed
    refresh and the next run reads Gmail, which is always complete."""
    d = load()
    if d is None:
        return False
    meta = d.get("meta") or {}
    cut = (datetime.now(timezone.utc) - timedelta(days=MANUAL_DAYS)).strftime("%Y-%m-%d")
    if str(meta.get("man_complete_through") or "") < cut:
        return False
    stamp = str(meta.get("man_complete_at") or "")
    if not stamp:
        return False
    try:
        at = datetime.fromisoformat(stamp.replace("Z", "+00:00"))
    except Exception:
        return False
    age = ((now or datetime.now(timezone.utc)) - at).total_seconds()
    return 0 <= age <= FRESH_MIN * 60


def set_manual_complete():
    """Only reachable from a SUCCESSFUL full-window read_manual() scan. A failed Gmail search proves
    nothing about the window, so that path invalidates instead."""
    stamp = datetime.now(timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ")
    day = datetime.now(timezone.utc).strftime("%Y-%m-%d")

    def merge(d):
        d.setdefault("meta", {}).update({"man_complete_through": day, "man_complete_at": stamp})
    return _commit(merge)


def invalidate_manual():
    return _commit(lambda d: d.setdefault("meta", {}).update({"man_complete_through": ""}))


def token_set():
    """Every stored token. {} if unreadable - the caller then falls back to Gmail."""
    d = load()
    return set() if d is None else set((d.get("handled") or {}).keys())


def put_tokens(toks, outcome="seen"):
    """Record tokens (xpid / xrty / xwp). Additive; an existing token keeps its first outcome."""
    keep = sorted({str(t) for t in toks if t})
    if not keep:
        return True
    ts = datetime.now(timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ")

    def merge(d):
        h = d.setdefault("handled", {})
        for t in keep:
            if t not in h:
                h[t] = {"outcome": outcome, "ts": ts}
    return _commit(merge)


def reopen_tokens(drop, add, outcome="reopened"):
    """Drop handled tokens and write retry tokens in ONE commit (Peter, Nov 29).

    put_tokens is additive and mark_handled only overwrites, so neither can UN-handle a play. This
    can, and it is the only function that may: a play is re-opened solely on the writeback's own
    proven-refusal decision, which already demands positive proof that nothing reached the venue.

    One commit on purpose. Dropping the xpid in one write and adding the xrty in another leaves a
    window where a crash re-opens the play with no alert suppression, and the LIVE PLAY alert then
    repeats every run - the exact failure retry_tok() exists to prevent."""
    drop = sorted({str(t) for t in drop if t})
    add = sorted({str(t) for t in add if t})
    if not drop and not add:
        return True
    ts = datetime.now(timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ")

    def merge(d):
        h = d.setdefault("handled", {})
        for t in drop:
            h.pop(t, None)
        for t in add:
            h[t] = {"outcome": outcome, "ts": ts}
    return _commit(merge)


NOTIFY_STALE_MIN = 15   # a 'pending' claim older than this is an interrupted send, not a live one


def _age_min(ts, now):
    """Minutes since an ISO stamp, or None when it cannot be read. None means 'treat as stale':
    an unreadable stamp must not pin a notification shut forever."""
    try:
        t = datetime.strptime(str(ts)[:19], "%Y-%m-%dT%H:%M:%S").replace(tzinfo=timezone.utc)
    except Exception:
        return None
    return (now - t).total_seconds() / 60.0


def claim_token(tok, stale_min=NOTIFY_STALE_MIN):
    """Atomically claim a notification token. True means THIS caller owns the send.

    Nov 11: Novig fill reports were deduped against a Gmail token email, and Gmail does not index
    a just-sent message in time for the next catch-up pass. 27 fills went out 70+ times in one
    afternoon that way. The claim has to be a WRITE, not a search: the store is read-modify-write
    under a sha lock, so two overlapping passes cannot both win the same token.

    False when another pass holds it ('pending' and fresh) or it has already been sent
    ('reported'). A 'pending' claim older than stale_min is a send that died mid-flight and is
    re-claimed - one repeat beats silently losing a fill notice, which is money information.

    RAISES when the store cannot be read or written, so the caller falls back to the Gmail record
    rather than sending blind. Never returns False on a failure: that would drop the notice."""
    tok = str(tok or "")
    if not tok:
        raise ValueError("claim_token: empty token")
    now = datetime.now(timezone.utc)
    ts = now.strftime("%Y-%m-%dT%H:%M:%SZ")
    won = {"v": False}

    def merge(d):
        h = d.setdefault("handled", {})
        cur = h.get(tok) or {}
        out = str(cur.get("outcome") or "")
        if out == "reported":
            won["v"] = False            # already told him
            return False                # nothing to store: skip the write entirely
        if out == "pending":
            age = _age_min(cur.get("ts"), now)
            if age is not None and age < stale_min:
                won["v"] = False        # another pass is mid-send right now
                return False
        h[tok] = {"outcome": "pending", "ts": ts}
        won["v"] = True

    if not _commit(merge):
        raise RuntimeError("registry claim write failed")
    return won["v"]


def release_token(tok):
    """Drop a claim whose send failed, so the next pass retries at once instead of waiting out
    stale_min. Best-effort: a failure here only costs the stale window."""
    def merge(d):
        h = d.setdefault("handled", {})
        if str((h.get(str(tok)) or {}).get("outcome") or "") == "pending":
            h.pop(str(tok), None)
    try:
        return _commit(merge)
    except Exception:
        return False


def put_venue_ids(pairs):
    """Store client_id -> venue order id for Novig submissions.

    Nov 12 (Peter): "store both IDs from the submission response and use the venue ID to
    reconcile fills." A Novig submission is dispatched to the home runner, so at dispatch time the
    venue's own id does not exist yet and a locally generated uuid4 stands in for it. Fills carry
    the venue's id. So the bot could not reconcile its own submissions against its own fills -
    even one known to have filled was absent from 152 fill rows.

    The home runner's result rows carry BOTH (client_id and order_id), so the mapping is recorded
    the first time a result is read, and is then durable. Additive: a mapping already stored is
    never overwritten, so a later row cannot repoint a client id at a different venue order."""
    keep = {str(c): str(v) for c, v in (pairs or {}).items() if c and v}
    if not keep:
        return True
    ts = datetime.now(timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ")

    def merge(d):
        m = d.setdefault("venue_ids", {})
        added = False
        for c, v in keep.items():
            if c not in m:
                m[c] = {"venue_order_id": v, "ts": ts}
                added = True
        if not added:
            return False            # nothing new: skip the write
    return _commit(merge)


FILL_TERMINAL = ("FILLED", "PARTIAL", "CANCELED", "CANCELLED", "EXPIRED", "REFUSED", "REJECTED")


def put_fills(rows):
    """Record each Novig order's CONFIRMED outcome: status, filled stake, average price, fees.

    Stage 3 (Peter, Nov 13): "Persist confirmed venue order IDs, filled stake, average fill price
    and fees. Distinguish PLACED from FILLED. Never assume a placed order was filled."

    Why this exists. Every Nov 12 order record carried filled_stake: null and avg_price: null with
    status "placed", because the Novig submit call returns before the home runner has dispatched -
    there is no fill to report yet - and nothing ever wrote one back. The runner's own result rows
    have carried status, filled_qty, filled_cost and avg_price all along; executor.novig_reports
    reads them to SEND a report and then drops them. So the only durable record of what actually
    filled was the Gmail ledger, and an execution price existed nowhere the ledger could reach.

    PLACED IS NOT FILLED. state is written from the venue's own status and filled quantity, never
    inferred from a position existing or from an order having been accepted:
        FILLED    - the venue reported a terminal status and filled_qty >= qty
        PARTIAL   - terminal status with 0 < filled_qty < qty
        NO_FILL   - terminal status with filled_qty 0 (cancelled, expired, refused, rejected)
        RESTING   - open at the venue, nothing filled yet
        PLACED    - accepted, no terminal status yet. Fill UNKNOWN, and it stays unknown.
    A row whose status is not yet terminal is written as PLACED/RESTING with filled_stake left
    None - absent, not zero - so a reader cannot mistake "not reported yet" for "filled nothing".

    ADDITIVE AND NEVER A GATE. This only writes bookkeeping. It is called best-effort from the
    report path after an order's outcome is known; a failure here costs reconciliation, never an
    order, and nothing in the execution path reads it to decide anything.
    """
    keep = {}
    for x in rows or []:
        oid = str(x.get("order_id") or "").strip()
        cid = str(x.get("client_id") or "").strip()
        if not (oid or cid):
            continue
        st = str(x.get("status") or "").upper().strip()
        qty, fq = int(x.get("qty") or 0), int(x.get("filled_qty") or 0)
        # executor.novig_reports already refuses to report "no fill" when the venue says FILLED
        # but the amount is not confirmed yet (an old-format record): "status says filled but the
        # amount isn't confirmed yet ... never say 'no fill'". The same rule has to hold here, or
        # the registry would assert NO_FILL about an order the report path deliberately will not.
        # Such a row is not terminal: it stays PLACED and its fill stays unknown.
        terminal = st in FILL_TERMINAL and not (st == "FILLED" and not fq)
        if terminal and qty and fq >= qty:
            state = "FILLED"
        elif terminal and fq > 0:
            state = "PARTIAL"
        elif terminal:
            state = "NO_FILL"
        elif st == "OPEN":
            state = "RESTING"
        else:
            state = "PLACED"
        rec = {"state": state, "venue_status": st or None,
               "qty": qty or None, "filled_qty": fq or None,
               # filled stake in dollars: the runner reports cost in cents, as Novig does
               "filled_stake": (round(float(x["filled_cost"]) / 100.0, 2)
                                if x.get("filled_cost") not in (None, "") else None),
               "avg_price": x.get("avg_price"),
               "fee_basis": x.get("fee_basis") or "novig: free pre-game and all maker, 0.06 live/futures taker",
               "tif": x.get("tif"), "play_key": x.get("play_key"),
               "ts": datetime.now(timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ")}
        if cid:
            rec["client_id"] = cid
        keep[oid or cid] = rec
    if not keep:
        return True

    def merge(d):
        m = d.setdefault("fills", {})
        changed = False
        for k, rec in keep.items():
            # Nov 23 (Peter, "fix the Novig registry reconciliation"). ROOT CAUSE of 15 orders stuck PLACED/SENDING
            # while the runner said FILLED: the runner journals a row BEFORE the venue call, when only the client
            # id exists, so the first record is keyed by client id. Once Novig's order id arrives the SAME order is
            # written again under that id - a second record - and the first was never touched again. The cloud
            # order row carries the client id, so every reader that joined on it found the stale twin.
            # One order, one record: when this row is stored under the venue id, its non-terminal client-id twin
            # is retired. Nothing is invented - the surviving record is the venue's own status, it carries the
            # client id, and venue_ids keeps the mapping. A TERMINAL twin is never removed (it is evidence).
            cid = str(rec.get("client_id") or "")
            twin = m.get(cid) if (cid and cid != k) else None
            if twin is not None and twin.get("state") not in ("FILLED", "PARTIAL", "NO_FILL"):
                del m[cid]
                changed = True
            old = m.get(k) or {}
            # Only ever move FORWARD: a terminal outcome is never overwritten by a later
            # non-terminal read (the runner re-reads every 5 minutes and an older row can arrive
            # after a newer one), and an unchanged state is not rewritten at all.
            if old.get("state") in ("FILLED", "PARTIAL", "NO_FILL") and rec["state"] not in ("FILLED", "PARTIAL", "NO_FILL"):
                continue
            # Nov 23 (Peter, "fix 1"): state and quantity alone hid a newly READ price - a FILLED record stored before
            # its traded price was read could never receive it. A record now updates when the price or the dollar
            # stake arrives, and never when a later read LOSES one (an unread value is not newer information).
            if old.get("state") == rec["state"] and old.get("filled_qty") == rec.get("filled_qty") and not any(
                    rec.get(f) is not None and old.get(f) != rec.get(f) for f in ("avg_price", "filled_stake")):
                continue
            m[k] = rec
            changed = True
        if not changed:
            return False
    return _commit(merge)


def fills():
    """{order_id or client_id: fill record}. {} when unreadable - a missing record means the
    outcome is UNKNOWN, never that nothing filled."""
    d = load()
    return (d.get("fills") or {}) if d is not None else {}


def venue_ids():
    """{client_id: venue_order_id}. {} when the store is unreadable or not configured - callers
    treat a missing mapping as UNRESOLVED, never as 'no fill'."""
    d = load()
    if d is None:
        return {}
    return {c: (v or {}).get("venue_order_id") for c, v in (d.get("venue_ids") or {}).items()
            if (v or {}).get("venue_order_id")}


def claim_submission(key, cid):
    """Atomically claim ONE play key for ONE submission. True only for the caller that wins it.

    Nov 12 (Peter): "Make the claim durable and atomic before submission ... prove two concurrent
    attempts produce exactly one dispatch." The lane-key fix closed the SEQUENTIAL duplicate - two
    runs five minutes apart, which is what happened - but two runs that both read LIVEKEYS before
    either wrote an intent would still both submit. LIVEKEYS is a read; this is a write under the
    store's sha lock, so exactly one caller can win a key.

    There is deliberately NO staleness expiry. An unclaimed-but-unconfirmed submission means the
    venue outcome is unknown, and an unknown outcome must keep blocking retries until it is
    reconciled - so the claim is cleared only by release_submission() on a refusal that never
    reached the venue, or by Peter clearing it.

    RAISES when the store cannot be read or written: no durable claim, no submission."""
    k, c = str(key or ""), str(cid or "")
    if not k or not c:
        raise ValueError("claim_submission: key and cid are required")
    won = {"v": False}

    def merge(d):
        subs = d.setdefault("submissions", {})
        cur = subs.get(k)
        if isinstance(cur, dict) and cur.get("cid") and cur.get("cid") != c:
            won["v"] = False
            return False            # someone else owns this key: nothing to write
        subs[k] = {"cid": c, "ts": datetime.now(timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ")}
        won["v"] = True

    if not _commit(merge):
        raise RuntimeError("submission claim write failed")
    return won["v"]


def submission_held(key):
    """The submission claim on `key`, or None. A READ - it never creates a claim.

    Nov 13 (Peter, requirement 4): a resting bid needs to know whether ANOTHER run is already
    mid-submission on the same play, and claim_submission() cannot answer that without taking the
    key it is asking about. Without this read, giving the resting path its own "|rest" key would
    let one run TAKE part of the stake while a second run POSTS the whole unit - two claims, no
    conflict, and combined exposure above the intended stake.

    RAISES when the store cannot be read, exactly as switch_state() does: an unreadable claim table
    must never read as "nobody is submitting"."""
    d = load()
    if d is None:
        raise RuntimeError("registry unreadable - submission claims unknown")
    s = (d.get("submissions") or {}).get(str(key or ""))
    return s if isinstance(s, dict) else None


def release_submission(key, cid):
    """Give a claim back when the submission never reached the venue. Only the owner may release,
    so a losing caller cannot free the winner's key."""
    k, c = str(key or ""), str(cid or "")

    def merge(d):
        subs = d.setdefault("submissions", {})
        cur = subs.get(k)
        if not isinstance(cur, dict) or cur.get("cid") != c:
            return False
        subs.pop(k, None)
    try:
        return _commit(merge)
    except Exception:
        return False


def switch_state():
    """The latched STOP/GO, or None. RAISES when the store cannot be read, so a caller can refuse
    rather than read an unreadable latch as 'not paused'."""
    d = load()
    if d is None:
        raise RuntimeError("registry unreadable - switch latch unknown")
    s = d.get("switch")
    return s if isinstance(s, dict) else None


def put_switch(word, when=None):
    """Latch STOP or GO so the pause outlives ntfy's ~12 hour retention (Peter, Nov 12: "message
    expiration must not resume trading")."""
    w = str(word or "").strip().upper()
    if w not in ("STOP", "GO"):
        return False

    def merge(d):
        cur = d.get("switch")
        if isinstance(cur, dict) and cur.get("word") == w:
            return False            # already latched the same way: no write
        d["switch"] = {"word": w, "when": when,
                       "ts": datetime.now(timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ")}
    return _commit(merge)


def auto_pause_state():
    """The latched AUTOMATIC safety pause, or None. RAISES when the store cannot be read.

    Nov 13 (Peter): "Separate USER STOP from AUTOMATIC SAFETY PAUSE." Kept in its own key, never in
    `switch`, because the two answer different questions and have different remedies: a user STOP is
    a decision, an auto pause is a tripped safety condition that names itself."""
    d = load()
    if d is None:
        raise RuntimeError("registry unreadable - auto-pause latch unknown")
    s = d.get("auto_pause")
    return s if isinstance(s, dict) else None


def put_auto_pause(reason, source):
    """Latch an automatic safety pause with the reason that caused it. Additive and idempotent per
    reason, so a condition that keeps tripping does not rewrite the file every run."""
    r, src = str(reason or "")[:200], str(source or "")[:60]

    def merge(d):
        cur = d.get("auto_pause")
        if isinstance(cur, dict) and cur.get("reason") == r:
            return False
        d["auto_pause"] = {"reason": r, "source": src,
                           "ts": datetime.now(timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ")}
    return _commit(merge)


def clear_auto_pause():
    """Cleared ONLY by an explicit human GO, from the switch reader. Never by a timer, a retry or
    the condition merely not re-tripping - that is what made the old ntfy-retention pause unsafe.

    (Deliberately no module name here: a guard test asserts this file names no order path, and a
    mention in a comment is enough to trip it - as it did on first run.)"""
    def merge(d):
        if not isinstance(d.get("auto_pause"), dict):
            return False
        d["auto_pause"] = None
    return _commit(merge)


def switch_cursor():
    """ids of ntfy command messages already processed. Nov 13 (Peter): "persistent cursor/
    deduplication for command processing ... old commands must never be replayed as new commands
    after a restart". _ntfy_switch() polls a trailing window with no memory, so the same message was
    re-read as current on every run."""
    d = load()
    if d is None:
        raise RuntimeError("registry unreadable - command cursor unknown")
    c = d.get("switch_seen")
    return list(c) if isinstance(c, list) else []


def put_switch_cursor(ids):
    """Remember the command ids acted on. Bounded: the newest 200, which is far more than ntfy's
    retention can present in one window."""
    keep = [str(x) for x in (ids or []) if x][-200:]

    def merge(d):
        if list(d.get("switch_seen") or []) == keep:
            return False
        d["switch_seen"] = keep
    return _commit(merge)


def guard_block_state():
    """The last live-guard block Peter was told about, or None when he was last told it was clear.

    Nov 28 (Peter: "Prepare an immediate Telegram notification whenever an unreconciled intent
    blocks all live execution ... Send a recovery notification when the block clears"). The state
    has to outlive the run or a 5-minute schedule would either re-send the same alarm 288 times a
    day or, with an in-process flag, send nothing at all after the first run. Same shape as
    switch_cursor above and for the same reason.

    Returns the stored dict ({"key":..., "since":...}) or None. Raises when the registry cannot be
    read: not knowing whether Peter has been told is not the same as knowing he has, and the caller
    fails closed by alerting."""
    d = load()
    if d is None:
        raise RuntimeError("registry unreadable - guard alert state unknown")
    g = d.get("guard_block")
    return dict(g) if isinstance(g, dict) and g.get("key") else None


def put_guard_block(key, since=None):
    """Record the block Peter has been alerted to, or clear it with key=None once it lifts."""
    def merge(d):
        cur = d.get("guard_block") if isinstance(d.get("guard_block"), dict) else None
        if not key:
            if not cur:
                return False
            d["guard_block"] = {}
            return None
        if cur and str(cur.get("key")) == str(key):
            return False
        d["guard_block"] = {"key": str(key), "since": since or datetime.now(timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ")}
    return _commit(merge)


def bump_streak(name):
    """Count consecutive occurrences of a recurring condition. Returns the new count.

    Nov 11 (Peter: "if it happens 5 times in a row then telegram me"): a venue that blips and
    recovers is not worth a message, a venue that stays blind is. The count has to outlive the
    run, so it lives here.

    RAISES when the store cannot be written, so the caller treats an uncountable streak as
    noteworthy and notifies rather than going quiet on a failure."""
    out = {"n": 0}
    ts = datetime.now(timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ")

    def merge(d):
        s = d.setdefault("streaks", {})
        cur = int((s.get(str(name)) or {}).get("n") or 0) + 1
        s[str(name)] = {"n": cur, "ts": ts}
        out["n"] = cur

    if not _commit(merge):
        raise RuntimeError("streak write failed")
    return out["n"]


def reset_streak(name):
    """Clear a streak once the condition clears. Best-effort: a miss only delays the next count."""
    def merge(d):
        (d.setdefault("streaks", {})).pop(str(name), None)
    try:
        return _commit(merge)
    except Exception:
        return False


META_REQUIRED = ("league", "teams", "lane", "line", "venue", "order_id")


def meta_gaps(rec):
    """Which identity fields a new order record is missing, in CLV terms.

    Peter, Nov 14, priority 4: "Every new live selection must persist league, teams, fixture
    identity, lane, betting line, venue, order ID and confirmed execution details. Missing
    metadata must trigger an exception IMMEDIATELY, not after settlement."

    That ordering matters because of what it cost: 100 ledger rows carry neither a league nor a
    game, so they can never match a fixture and their CLV is unreachable forever. By the time a
    settlement report noticed, the venue data needed to repair them was long gone. Checked at
    creation, the same gap is a notification while the information still exists.

    Fixture identity and confirmed execution are NOT in META_REQUIRED on purpose: neither exists
    yet when an order is recorded - the fixture is resolved when the game is scored and the fill
    is written back afterwards by put_fills. Requiring them here would fire on every order.

    This REPORTS. It is not a gate: it returns a list and never raises, and put_order stores the
    order whatever it finds. Peter: "No changes to execution, sizing, routing or strategy
    eligibility."
    """
    key = str(rec.get("key") or "")
    parts = [p for p in key.split("|") if p]
    lane = parts[0] if (parts and parts[0] in ("rules", "board", "r1", "lane2")) else rec.get("source")
    lo = rec.get("live_order") or {}
    have = {
        "league": next((p for p in parts if p.isupper() and len(p) <= 6), None),
        "teams": parts[1] if len(parts) > 1 else None,
        "lane": lane,
        "line": rec.get("fill_line") if rec.get("fill_line") is not None else rec.get("alert_line"),
        "venue": rec.get("fill_book") or lo.get("book"),
        "order_id": lo.get("order_id") or lo.get("client_id"),
    }
    return [f for f in META_REQUIRED if have.get(f) in (None, "", [])]


def put_order(rec):
    """Record a PLACED order. client_id is the money identity, so a repeat is an update.

    The metadata completeness check runs here, at creation, and is stored ON the record as
    meta_missing so the gap is visible immediately instead of being discovered after settlement.
    It never blocks the write.
    """
    rec = dict(rec)
    try:
        gaps = meta_gaps(rec)
        if gaps:
            rec["meta_missing"] = gaps
            rec["meta_checked"] = datetime.now(timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ")
    except Exception:
        pass        # a failure to CHECK must never stop an order being recorded
    return _commit(lambda d: _upsert(d.setdefault("orders", []), rec))


def put_intent(rec):
    """Record a write-ahead intent BEFORE submitting. A confirmed PUT is the precondition."""
    return _commit(lambda d: _upsert(d.setdefault("intents", []), dict(rec)))


def clear_intent(client_id):
    def merge(d):
        for i in d.setdefault("intents", []):
            if i.get("client_id") == client_id:
                i["cleared"] = True
    return _commit(merge)


def mark_handled(tokens, outcome):
    """Dedupe tokens for this run's plays. outcome 'placed' or 'refused'."""
    ts = datetime.now(timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ")

    def merge(d):
        h = d.setdefault("handled", {})
        for t in tokens:
            h[t] = {"outcome": outcome, "ts": ts}
    return _commit(merge)


def selftest():
    """One read/write round trip, reported in the run email before anything depends on this store.

    Staged on purpose: the module ships and proves itself against the real API in a real run while
    bot_orders() is still reading Gmail, so a broken transport cannot stop Peter betting. Writes
    only its own throwaway key under handled, inside the same pruning window."""
    if not enabled():
        return "registry: no REGISTRY_TOKEN - still on Gmail (nothing changed)"
    t0 = time.time()
    data = load()
    if data is None:
        return f"registry: UNREADABLE at {REPO}/{PATH} - would fail closed; still on Gmail"
    read_s = time.time() - t0
    probe = "xselftest" + datetime.now(timezone.utc).strftime("%Y%m%d%H%M%S")
    t1 = time.time()
    ok = mark_handled([probe], "selftest")
    write_s = time.time() - t1
    # Nov 12 (Peter, Priority 1: "determine whether the failure occurs during write, read,
    # authentication, concurrency or consistency verification").
    #
    # This line used to read `seen = bool(back and probe in ...)`, which is the collapse CLAUDE.md
    # warns about: `back is None` (the store could not be READ AT ALL - auth, 5xx, timeout) printed
    # the same "read-back FAILED" as a readable store that did not contain the probe (a LOST
    # UPDATE, or a stale cached blob). Those have opposite remedies, and one bucket cannot tell
    # them apart - which is why "intermittent read-back failures" had no cause attached to it.
    #
    # Four distinct outcomes now, and a second read as the discriminator between the last two:
    #   WRITE FAILED        - the PUT never confirmed; nothing was stored. Fail closed, as before.
    #   READ UNREADABLE     - transport or auth. Says nothing about whether the write landed.
    #   STALE (then seen)   - absent on the first read, present on the second: read-after-write
    #                         staleness, i.e. consistency, not a lost write.
    #   MISSING (twice)     - written, confirmed, and genuinely not there: a LOST UPDATE, which is
    #                         the only one of the four that means the store cannot be trusted.
    back = load()
    if back is None:
        verdict, detail = "FAILED", "read UNREADABLE (transport/auth) - the write is unconfirmed"
    elif probe in (back.get("handled") or {}):
        verdict, detail = "ok", ""
    else:
        time.sleep(1.0)
        back2 = load()
        if back2 is None:
            verdict, detail = "FAILED", "absent, then UNREADABLE - unconfirmed"
        elif probe in (back2.get("handled") or {}):
            verdict, detail = "FAILED", "STALE READ: absent at once, present 1s later (consistency, not a lost write)"
        else:
            verdict, detail = "FAILED", "MISSING on two reads: LOST UPDATE - do not trust the store"
    return (f"registry: read {read_s:.2f}s ({len(data.get('orders') or [])} orders, "
            f"{len(data.get('intents') or [])} intents, {len(data.get('handled') or {})} handled), "
            f"write {'ok' if ok else 'FAILED'} {write_s:.2f}s, read-back {verdict}"
            + (f" [{detail}]" if detail else "")
            + " - compare with the 79s Gmail registry read")


# Phase 1 / P1-A (Peter, Nov 14: "Approves"). Deterministic lane attribution for NEW fills: the
# venue's own order id on a fill row, looked up EXACTLY against the order ids this registry already
# stores. Read-only: nothing here writes, and nothing in execution reads it. A miss or an id that maps
# to two different lanes returns None - the caller then records the row as unresolved, never a guess.
# Nov 28: "12k" added with the lane. A lane missing from here makes row_lane() return None, and
# every lane-keyed accumulator then silently skips it - lane_consume charges nothing and the lane
# cap never binds. That is exactly the NCS hole ("ncs" is still absent, deliberately, while that
# lane is off). CLAUDE.md: a name with no branch is silently dropped, so check the caller.
LANE_PREFIX = {"rule": "rules", "rules": "rules", "board": "board", "r1": "r1", "lane2": "lane2",
               "dogs": "dogs", "12k": "12k", "bm1": "bm1", "misprice": "misprice"}


def _venue(x):
    """Lower-case venue name with spaces, dots and underscores removed ('ProphetX' == 'prophetx')."""
    return "".join(ch for ch in str(x or "").lower() if ch.isalnum()) or None


def row_lane(o):
    """The lane of a stored order row, or None. executor.ledger_row stores key = derive_key(play) - normally
    'SPORT|game|market|side' with NO lane prefix - and the lane in 'source' (rules | board | r1 | lane2, executor.py ~:690,
    :737, :780). A lane prefix on the key ('rule|', 'board|' ...) is honoured when present. An unknown source (e.g. the
    legacy 'muse' default) is None - never defaulted to a lane, unlike executor.lane_of's display default."""
    o = o or {}
    key = str(o.get("key") or "")
    pre = LANE_PREFIX.get(key.split("|", 1)[0]) if "|" in key else None
    src = LANE_PREFIX.get(str(o.get("source") or "").strip().lower())
    if pre and src and pre != src:
        return None          # the two records disagree: prove nothing
    return pre or src


def order_lane_index(orders):
    """{order id or client id: [(venue, lane, strategy key), ...]} from stored order rows.

    Every claim on an id is kept, so lane_of can refuse any id that two different (lane, strategy) pairs
    claim - within one lane as well as across lanes (review R2). 'intent-' placeholders are not venue ids."""
    idx = {}
    for o in orders or []:
        key = str((o or {}).get("key") or "")
        lane = row_lane(o)
        if not lane:
            continue
        recs = [o.get("live_order") or {}, o.get("live_rest") or {}] + [x or {} for x in (o.get("live_more") or [])]
        for lo in recs:
            ven = _venue(lo.get("book") or o.get("fill_book"))
            for fld in ("order_id", "client_id"):
                v = str(lo.get(fld) or "")
                if not v or v.startswith("intent-"):
                    continue
                ent = (ven, lane, key)
                if ent not in idx.setdefault(v, []):
                    idx[v].append(ent)
    return idx


def lane_of(order_ref, index, venue=None):
    """(lane, strategy key) for an exact order id, or None.

    Venue-scoped: when the fill's venue is given, a claim recorded under a DIFFERENT venue is ignored (an
    id is only unique within its venue); a claim with no recorded venue still counts. The answer must be a
    single (lane, strategy key); two distinct claims - same lane or not - return None."""
    if not order_ref or not index:
        return None
    v = _venue(venue)
    claims = {(ln, k) for ven, ln, k in index.get(str(order_ref)) or [] if v is None or ven is None or ven == v}
    return next(iter(claims)) if len(claims) == 1 else None


# ------------------------------------------------------------------ Dec 7 (Peter): proactive completeness keeper
# Night of Dec 6: the TOKEN claim's window (tok_complete_through) is advanced ONLY by the Gmail rebuild inside
# bot_orders(), and that rebuild only runs when some lane's live order reaches the risk gate. The last rebuild was
# Dec 2, so the 4-day window ran out at 00:00 UTC Dec 7 = 6:59 PM ET, NBA tip-off; DOGS (which never uses the Gmail
# fallback) skipped every trigger until another lane happened to rebuild at 04:25 UTC. A GitHub gap of 12+ minutes
# lapses both claims the same way (19:15 -> 19:30 UTC Dec 7). The keeper below rebuilds proactively and immediately,
# using the SAME Gmail ledger the rebuild has always used - completeness is still only ever asserted from it.

def claims_health(now=None):
    """Both completeness claims, read once. None if the store is unreadable (assert nothing about it).
    days_left: whole UTC days the claim's WINDOW has left (0 = it lapses at the next 00:00 UTC); -1 = already out."""
    d = load()
    if d is None:
        return None
    now = now or datetime.now(timezone.utc)
    meta = d.get("meta") or {}
    cut = (now - timedelta(days=KEEP_DAYS)).strftime("%Y-%m-%d")
    out = {}
    for name, tk, ak in (("tokens", "tok_complete_through", "tok_complete_at"),
                         ("orders", "complete_through", "complete_at")):
        through = str(meta.get(tk) or "")
        window_ok = bool(through) and through >= cut
        fresh = _stamp_fresh(meta.get(ak), now)
        try:
            left = (datetime.strptime(through, "%Y-%m-%d").date() + timedelta(days=KEEP_DAYS) - now.date()).days
        except ValueError:
            left = -1
        out[name] = {"through": through, "window_ok": window_ok, "fresh": fresh, "valid": window_ok and fresh,
                     "days_left": left if window_ok else -1}
    out["keeper_try_at"] = str(meta.get("keeper_try_at") or "")
    out["invalidated_at"] = str(meta.get("invalidated_at") or "")
    return out


def keeper_mark_try(now=None):
    """Record a rebuild ATTEMPT (for the renewal back-off). Best-effort."""
    stamp = _now_s(now)
    return _commit(lambda d: d.setdefault("meta", {}).update({"keeper_try_at": stamp}))


def assert_complete_since(started, now=None):
    """Assert BOTH claims complete through today - but only if nothing invalidated the store after `started`
    (the moment the caller began reading Gmail). Closes the race where another run's failed write invalidates the
    store while this rebuild is reading, and the rebuild then declares a store complete that is missing that run's
    order. True only on a confirmed write that was not aborted."""
    stamp, day = _now_s(now), (now or datetime.now(timezone.utc)).strftime("%Y-%m-%d")
    aborted = []

    def merge(d):
        m = d.setdefault("meta", {})
        if str(m.get("invalidated_at") or "") >= str(started or ""):
            aborted.append("invalidated during the rebuild")
            return False
        m.update({"complete_through": day, "complete_at": stamp, "tok_complete_through": day,
                  "tok_complete_at": stamp, "keeper_ok_at": stamp})
    ok = _commit(merge)
    return bool(ok) and not aborted


# DOGS triggers held back by an infrastructure fault, kept until they are placed, decided, or run out of time.
def dogs_pending():
    """{play_key: record}. None if the store is unreadable."""
    d = load()
    return None if d is None else dict(d.get("dogs_pending") or {})


def dogs_pending_update(upsert=None, drop=None):
    """Upsert records and drop keys in ONE commit. A record already on file keeps its first_skip_utc (the outage
    start for that play) - an upsert never moves it later. True only on a confirmed write."""
    upsert = dict(upsert or {})
    drop = set(drop or ())
    if not upsert and not drop:
        return True

    def merge(d):
        dp = d.setdefault("dogs_pending", {})
        for k in drop:
            dp.pop(k, None)
        for k, rec in upsert.items():
            cur = dp.get(k) or {}
            new = dict(cur, **rec)
            if cur.get("first_skip_utc"):
                new["first_skip_utc"] = min(str(cur["first_skip_utc"]), str(rec.get("first_skip_utc") or cur["first_skip_utc"]))
            dp[k] = new
    return _commit(merge)


# ------------------------------------------------------------------ Dec 7 (Peter: "It's been down a lot")
# Per-lane blocks and the outage record behind the weekly uptime line. A block is OPEN in lane_blocks until evidence
# that the lane can bet again; then it moves to lane_outages with its start and end. Kept 60 days.
OUTAGE_KEEP_DAYS = 60


def lane_blocks():
    """({lane: block}, [outages]) or (None, None) if the store is unreadable."""
    d = load()
    if d is None:
        return None, None
    return dict(d.get("lane_blocks") or {}), list(d.get("lane_outages") or [])


def lane_blocks_update(upsert=None, close=None, now=None):
    """Upsert open blocks and close others (closing appends {lane, why, cat, start, end} to lane_outages) in ONE
    commit. True only on a confirmed write."""
    upsert, close = dict(upsert or {}), dict(close or {})
    if not upsert and not close:
        return True
    end = _now_s(now)
    cut = ((now or datetime.now(timezone.utc)) - timedelta(days=OUTAGE_KEEP_DAYS)).strftime("%Y-%m-%dT%H:%M:%SZ")

    def merge(d):
        lb = d.setdefault("lane_blocks", {})
        out = d.setdefault("lane_outages", [])
        for lane, b in close.items():
            cur = lb.pop(lane, None) or b
            out.append({"lane": lane, "why": cur.get("why"), "cat": cur.get("cat"), "start": cur.get("since"),
                        "end": end, "alerted": bool(cur.get("alerted"))})
        for lane, b in upsert.items():
            lb[lane] = dict(lb.get(lane) or {}, **b)
        d["lane_outages"] = [o for o in out if str(o.get("end") or "") >= cut]
    return _commit(merge)
