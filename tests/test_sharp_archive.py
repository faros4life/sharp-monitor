"""Dec 24: aged-out sharp alerts stay in the reports; the archive is append-only; the rotation input is unchanged."""
import json, os, sys, tempfile
ROOT = os.path.join(os.path.dirname(os.path.abspath(__file__)), ".."); sys.path.insert(0, ROOT); os.chdir(ROOT)
import sharp_archive as s, last50_report as L
f = 0
def ok(n, c):
    global f
    f += not c; print(("ok   " if c else "FAIL ") + n)
a = lambda t, r="W": {"alert_utc": t, "game": "A @ B", "bet": "Over 1", "book_key": "novig", "result": r}
old = s.add([], [a("2026-11-01T00:00:00Z"), a("2026-11-02T00:00:00Z", None), a("2026-12-20T00:00:00Z")], "2026-11-24")
ok("only graded, aged rows archived", [x["alert_utc"][:10] for x in old] == ["2026-11-01"])
ok("append-only: an archived result never changes", s.add(old, [a("2026-11-01T00:00:00Z", "L")], "2026-11-24") == old)
with tempfile.TemporaryDirectory() as d:
    p = os.path.join(d, "x.json"); s.write(old, p)
    ok("union, no duplicates", len(s.merged([a("2026-11-01T00:00:00Z"), a("2026-12-20T00:00:00Z")], p)) == 2 and len(s.merged([], p)) == 1)
    open(p, "w").write("{bad")
    try: s.read(p); ok("damaged archive refuses", False)
    except Exception: ok("damaged archive refuses", True)
n = len(L.sharp_alerts()); os.environ["ROTATION_EXPORT"] = "x"; m = len(L.sharp_alerts()); os.environ.pop("ROTATION_EXPORT")
ok("reports see the archive; rotation input does not", n > m)
sys.exit(1 if f else 0)
