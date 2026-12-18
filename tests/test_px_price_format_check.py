"""Dec 18: the daily ProphetX price-format check tells American odds from probabilities, and keeps 'format changed'
(alert) apart from 'unreadable' (no alert)."""
import os
import sys

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
import px_price_format_check as pf

P = F = 0


def ok(name, cond):
    global P, F
    if cond:
        P += 1
    else:
        F += 1
        print("FAIL", name)


ok("integer American odds", pf.classify([184, -194, -25000, 2500]) == "AMERICAN")
ok("probabilities", pf.classify([0.545, 0.042, 0.9855]) == "PROBABILITY")
ok("a mix is not American", pf.classify([184, 0.55]) == "MIXED")
ok("decimal odds are not American", pf.classify([1.91, 2.5]) == "MIXED")
ok("nothing read", pf.classify([]) == "NONE")

sent = []
pf.alert = lambda t, b: sent.append(t)
pf.sample = lambda *a, **k: [0.5, 0.4]
ok("probability in production -> exit 1", pf.main() == 1)
ok("... and the alert is sent", sent == ["ProphetX PRICE FORMAT CHANGED"])
sent.clear()
pf.sample = lambda *a, **k: (_ for _ in ()).throw(RuntimeError("down"))
ok("unreadable -> exit 2", pf.main() == 2)
ok("... with NO format alert", sent == [])
pf.sample = lambda *a, **k: []
ok("no prices -> exit 2, no alert", pf.main() == 2 and sent == [])
os.environ.pop("PX_SANDBOX_BASE", None)
pf.sample = lambda *a, **k: [-110, 120]
ok("American -> exit 0, no alert", pf.main() == 0 and sent == [])

print(f"{P} passed, {F} failed")
sys.exit(1 if F else 0)
