#!/usr/bin/env python3
"""Dec 7 (Peter): "capturing valid Dogs triggers and executing without unnecessary delay" - proactive recovery of the
duplicate-check record, held DOGS triggers retried after recovery, one ntfy notice per infrastructure miss.

Runs the REAL registry and executor code against a fake GitHub contents store (real optimistic sha lock) and a fake
Gmail. Offline: no network, no venues, NO ORDERS. Replays the night of Dec 6 (Raptors -6.5 +108 alerted 03:51 UTC,
Pacers ML +104 alerted 00:05 UTC, record lapsed 00:00-04:25 UTC)."""
import base64
import json
import os
import sys
import tempfile
from datetime import datetime, timedelta, timezone
from email.mime.text import MIMEText

import registry
import executor as ex

OK, BAD = [], []


def ck(name, got, want=True):
    good = got == want
    (OK if good else BAD).append(name)
    print(("  ok   " if good else "  FAIL ") + name + ("" if good else f": got {got!r} want {want!r}"))


def T(s):
    return datetime.fromisoformat(s.replace("Z", "+00:00"))


def S(t):
    return t.strftime("%Y-%m-%dT%H:%M:%SZ")


class Store:
    """The registry file with the real optimistic lock (stale sha -> 409, _commit re-reads and re-applies)."""

    def __init__(self, data=None):
        self.data, self.sha, self.n = json.loads(json.dumps(data or {})), "sha0", 0
        self.readable = self.writable = True
        self.puts = 0

    def fetch(self):
        if not self.readable:
            return None, None
        return json.loads(json.dumps(self.data)), self.sha

    def call(self, method, url, body=None, timeout=20):
        if method != "PUT":
            return 200, {}
        if not self.writable:
            return 500, {}
        if body.get("sha") != self.sha:
            return 409, {}
        self.puts += 1
        self.data = json.loads(base64.b64decode(body["content"]).decode())
        self.n += 1
        self.sha = f"sha{self.n}"
        return 200, {}


def use(store):
    registry._fetch = store.fetch
    registry._call = store.call
    registry.enabled = lambda: True
    return store


def meta(tok_through, tok_at, ord_through=None, ord_at=None, **extra):
    m = {"tok_complete_through": tok_through, "tok_complete_at": tok_at,
         "complete_through": ord_through if ord_through is not None else tok_through,
         "complete_at": ord_at if ord_at is not None else tok_at}
    m.update(extra)
    return {"meta": m}


class FakeIMAP:
    """Gmail with 'Bets LIVE:' ledger emails. on_fetch runs before each FETCH (to stage a race)."""

    def __init__(self, emails, search_ok=True, on_fetch=None, drop=0):
        self.emails, self.search_ok, self.on_fetch, self.closed = emails, search_ok, on_fetch, False
        self.drop, self.fetches = drop, 0

    def uid(self, cmd, *a):
        if cmd == "SEARCH":
            if not self.search_ok:
                return "NO", [b""]
            return "OK", [" ".join(str(i + 1) for i in range(len(self.emails))).encode()]
        if cmd == "FETCH":
            if self.on_fetch:
                self.on_fetch()
            want = [int(x) for x in a[0].split(b",")]
            self.fetches += 1
            out = []
            for u in want[:len(want) - self.drop]:
                out += [(f"{u} (UID {u} RFC822)".encode(), self.emails[u - 1]), b")"]
            return "OK", out
        raise AssertionError(cmd)

    def close(self):
        self.closed = True


def live_email(subject, rows, toks, ledger=True):
    body = "run report\n" + " ".join(toks) + "\n"
    if ledger:
        body += "LEDGER (machine-readable, one row per decision)\n" + json.dumps(rows) + "\n"
    m = MIMEText(body)
    m["Subject"] = subject
    return m.as_bytes()


TODAY = datetime.now(timezone.utc)
D = TODAY.strftime("%Y-%m-%d")
ROWS1 = [{"key": "NBA|A @ B|total|UNDER", "decided_utc": S(TODAY),
          "live_order": {"status": "placed", "client_id": "c-a", "order_id": "o-a", "book": "novig"}}]
ROWS2 = [{"key": "NBA|C @ D|side|D", "decided_utc": S(TODAY),
          "live_order": {"status": "placed", "client_id": "c-b", "order_id": "o-b", "book": "kalshi"}}]
