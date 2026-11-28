#!/usr/bin/env python3
"""The guard-block alert: Peter is told the moment live execution stops, and when it resumes.

Nov 28 (Peter: "Prepare an immediate Telegram notification whenever an unreconciled intent blocks
all live execution. Include the intent ID, venue, amount, age and reason. Send a recovery
notification when the block clears").

THE MEASURED INCIDENT THIS CLOSES: intent e0c756797cbe4d6d blocked every live order and every
resting bid in every lane from 2026-11-27T15:21:39Z for the next 20 hours, and nothing said so -
the refusal text lived only inside the per-run report email, the Actions log prints counts only,
and the run still exits 0 and reports success. A dead bot and a quiet market looked identical.

Driven, not asserted from source: the notifier is replaced with a spy and live_guards' own states
are pushed through it."""
import sys

import executor as ex

FAILED, RAN = [], []


def ok(name, cond, got=""):
    print(("PASS  " if cond else "FAIL  ") + name + (f"   got: {got}" if not cond and got != "" else ""))
    RAN.append(name)
    if not cond:
        FAILED.append(name)


SENT, STATE = [], {"v": None}


class _Reg:
    @staticmethod
    def guard_block_state():
        return dict(STATE["v"]) if STATE["v"] else None

    @staticmethod
    def put_guard_block(key, since=None):
        STATE["v"] = {"key": str(key), "since": since or "2026-11-27T15:21:39Z"} if key else None
        return True


_saved = (ex.tg, ex.push, ex.registry, dict(ex.INTENT))
try:
    ex.tg = lambda m, *a, **k: SENT.append(("tg", m))
    ex.push = lambda t, m, **k: SENT.append(("push", t + "\n" + m))
    ex.registry = _Reg

    WHY = ("unreconciled order intent e0c756797cbe4d6d (novig, asked $212.00, "
           "2026-11-27T15:21:39Z): an order may exist at the venue with no confirmed record.")
    ex.INTENT.clear()
    ex.INTENT.update({"open": {"e0c756797cbe4d6d": {
        "decided_utc": "2026-11-27T15:21:39Z",
        "live_order": {"book": "novig", "asked_stake": 212.0}}}})

    # --- 1. THE BLOCK ALERTS, ONCE ------------------------------------------------------------
    SENT.clear(); STATE["v"] = None
    ex.guard_block_alert(False, WHY)
    ok("a blocking guard sends an alert", len(SENT) == 2, SENT)
    _m = SENT[0][1] if SENT else ""
    ok("...naming the intent id", "e0c756797cbe4d6d" in _m)
    ok("...the venue", "novig" in _m)
    ok("...the amount", "212" in _m)
    ok("...the reason", "unreconciled order intent" in _m)
    ok("...the age in minutes and the time it started",
       "age " in _m and "min" in _m and "2026-11-27T15:21:39Z" in _m, _m[:200])
    ok("...and that nothing can be placed", "No order and no resting bid" in _m)
    ok("the state is recorded so the next run stays quiet",
       (STATE["v"] or {}).get("key") == "intent:e0c756797cbe4d6d", STATE["v"])

    # --- 2. IT DOES NOT REPEAT ----------------------------------------------------------------
    SENT.clear()
    ex.guard_block_alert(False, WHY)
    ok("the SAME block on the next run sends nothing (no 288 alarms a day)", SENT == [], SENT)

    # --- 3. A DIFFERENT BLOCK IS A NEW ALERT --------------------------------------------------
    SENT.clear()
    ex.INTENT["open"] = {"aaaa1111bbbb2222": {"decided_utc": "2026-11-28T09:00:00Z",
                                              "live_order": {"book": "kalshi", "asked_stake": 150.0}}}
    ex.guard_block_alert(False, "unreconciled order intent aaaa1111bbbb2222 (kalshi, asked $150.00)")
    ok("a NEW intent id alerts again", len(SENT) == 2 and "aaaa1111bbbb2222" in SENT[0][1], SENT)

    # --- 4. RECOVERY --------------------------------------------------------------------------
    SENT.clear()
    ex.INTENT["open"] = {}
    ex.guard_block_alert(True, "")
    ok("clearing the block sends a recovery notice", len(SENT) == 2, SENT)
    ok("...saying execution is available again", "RECOVERED" in SENT[0][1], SENT[0][1][:120])
    ok("...and the stored state is cleared", STATE["v"] is None, STATE["v"])
    SENT.clear()
    ex.guard_block_alert(True, "")
    ok("a healthy run after recovery is silent", SENT == [], SENT)

    # --- 5. A NON-INTENT BLOCK STILL ALERTS ---------------------------------------------------
    SENT.clear(); STATE["v"] = None
    ex.guard_block_alert(False, "couldn't read the bot's order registry in Gmail (fail closed)")
    ok("an unreadable registry blocks execution too, so it alerts",
       len(SENT) == 2 and "order registry" in SENT[0][1], SENT)

    # --- 6. IT CAN NEVER GATE EXECUTION -------------------------------------------------------
    # A notifier that cannot send must not stop a run, and must never turn a refusal into a pass.
    SENT.clear(); STATE["v"] = None

    def _boom(*a, **k):
        raise RuntimeError("telegram down")
    ex.tg = _boom
    try:
        ex.guard_block_alert(False, WHY)
        ok("a failing notifier does not raise", True)
    except Exception as _e:
        ok("a failing notifier does not raise", False, repr(_e))
    ex.tg = lambda m, *a, **k: SENT.append(("tg", m))

    class _DeadReg:
        @staticmethod
        def guard_block_state():
            raise RuntimeError("registry unreadable")

        @staticmethod
        def put_guard_block(key, since=None):
            return False
    ex.registry = _DeadReg
    SENT.clear()
    ex.guard_block_alert(False, WHY)
    ok("an unreadable registry alerts rather than staying silent (fail closed, loudly)",
       len(SENT) == 2, SENT)
finally:
    (ex.tg, ex.push, ex.registry, _i) = _saved
    ex.INTENT.clear()
    ex.INTENT.update(_i)

print(f"\n{len(RAN) - len(FAILED)} passed, {len(FAILED)} failed")
sys.exit(1 if FAILED else 0)
