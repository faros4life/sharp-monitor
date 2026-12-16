"""Every live play alerts to the phone, all three lanes (Peter, Nov 11).

R1's own signal alerts are MUTED upstream by the non-Top-25 filter, so before this the first
notification for an R1 play was its FILL - money moved before Peter saw the play. The alert now
fires for every lane at the moment the order is about to go in, and the fill/partial/refusal/error
notes still follow.
"""
import inspect
import os
import sys

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
sys.path.insert(0, ROOT)
import executor as ex  # noqa: E402

OK, BAD = [], []


def ck(name, cond, detail=""):
    (OK if cond else BAD).append(name + (f"  [{detail}]" if detail and not cond else ""))


SENT = []
_push, _tg = ex.push, ex.tg
ex.push = lambda t, b, mirror=True: SENT.append((t, b, mirror))
ex.tg = lambda *a, **k: SENT.append(("TG", a[0] if a else "", None))


def r_for(lane, src, bk="novig", af=-115, shown=-115, am=-117, risk=234.0, win=200.0, partial=False):
    return {"play": {"sport": "NCAAF", "game": "Army @ Navy", "bet": "Under 44.5 (-115)", "source": src},
            "live": {"lane": lane, "book": bk, "line": 44.5, "am": am, "shown": shown,
                     "risk": risk, "to_win": win, "partial": partial},
            "entry": {"price_after_fee": af}}


# ---------------------------------------------------------------- fires for every lane
for lane, src, tag in (("r1", "r1", "[R1]"), ("board", "board", "[BOARD V4]"), (None, "rules", "[LANE 1]")):
    SENT.clear()
    ex.live_play_alert(r_for(lane, src))
    ck(f"{tag} live play alerts", len(SENT) == 1, str(len(SENT)))
    title, body, mirror = SENT[0]
    ck(f"{tag} title is lane-labelled LIVE PLAY", title.startswith(f"{tag} LIVE PLAY"), title)
    ck(f"{tag} mirrors to Telegram", mirror is True)
    for needle, what in (("Army @ Navy", "game"), ("Under 44.5", "bet"), ("line 44.5", "line"),
                         ("alert -115 after fees", "after-fee alert odds"),
                         ("Novig", "exchange"), ("proposed stake $234.00", "proposed stake")):
        if what == "exchange" and lane != "r1":
            continue
        ck(f"{tag} carries the {what}", needle in body, body)
    ck(f"{tag} says how to pause", "STOP on ntfy" in body)

# ---------------------------------------------------------------- content edge cases
SENT.clear()
ex.live_play_alert(r_for("r1", "r1", partial=True))
ck("a short-depth play warns PARTIAL expected", "PARTIAL expected" in SENT[0][1], SENT[0][1])
SENT.clear()
ex.live_play_alert(r_for("r1", "r1", af=None))
ck("a missing alert price omits the line rather than printing junk",
   "after fees" not in SENT[0][1].split("routing")[0], SENT[0][1])
ck("  and still names the exchange and stake",
   "Novig" in SENT[0][1] and "proposed stake" in SENT[0][1], SENT[0][1])
SENT.clear()
ex.live_play_alert({"play": {}, "live": {}, "entry": {}})
ck("a degenerate play still alerts as LANE 1 rather than raising",
   len(SENT) == 1 and SENT[0][0].startswith("[LANE 1] LIVE PLAY"), str(SENT))

# ---------------------------------------------------------------- wired, all lanes, before the order
mb = inspect.getsource(ex.main)
ck("the alert fires in the dispatch block", "live_play_alert(r)" in mb)
ck("it is NOT gated to one lane",
   'lane_of(r) == "r1"' not in mb.split("live_play_alert(r)")[0][-400:])
ck("it fires BEFORE the order", mb.index("live_play_alert(r)") < mb.index('r["live"]["order"] = live_order(r)'))
# Nov 12: the guard is unchanged but the static_refusal() branch now sits between it and the
# alert, pushing get("go") past a 400-character window. The condition is strictly STRONGER than
# before: the alert fires only on a play that is going live AND has passed the entry-only gates,
# so a play that could never be attempted is no longer announced as a LIVE PLAY.
_before = mb.split("live_play_alert(r)")[0]
ck("it only fires on a play that is actually going live",
   'get("go")' in _before[-1600:] and "static_refusal(r)" in _before[-1600:])