TOK1 = ["xpid" + "a" * 12, "xwp" + "b" * 12]
TOK2 = ["xpid" + "c" * 12]

print("=" * 90)
print("1. ROOT CAUSE - the 4-day window of the token record runs out at 00:00 UTC (6:59 PM ET)")
use(Store(meta("2026-12-02", "2026-12-06T23:58:00Z", "2026-12-06", "2026-12-06T23:58:00Z")))
h = registry.claims_health(T("2026-12-06T23:59:30Z"))
ck("Dec 6 23:59:30 UTC: token record valid (last rebuild Dec 2)", h["tokens"]["valid"])
ck("...with 0 days left in its window", h["tokens"]["days_left"], 0)
h = registry.claims_health(T("2026-12-07T00:00:10Z"))
ck("Dec 7 00:00:10 UTC: token record LAPSED although its stamp is fresh", (h["tokens"]["valid"], h["tokens"]["fresh"]), (False, True))
ck("...while the orders record (renewed daily on the fast path) is still fine", h["orders"]["valid"])
ck("the keeper calls that 'recover'", ex.keeper_need(h, T("2026-12-07T00:00:10Z")), "recover")

print("\n2. KEEPER DECISIONS")
now = T("2026-12-07T21:00:00Z")   # 4 PM ET, outside the quiet hours
use(Store(meta(now.strftime("%Y-%m-%d"), S(now - timedelta(minutes=3)))))
ck("healthy record, outside quiet hours: nothing to do", ex.keeper_need(registry.claims_health(now), now), None)
use(Store(meta(now.strftime("%Y-%m-%d"), S(now - timedelta(minutes=15)))))
ck("GitHub skipped runs for 15 min (stamp expired): recover on the next run", ex.keeper_need(registry.claims_health(now), now), "recover")
use(Store(meta("", S(now - timedelta(minutes=2)))))
ck("record invalidated by a failed write: recover", ex.keeper_need(registry.claims_health(now), now), "recover")
use(Store(meta("2026-12-04", S(now - timedelta(minutes=2)))))
ck("window down to its last day: renew at ANY hour", ex.keeper_need(registry.claims_health(now), now), "expiring")
q = T("2026-12-07T10:00:00Z")      # 5 AM ET
use(Store(meta("2026-12-06", S(q - timedelta(minutes=2)))))
ck("quiet hours, record from yesterday: daily renewal", ex.keeper_need(registry.claims_health(q), q), "renew")
use(Store(meta("2026-12-06", S(q - timedelta(minutes=2)), keeper_try_at=S(q - timedelta(minutes=10)))))
ck("...not retried within 30 min of a failed renewal", ex.keeper_need(registry.claims_health(q), q), None)
use(Store(meta("2026-12-06", S(q - timedelta(minutes=2)), keeper_try_at=S(q - timedelta(minutes=31)))))
ck("...retried after 30 min", ex.keeper_need(registry.claims_health(q), q), "renew")
use(Store(meta("2026-12-06", S(q - timedelta(minutes=2)), keeper_try_at=S(q - timedelta(minutes=1)), tok_complete_through="")))
ck("a LAPSED record is retried every run, no back-off", ex.keeper_need(registry.claims_health(q), q), "recover")
s_un = use(Store())
s_un.readable = False
ck("store unreadable: the keeper asserts nothing", ex.keeper_need(registry.claims_health(q), q), None)

# hour-by-hour Dec 2 19:00 UTC -> Dec 12: with the keeper the window never lapses (no live orders at all assumed)
through, lapsed, renewals = "2026-12-02", 0, 0
t = T("2026-12-02T19:00:00Z")
while t < T("2026-12-12T00:00:00Z"):
    use(Store(meta(through, S(t - timedelta(minutes=3)))))
    h = registry.claims_health(t)
    lapsed += int(not h["tokens"]["window_ok"])
    if ex.keeper_need(h, t):
        through, renewals = t.strftime("%Y-%m-%d"), renewals + 1
    t += timedelta(minutes=30)
ck(f"Dec 2 -> Dec 12 at 30-min steps, no other lane ordering: the window never lapses ({renewals} renewals)", lapsed, 0)
ck("...and every renewal fell in 3-11 AM ET", renewals == 9)

