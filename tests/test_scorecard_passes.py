"""Dec 21: scorecard emails Peter once when a test is PROVEN ON ROI; repeats only after it drops out. No network."""
import os, sys
ROOT = os.path.join(os.path.dirname(os.path.abspath(__file__)), "..")
sys.path.insert(0, ROOT); os.chdir(ROOT)
import last50_report as L, registry, executor as ex
store, sent = {}, []
registry.read_json = lambda p, timeout=15: (store.get(p), None if p in store else "http 404")
registry.put_json = lambda p, o, message="": store.__setitem__(p, o) or True
ex.send = lambda subj, body, *a, **k: sent.append((subj, body))
P = F = 0
def ok(n, c):
    global P, F
    if c: P += 1
    else: F += 1; print("FAIL", n)
p = {"LANE 1": {"n": 50, "units": 9.1, "roi": 18.2, "ci": [0.01, 0.35], "verdict": "CONTINUE TESTING", "window": "a..b"}}
L.notify_passes(p)
ok("first pass emailed", len(sent) == 1 and sent[0][0].startswith("PASS - LANE 1") and "Sent by Claude" in sent[0][1].splitlines()[-1])
L.notify_passes(p)
ok("not repeated", len(sent) == 1)
L.notify_passes({})
L.notify_passes(p)
ok("re-emailed after dropping out", len(sent) == 2)
ok("no dollars", "$" not in sent[0][1])
print(f"{P} passed, {F} failed")
sys.exit(1 if F else 0)