# Nov 13 (Peter, item 6): these pinned exact comment/print WORDING, so improving the message read
# as a regression. The invariant is unchanged and now stronger - the failure is caught, the order
# still proceeds, and it reaches LOG (printed every run) as well as stdout, instead of stdout only.
ck("an alert failure can never block the order", "never block" in mb.lower())
ck("the failure is reported, not raised", "live play alert failed" in mb.lower())
ck("and it is visible in the run LOG, not only on stdout",
   "PRE-SUBMISSION ALERT FAILED (order still proceeds)" in mb)

# ---------------------------------------------------------------- no duplicates
# code only: the docstring says "push()" and a substring count reads that as a call
import ast as _ast  # noqa: E402
_t = _ast.parse(inspect.getsource(ex.live_play_alert))
for _n in _ast.walk(_t):
    if isinstance(_n, (_ast.FunctionDef, _ast.Module)) and _ast.get_docstring(_n):
        _n.body = _n.body[1:]
_code = _ast.unparse(_t)
# Dec 16: Dec 7 gave BM1 its own heading, so there are two push() calls - in the two arms of ONE if/else on the
# source. The invariant is one push per play on every path: exactly one push in each arm, none anywhere else.
_pushes = [n for n in _ast.walk(_t) if isinstance(n, _ast.Call) and getattr(n.func, "id", None) == "push"]
_arms = [n for n in _ast.walk(_t) if isinstance(n, _ast.If) and n.orelse
         and sum(isinstance(c, _ast.Call) and getattr(c.func, "id", None) == "push" for b in n.body for c in _ast.walk(b)) == 1
         and sum(isinstance(c, _ast.Call) and getattr(c.func, "id", None) == "push" for b in n.orelse for c in _ast.walk(b)) == 1]
ck("one push per play (push mirrors once to Telegram)", len(_pushes) == 2 and len(_arms) == 1, f"{len(_pushes)} pushes, {len(_arms)} if/else")
ck("the play alert does not also call tg() directly", "tg(" not in _code)
# Nov 12: already_handled is registry-first (a dict lookup against handled_pids()) and falls back
# to a DATE-BOUNDED pid search, so the call reads gsearch_strict(M, f"newer_than:...{pid(k)}").
# Still one search per pid; the literal spelling changed.
_ah = inspect.getsource(ex.already_handled)
ck("cross-run dedupe: a play is processed once (by pid, registry first then Gmail)",
   "pid(k)" in _ah and "gsearch_strict(M," in _ah and "seen.get(pid(k)" in _ah)
# The namespace rule now lives in handled_keys(), which calls itself "the ONLY place that rule
# lives" - rules/lane2 keep their own namespace, every other lane also dedupes on derive_key.
# Dec 16: checked by behaviour, not by the tuple's spelling (BM1 joined rules/lane2 on Dec 6).
_r1p = {"source": "r1", "play_key": "r1|NCAAF|A @ B|total|UNDER", "sport": "NCAAF", "game": "A @ B", "bet": "Under 48.5 (-110)"}
_hk = ex.handled_keys(_r1p)
ck("R1 plays use the game+side key namespace, so a re-sent alert never re-alerts",
   _r1p["play_key"] in _hk and ex.derive_key(_r1p) in _hk and ex.derive_key(_r1p) != _r1p["play_key"])
ck("rules / lane2 keep their own namespace", ex.handled_keys({"source": "rules", "play_key": "k1"}) == {"k1"})
ck("the outcome notes are separate events, still sent",
   'lane_note(r, "FILLED"' in inspect.getsource(ex.live_order))

# ---------------------------------------------------------------- nothing about betting changed
ck("units unchanged", (ex.LIVE_UNIT, ex.BOARD_UNIT, ex.R1_UNIT) == (100.0, 200.0, 200.0))
ck("caps unchanged", ex.BOARD_MAX_PLAYS == 10 and ex.R1_MAX_PLAYS == 10)
ck("limits unchanged", ex.BOARD_DAILY_RISK == 2000.0 and ex.R1_DAILY_RISK == 2000.0)
ck("global stop unchanged", ex.px_live.DAILY_STOP == 3000.0)
ck("tolerance unchanged", ex.TOL_BOOKS == ("prophetx", "novig") and ex.PX_TOL_CENTS == 2)
ck("cap unchanged", ex.CAP_LINE == -130)
ck("live_play_alert places nothing",
   not any(w in inspect.getsource(ex.live_play_alert) for w in ("place(", "submit_order", "_place(")))
ck("it does not touch qualification",
   not any(w in inspect.getsource(ex.live_play_alert) for w in ("phase1(", "agree_rules.r1", "r1_gate", "board_gate")))

ex.push, ex.tg = _push, _tg
print(f"PASS {len(OK)}   FAIL {len(BAD)}")
for b in BAD:
    print("  FAIL:", b)
sys.exit(1 if BAD else 0)