print("\n3. REBUILD FROM THE GMAIL LEDGER (gmail_backfill)")
now = TODAY
st = use(Store(dict(meta("", S(now - timedelta(hours=5)), invalidated_at=S(now - timedelta(hours=5))),
                    orders=[dict(ROWS1[0], _rid="c-a")], handled={TOK1[0]: {"outcome": "seen", "ts": S(now)}})))
M = FakeIMAP([live_email("Bets LIVE: run 1", ROWS1, TOK1), live_email("Bets LIVE: run 2", ROWS2, TOK2),
              live_email("Bets DRY RUN: x", [{"key": "z", "live_order": {"status": "placed", "client_id": "c-z"}}], ["xpid" + "f" * 12])])
r = ex.gmail_backfill(M, now=now)
ck("rebuild succeeds", r["ok"])
ck("reads the 2 live ledger emails, ignores the dry-run one", r["emails"], 2)
ck("counts what Gmail had that the store lacked: 1 row, 2 tokens", (r["rows_only_in_gmail"], r["tokens_only_in_gmail"]), (1, 2))
d = st.data
ck("store now holds both orders", sorted(o["_rid"] for o in d["orders"]), ["c-a", "c-b"])
ck("store holds every ledger token, not the dry-run one", sorted(d["handled"]), sorted(TOK1 + TOK2))
h = registry.claims_health(now)
ck("both records asserted complete through today", (h["tokens"]["through"], h["orders"]["through"]), (D, D))
ck("...and valid", (h["tokens"]["valid"], h["orders"]["valid"]), (True, True))

st = use(Store(meta("", S(now - timedelta(hours=5)))))
r = ex.gmail_backfill(FakeIMAP([live_email("Bets LIVE: 1", ROWS1, TOK1)], on_fetch=registry.invalidate), now=now - timedelta(seconds=5))
ck("another run's failed write lands DURING the rebuild: completeness NOT asserted", (r["ok"], st.data["meta"].get("tok_complete_through")), (False, ""))
st = use(Store(meta("", S(now))))
st.writable = False
r = ex.gmail_backfill(FakeIMAP([live_email("Bets LIVE: 1", ROWS1, TOK1)]), now=now)
ck("store write fails: not asserted", (r["ok"], r["why"]), (False, "store write failed"))
st = use(Store(meta("", S(now))))
big = FakeIMAP([live_email(f"Bets LIVE: {i}", ROWS1, TOK1) for i in range(120)])
r = ex.gmail_backfill(big, now=now)
ck("120 ledger emails fetched in 3 round trips, not 120", (r["ok"], r["emails"], big.fetches), (True, 120, 3))
st = use(Store(meta("", S(now))))
r = ex.gmail_backfill(FakeIMAP([live_email(f"Bets LIVE: {i}", ROWS1, TOK1) for i in range(5)], drop=1), now=now)
ck("Gmail returns fewer emails than asked for: not asserted, store untouched", (r["ok"], st.puts), (False, 0))
st = use(Store(meta("", S(now))))
r = ex.gmail_backfill(FakeIMAP([live_email("Bets LIVE: 1", ROWS1, TOK1)], search_ok=False), now=now)
ck("Gmail search fails: not asserted, store untouched", (r["ok"], st.puts), (False, 0))
st = use(Store(meta("", S(now))))
r = ex.gmail_backfill(FakeIMAP([live_email("Bets LIVE: 1", ROWS1, TOK1, ledger=False)]), now=now)
ck("a live email without its ledger: not asserted, store untouched", (r["ok"], st.puts), (False, 0))
st = use(Store(meta(D, S(now))))
r = ex.gmail_backfill(FakeIMAP([]), now=now)
ck("rebuild with no live emails in the window still asserts (nothing was placed)", r["ok"])
st = use(Store(meta("", S(now))))
called = {}
r = ex.keeper(now, imap_factory=lambda: FakeIMAP([live_email("Bets LIVE: 1", ROWS1, TOK1)]))
ck("keeper() runs the rebuild when the record lapsed and closes Gmail", (r["need"], r["ok"]), ("recover", True))
st = use(Store(meta(D, S(now))))
ck("keeper() does nothing on a healthy record (no Gmail opened)",
   ex.keeper(now, imap_factory=lambda: (_ for _ in ()).throw(AssertionError("opened"))), None)

