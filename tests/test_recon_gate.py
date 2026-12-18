"""Dec 18: performance reports are HELD until Muse's tracker export reconciles with the scoreboard."""
import os, sys
from datetime import datetime, timezone
sys.path.insert(0, os.path.join(os.path.dirname(__file__), ".."))
import recon_gate as G
now = datetime(2026, 12, 18, 10, 24, tzinfo=timezone.utc)          # 5:24 AM ET, the last-50 run
fresh, stale = "2026-12-18T09:30:00Z", "2026-12-18T00:27:58Z"     # 4:30 AM ET vs 7:30 PM ET the night before
row = lambda ev, st="PENDING": {"sport": "NBA", "game": "A @ B", "bet": "Under 210.5", "book": "Novig", "event_et": ev, "status": st}
ok, iss, det = G.check({"export_sent_utc": fresh, "rows": [row("2026-12-18 19:00")]}, now)
assert ok and not iss, iss                                          # tonight's open bet is fine
ok, iss, _ = G.check({"export_sent_utc": stale, "rows": []}, now)
assert not ok and "predates" in iss[0], "the 7:30 PM export cannot carry last night's results"
ok, iss, det = G.check({"export_sent_utc": fresh, "rows": [row("2026-12-16 19:00", "BLANK"), row("2026-12-18 19:00")]}, now)
assert not ok and "1 tracker row" in iss[0] and "status BLANK" in det[0], (iss, det)
ok, iss, _ = G.check({"export_sent_utc": fresh, "rows": [row("2026-12-17 19:00")]}, now)
assert not ok, "a game that started 9.5 h before the export and is still open is a lag"
ok, iss, _ = G.check({"export_sent_utc": fresh, "rows": [row("2026-12-18 00:30")]}, now)
assert ok, "within 5 h of the start is not yet a lag"
ok, iss, _ = G.check(None, now)
assert not ok and "unreadable" in iss[0], "unreadable copy is never 'reconciled'"
assert G.gate(now, reader=lambda p: (None, "http 404"))[0] is False
assert G.last_cutoff(datetime(2026, 12, 18, 8, 0, tzinfo=timezone.utc)).isoformat() == "2026-12-17T09:00:00+00:00"
n = G.held_notice("Bets VALUE LAB - LAST-50 REPORT", ["x"], ["y"])
assert "HELD" in n and "x" in n and "y" in n
# both performance mailers are gated
root = os.path.join(os.path.dirname(__file__), "..")
for f in ("last50_report.py", "executed_clv.py"):
    assert "recon_gate.gate()" in open(os.path.join(root, f)).read(), f
print("test_recon_gate: OK")

# Dec 18: duplicate REPORT HELD notices are suppressed until the issue set changes; publishing clears the hold
store = {}
rd = lambda p: (store.get(p), None if p in store else "http 404")
def wr(p, o, m=""):
    store[p] = json.loads(json.dumps(o)); return True
import json
os.environ["GITHUB_WORKFLOW_REF"] = "faros4life/sharp-monitor/.github/workflows/last50-report.yml@refs/heads/main"
S = "Bets VALUE LAB - LAST-50 REPORT"
assert G.held_record(S, ["a"], now, rd, wr) is True, "first hold -> notice"
assert store[G.HELD_PATH][S]["workflow"] == "last50-report.yml"
assert G.held_record(S, ["a"], now, rd, wr) is False, "same issue -> suppressed"
assert G.held_record(S, ["a", "b"], now, rd, wr) is True, "issue changed -> notice"
assert G.held_record("Bets EXECUTED CLV", ["a"], now, rd, wr) is True, "each report has its own state"
G.held_clear(S, rd, wr)
assert S not in store[G.HELD_PATH] and "Bets EXECUTED CLV" in store[G.HELD_PATH]
assert G.held_record(S, ["a", "b"], now, rd, wr) is True, "after publishing, a new hold notifies again"
assert G.held_record(S, ["x"], now, lambda p: (None, "http 500"), wr) is True, "unreadable state -> notice never lost"
assert G.held_record(S, ["x"], now, rd, lambda *a: False) is True, "unwritable state -> notice never lost"
for f in ("last50_report.py", "executed_clv.py"):
    src = open(os.path.join(root, f)).read()
    assert "recon_gate.held_record(subject, _iss)" in src and "recon_gate.held_clear(subject)" in src, f
print("test_recon_gate held-dedupe: OK")
