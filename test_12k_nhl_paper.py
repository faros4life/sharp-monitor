#!/usr/bin/env python3
"""12K v2 NHL PAPER ONLY (Peter, Dec 17 2:00 PM). Pure - no venue, no registry.
NHL: no live order, no resting or replacement bid, decision still made and labelled PAPER ONLY.
NFL: untouched. Default is paper (a missing variable cannot re-arm NHL); only EXEC_12K_NHL_PAPER=off re-arms."""
import os
import subprocess
import sys

os.environ.pop("EXEC_12K_NHL_PAPER", None)
import executor as ex

OK, BAD = [], []


def ck(name, got, want):
    (OK if got == want else BAD).append(name)
    print(("  ok   " if got == want else "  FAIL ") + f"{name}: got {got!r} want {want!r}")


nhl = {"play": {"source": "12k", "league": "NHL", "game": "Calgary vs Tampa Bay", "start_utc": "2030-01-01T00:00:00Z"},
       "live": {"lane": "12k", "k12_v2": True, "k12_rest_only": True}, "entry": {"price_after_fee": 118}}
nfl = {"play": {"source": "12k", "league": "NFL", "game": "A vs B"}, "live": {"lane": "12k"}}
other = {"play": {"source": "bm1", "league": "NHL"}, "live": {"lane": "bm1"}}

ck("default is paper only", ex.K12_NHL_PAPER, True)
ck("NHL 12K decision is paper", ex.k12_nhl_paper(nhl), True)
ck("NFL 12K untouched", ex.k12_nhl_paper(nfl), False)
ck("other lanes on NHL untouched", ex.k12_nhl_paper(other), False)
lo = ex.live_order(nhl)
ck("live_order refuses NHL before anything", (lo.get("status"), lo.get("untransmitted")), ("refused", True))
ck("live_order reason says PAPER ONLY", "PAPER ONLY" in lo.get("reason", ""), True)
rb = ex.rest_bid(nhl)
ck("rest_bid refuses NHL (no resting or replacement bid)", (rb.get("status"), "PAPER ONLY" in rb.get("reason", "")),
   ("refused", True))
ck("NHL tag says PAPER ONLY", "PAPER ONLY" in ex.lane_tag({"play": {"source": "12k", "k12_v2": True, "sport": "NHL"}, "live": {}}), True)
ck("NFL tag unchanged", ex.lane_tag({"play": {"source": "12k", "k12_v2": True, "sport": "NFL", "k12_v3": True, "k12_tier": 1}, "live": {}}), "[12K v3 NFL T1] ")
# recorder: one record + one note per key, a failed read writes nothing
store, sent = {}, []
ex.registry.read_json = lambda path, timeout=15: (store.get(path), None if path in store else "http 404")
ex.registry.put_json = lambda path, obj, msg="", tries=3: store.__setitem__(path, obj) or True
ex.tg_push = lambda t, x: sent.append(x) or (True, True)
ex.K12N.update(risk=0.0, keys=set(), known=True)
pr = {"play": {"source": "12k", "league": "NHL", "sport": "NHL", "game": "Calgary vs Tampa Bay", "bet": "Tampa Bay -1.5 (+118)",
               "start_utc": "2030-01-01T00:00:00Z", "alert_utc": "2029-12-31T12:00:00Z"},
      "entry": {"price_after_fee": 118, "line": -1.5}}
ex.k12_nhl_paper_record(pr, "NHL|Calgary vs Tampa Bay|side|Tampa Bay", {"rest_risk": 84.75, "unit": 100.0})
ex.k12_nhl_paper_record(pr, "NHL|Calgary vs Tampa Bay|side|Tampa Bay", {"rest_risk": 84.75, "unit": 100.0})
it = store.get(ex.K12_NHL_PAPER_FILE, {}).get("items", {})
ck("one paper record per key", len(it), 1)
ck("paper bids send no notification (logged only)", len(sent), 0)
ck("record keeps bid price, line, start, expiry", [list(it.values())[0].get(k) for k in ("bid_am_after_fee", "line", "start_utc", "expires_utc")],
   [118, -1.5, "2030-01-01T00:00:00Z", "2029-12-31T23:30:00Z"])
src = open(os.path.join(os.path.dirname(os.path.abspath(__file__)), "executor.py")).read()
ck("decision branch converts NHL to paper", "if _nhl and K12_NHL_PAPER:" in src and "k12_nhl_paper_record(r, lk, _v2x)" in src, True)
off = subprocess.run([sys.executable, "-c", "import executor as ex; print(ex.K12_NHL_PAPER)"],
                     env=dict(os.environ, EXEC_12K_NHL_PAPER="off"), capture_output=True, text=True).stdout.split()
ck("only EXEC_12K_NHL_PAPER=off re-arms", off[-1:], ["False"])

ck("NHL paper is recorded when the master switch is the only refusal", "if why and not _pw and _v2x:" in src, True)
wf = open(os.path.join(os.path.dirname(os.path.abspath(__file__)), ".github/workflows/executor-dry-run.yml")).read()
ck("executor workflow wires the independent NHL switch, defaulting to paper",
   "EXEC_12K_NHL_PAPER: ${{ vars.EXEC_12K_NHL_PAPER || 'on' }}" in wf, True)
print(f"\n{len(OK)} passed, {len(BAD)} failed")
sys.exit(1 if BAD else 0)