print("\n4. HELD DOGS TRIGGERS - last night's Raptors -6.5 +108, alerted 03:51:43 UTC")
NOTICES, TGS = [], []
ex.push = lambda title, body, mirror=True: (NOTICES.append((title, body, mirror)) or True)
ex.tg = lambda text: (TGS.append(text) or True)
RAP = {"sport": "NBA", "game": "Charlotte Hornets @ Toronto Raptors", "bet": "Toronto Raptors -6.5 (+108)",
       "start_utc": "2026-12-08T00:30:00Z", "source": "dogs", "alert_utc": "2026-12-07T03:51:43Z",
       "rules": {"verdict": "AGREE"}, "dogs_entry": {"book_key": "novig", "price_after_fee": 108},
       "play_key": "dogs|NBA|Charlotte Hornets @ Toronto Raptors|side|Toronto Raptors"}
K = RAP["play_key"]
OTHER = {"source": "rules", "play_key": "rules|x"}


def reset():
    ex.DOGS_HELD.clear(); ex.DOGS_PENDING_IN.clear(); ex.DOGS_PENDING_GONE.clear(); ex.RUN["results"] = None
    NOTICES.clear(); TGS.clear()


reset()
st = use(Store(meta("2026-12-02", "2026-12-07T03:54:00Z")))
ex.dogs_store_ok = lambda: False
got = ex.dogs_no_gmail([RAP, OTHER], "dedupe")
ck("store down: DOGS still never goes to Gmail (dropped from THIS run's candidates)", [p["play_key"] for p in got], ["rules|x"])
ck("...but the trigger is HELD, not lost", list(ex.DOGS_HELD), [K])
n, sent = ex.dogs_pending_flush(T("2026-12-07T03:55:20Z"))
rec = st.data["dogs_pending"][K]
ck("held trigger written to the record", (n, rec["first_skip_utc"]), (1, "2026-12-07T03:55:20Z"))
ck("...with the 3.6 attempt-minutes it had before the outage hit it (alert 03:51:43, held 03:55:20)", rec["used_min"], 3.62)

reset()
ex.DOGS_HELD[K] = RAP
ex.dogs_pending_flush(T("2026-12-07T04:20:20Z"))
ck("held again at 04:20 (store still down): first outage time is kept", st.data["dogs_pending"][K]["first_skip_utc"], "2026-12-07T03:55:20Z")

reset()
ex.dogs_store_ok = lambda: True
now = T("2026-12-07T04:26:00Z")
old = ex.dogs_select([], now)
ck("OLD behaviour: 34 min after the alert, dogs_select never offers it again", [p for p in old[0] if p["play_key"] == K], [])
got = ex.dogs_pending_plays(now, set())
ck("NEW: store back at 04:26 - the held trigger re-enters as a DOGS candidate", [p["play_key"] for p in got], [K])
ck("...marked as a held trigger", got[0].get("dogs_held"), True)
ck("...and is not duplicated when the fresh path already has it", ex.dogs_pending_plays(now, {K}), [])
ex.RUN["results"] = [{"play": RAP, "verdict": "WOULD PLACE", "live": {"go": False, "why": ["dry"]}}]
ex.order_retryable = (lambda f: (lambda r: True))(ex.order_retryable)   # a refusal that can change by next run
ex.dogs_pending_flush(now)
ck("refused but retryable: kept, with its resume time", st.data["dogs_pending"][K].get("resume_utc"), "2026-12-07T04:26:00Z")
ck("...no notice", NOTICES, [])

reset()
import importlib
importlib.reload(ex)
ex.push = lambda title, body, mirror=True: (NOTICES.append((title, body, mirror)) or True)
ex.tg = lambda text: (TGS.append(text) or True)
ex.dogs_store_ok = lambda: True
use(st)
now = T("2026-12-07T04:31:00Z")
ex.dogs_pending_plays(now, set())
ex.RUN["results"] = [{"play": RAP, "verdict": "WOULD PLACE", "live": {"go": True, "order": {"status": "placed"}}}]
ex.dogs_pending_flush(now)
ck("PLACED after recovery: dropped from the record", K in st.data["dogs_pending"], False)
ck("...no missed notice (the LIVE PLAY alert covers it)", NOTICES, [])

