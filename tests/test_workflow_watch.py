"""Dec 16: the all-jobs watch must catch the two outages that went unescalated (Model Lab timeouts, census failures),
a flapping job, a stuck queue and an unreadable repo - and must NOT fire on concurrency queue drops or a live loop job."""
import os, sys, tempfile
from datetime import datetime, timedelta, timezone
sys.path.insert(0, os.path.join(os.path.dirname(__file__), ".."))
import workflow_watch as ww

NOW = datetime(2026, 12, 16, 18, 0, tzinfo=timezone.utc)
iso = lambda d: d.strftime("%Y-%m-%dT%H:%M:%SZ")


def run(h_ago, concl, dur_min=1, status="completed"):
    c = NOW - timedelta(hours=h_ago)
    return {"created_at": iso(c), "run_started_at": iso(c), "updated_at": iso(c + timedelta(minutes=dur_min)),
            "status": status, "conclusion": concl if status == "completed" else None}


R = "faros4life/sharp-monitor"
# Model Lab: daily, each run killed at the 320-min step timeout -> reported `cancelled` after ~330 min
lab = [run(24 * i + 1, "cancelled", 330) for i in range(5)] + [run(24 * 6, "success", 200)]
b = ww.evaluate(NOW, R, {"model-lab.yml": lab}, {"model-lab.yml": (1, True, 360)})
assert "WF_FAIL:sharp-monitor/model-lab.yml" in b, b
assert "WF_STALE:sharp-monitor/model-lab.yml" in b, b

# concurrency queue drops (cancelled in seconds) between successes: silent
fw = [run(0.1 * i, "cancelled", 0) if i % 2 else run(0.1 * i, "success", 4) for i in range(12)]
assert ww.evaluate(NOW, R, {"x.yml": fw}, {"x.yml": (2, True, 20)}) == {}, "queue drops are not failures"

# a long loop job: only drops + one live run -> alive, not stale
loop = [run(0.05, None, status="in_progress")] + [run(0.1 * i, "cancelled", 0) for i in range(1, 11)]
assert ww.evaluate(NOW, R, {"fw.yml": loop}, {"fw.yml": (2, True, 345)}) == {}

# census: hourly failures -> FAIL with one run (critical)
cen = [run(i, "failure") for i in range(12)]
assert "WF_FAIL:sharp-monitor/c.yml" in ww.evaluate(NOW, R, {"c.yml": cen}, {"c.yml": (1, True, 5)})

# flapping: F S F F F never two... (newest first: F, S, F, S, F) -> 3 of 5
fl = [run(24 * i, c) for i, c in enumerate(["failure", "success", "failure", "success", "failure"])]
assert "flapping" in ww.evaluate(NOW, R, {"f.yml": fl}, {"f.yml": (2, False, 60)})["WF_FAIL:sharp-monitor/f.yml"].lower()

# stuck in queue (self-hosted runner offline) and unreadable history
q = [run(1, None, status="queued")] + [run(1 + i, "success") for i in range(5)]
assert "WF_STUCK:sharp-monitor/q.yml" in ww.evaluate(NOW, R, {"q.yml": q}, {"q.yml": (2, True, 5)})
assert "WF_UNREADABLE:sharp-monitor/u.yml" in ww.evaluate(NOW, R, {"u.yml": None}, {"u.yml": (2, True, 5)})

# a healthy hourly job: silent
ok = [run(i, "success") for i in range(12)]
assert ww.evaluate(NOW, R, {"o.yml": ok}, {"o.yml": (2, True, 10)}) == {}

# a missing workflow directory is reported, never read as "nothing to watch"
assert ww.watch_list(R, os.path.join(tempfile.mkdtemp(), "nope")) is None
# research-* jobs and dispatch-only jobs are skipped; scheduled ones and EXTRA ones are watched
real = ww.watch_list(R, os.path.join(os.path.dirname(__file__), "..", ".github", "workflows"))
assert "model-lab.yml" in real and "feed-watch.yml" in real and not any(k.startswith("research-") for k in real)

# feed_watch: WF warning leads with the job name; reminder wording
import feed_watch as fwm
t, body = fwm.warn_text("WF_FAIL:sharp-monitor/model-lab.yml", "x", NOW, still=True)
assert t == "STILL FAILING: MODEL-LAB" and body.startswith(t), (t, body)
print("test_workflow_watch: OK")
