"""Dec 14 (Peter: "compact"): liquidity alerts are written without spacing; the data a reader parses is unchanged."""
import json, os, tempfile
import liquidity_monitor as lm
ok = fail = 0
def check(c, msg):
    global ok, fail
    print(("  PASS " if c else "  FAIL ") + msg); ok += c; fail += (not c)
doc = {"note": "x", "v": 3, "alerts": [{"alerted_utc": "2026-12-14T20:10:25Z", "depth_by_book": {"kalshi": {"this_side": 12000.5}}, "pulled": False}]}
d = tempfile.mkdtemp()
a, b = os.path.join(d, "a", "alerts.json"), os.path.join(d, "b", "alerts.json")
lm.save(a, doc, compact=True); lm.save(b, doc)
ta, tb = open(a).read(), open(b).read()
check(json.loads(ta) == json.loads(tb) == doc, "compact and spaced files parse to the identical data")
check("\n" not in ta and ", " not in ta and ": " not in ta, "compact file has no spacing")
check(len(ta) < len(tb), "compact file is smaller")
check(lm.load(a, None) == doc, "the monitor's own loader reads the compact file")
src = open(lm.__file__).read()
check('"alerts": alerts}, compact=True)' in src, "the live alerts export is the call that is compacted")
print(f"PASS {ok}   FAIL {fail}")
raise SystemExit(1 if fail else 0)