# a held trigger whose price is gone at recovery: decided, one notice, ntfy only
st2 = use(Store(dict(meta(D, S(TODAY)), dogs_pending={K: {"play": RAP, "first_skip_utc": "2026-12-07T03:55:20Z",
                                                          "used_min": 3.6, "resume_utc": "2026-12-07T04:26:00Z"}})))
NOTICES.clear(); ex.DOGS_PENDING_IN.clear(); ex.DOGS_PENDING_GONE.clear()
now = T("2026-12-07T04:27:00Z")
ex.dogs_pending_plays(now, set())
ex.RUN["results"] = [{"play": RAP, "verdict": "SKIP", "reason": "no live book has the alert number or better"}]
ex.dogs_pending_flush(now)
ck("price gone at recovery: closed out", K in st2.data["dogs_pending"], False)
ck("...ONE notice", len(NOTICES), 1)
ck("...on ntfy only (never mirrored to Telegram)", (NOTICES[0][2], TGS), (False, []))
body = NOTICES[0][1]
ck("...says which play, the alert price, the outage and why", all(x in body for x in (
    "Toronto Raptors -6.5", "+108 novig", "10:55 PM ET to 11:26 PM ET (30 min)", "no live book has the alert number or better")))
ex.DOGS_PENDING_IN.clear(); ex.RUN["results"] = []
NOTICES.clear()
ex.dogs_pending_flush(now)
ck("next run: no second notice", NOTICES, [])

print("\n5. OUT OF TIME, OUTAGE AGAIN, STORE PROBLEMS")
st3 = use(Store(dict(meta(D, S(TODAY)), dogs_pending={K: {"play": RAP, "first_skip_utc": "2026-12-07T03:55:20Z",
                                                          "used_min": 3.6, "resume_utc": "2026-12-07T04:26:00Z"}})))
reset()
now = T("2026-12-07T04:53:00Z")   # 3.6 + 27 = 30.6 attempt-minutes
ck("30 attempt-minutes spent after recovery: not offered again", ex.dogs_pending_plays(now, set()), [])
ex.dogs_pending_flush(now)
ck("...closed with one notice", (K in st3.data["dogs_pending"], len(NOTICES)), (False, 1))
st4 = use(Store(dict(meta(D, S(TODAY)), dogs_pending={K: {"play": RAP, "first_skip_utc": "2026-12-07T03:55:20Z",
                                                          "used_min": 3.6}})))
reset()
ex.dogs_store_ok = lambda: False
now = T("2026-12-07T23:45:00Z")   # 45 min to tip, store STILL down
ck("game inside the 60-min lead before the store came back: not offered", ex.dogs_pending_plays(now, set()), [])
ex.dogs_pending_flush(now)
ck("...closed with one notice even though the store never came back", (K in st4.data["dogs_pending"], len(NOTICES)), (False, 1))
ck("...naming the lead-time reason", "inside 60 min of start" in NOTICES[0][1])
st5 = use(Store(dict(meta(D, S(TODAY)), dogs_pending={K: {"play": RAP, "first_skip_utc": "2026-12-07T03:55:20Z",
                                                          "used_min": 3.6, "resume_utc": "2026-12-07T04:26:00Z"}})))
reset()
ex.DOGS_HELD[K] = RAP
ex.dogs_pending_flush(T("2026-12-07T04:36:00Z"))
ck("outage returns 10 min after recovery: those 10 minutes are banked, clock paused",
   (st5.data["dogs_pending"][K]["used_min"], st5.data["dogs_pending"][K]["resume_utc"]), (13.6, ""))
st6 = use(Store(dict(meta(D, S(TODAY)), handled={ex.pid(K): {"outcome": "seen", "ts": S(TODAY)}},
                     dogs_pending={K: {"play": RAP, "first_skip_utc": "2026-12-07T03:55:20Z", "used_min": 3.6}})))
reset()
ex.dogs_store_ok = lambda: True
ex.dogs_pending_plays(T("2026-12-07T04:26:00Z"), set())
ex.RUN["results"] = []
ex.dogs_pending_flush(T("2026-12-07T04:26:00Z"))
ck("already decided by an earlier run (its xpid is on file): dropped silently, never re-run",
   (K in st6.data["dogs_pending"], NOTICES), (False, []))
st7 = use(Store(dict(meta(D, S(TODAY)), dogs_pending={K: {"play": RAP, "first_skip_utc": "2026-12-07T03:55:20Z",
                                                          "used_min": 29.0, "resume_utc": "2026-12-07T04:26:00Z"}})))
reset()
ex.dogs_pending_plays(T("2026-12-07T04:30:00Z"), set())
st7.writable = False
ex.dogs_pending_flush(T("2026-12-07T04:30:00Z"))
ck("record write fails: NO notice (it is sent once the record is closed, so never twice and never lost)", NOTICES, [])
st8 = use(Store(meta(D, S(TODAY))))
st8.readable = False
reset()
ck("store unreadable: held-trigger step does nothing and does not raise", ex.dogs_pending_flush(TODAY), (0, 0))

print("\n6. IMMEDIATE RECHECK PASS")
rf = os.path.join(tempfile.mkdtemp(), "recheck")
os.environ["EXEC_RECHECK_FILE"] = rf
reset()
st9 = use(Store(meta("", S(TODAY - timedelta(hours=3)))))
ex.dogs_store_ok = lambda: False
ex.DOGS_HELD[K] = RAP
_k = ex.keeper
ex.keeper = lambda now=None: _k(now, imap_factory=lambda: FakeIMAP([live_email("Bets LIVE: 1", ROWS1, TOK1)]))
ex.after_run()
ck("record lapsed with a trigger held: rebuilt at the end of the same pass", registry.claims_health()["tokens"]["valid"])
ck("...and the workflow is asked for a recheck pass right away", os.path.exists(rf))
os.remove(rf)
reset()
st10 = use(Store(meta("", S(TODAY - timedelta(hours=3)))))
ex.after_run()
ck("record rebuilt but nothing held: no extra pass", os.path.exists(rf), False)
reset()
st11 = use(Store(meta("", S(TODAY - timedelta(hours=3)))))
ex.DOGS_HELD[K] = RAP
ex.keeper = lambda now=None: _k(now, imap_factory=lambda: FakeIMAP([], search_ok=False))
ex.after_run()
ck("rebuild FAILED: no recheck pass (the trigger stays held for the next run)", os.path.exists(rf), False)
ck("...and stays on file", K in st11.data.get("dogs_pending", {}))
ex.keeper = lambda now=None: (_ for _ in ()).throw(RuntimeError("boom"))
reset()
try:
    ex.after_run()
    ck("after_run never raises (cannot change the pass's exit code)", True)
except Exception:
    ck("after_run never raises (cannot change the pass's exit code)", False)
wf = open(".github/workflows/executor-dry-run.yml").read()
ck("workflow: the recheck pass runs right after pass 1, before the alerts catch-up",
   wf.index('if [ -f "$EXEC_RECHECK_FILE" ]') < wf.index("for i in 1; do") and "EXEC_RECHECK_FILE: /tmp/exec_recheck" in wf)

print("\n7. GUARDS UNCHANGED")
src = open("executor.py").read()
ck("DOGS still never searches Gmail (handled_pids still withholds DOGS tokens)",
   "_keep = {t for p in cands if not dogs_strict(p)" in src)
ck("dogs_store_ok still demands a COMPLETE, fresh token record", "registry.enabled() and registry.tokens_complete()" in src)
ck("a held trigger re-enters through the same main() path - no bypass of dedupe, conflict, kill bar or limits",
   src.count("dogsplays = dogs_plays(now)") == 1 and "dogs_held" not in src.split("def main():")[1])
ck("completeness is still only asserted from the Gmail ledger (no new source of truth)",
   "registry.assert_complete_since(started)" in src and src.count("assert_complete_since(") == 1)
rsrc = open("registry.py").read()
ck("invalidate() still clears the orders record", '"complete_through": ""' in rsrc.split("def invalidate():")[1][:900])

print()
print("=" * 90)
print(f"{len(OK)} passed, {len(BAD)} failed")
for b in BAD:
    print("  FAILED:", b)
sys.exit(1 if BAD else 0)
