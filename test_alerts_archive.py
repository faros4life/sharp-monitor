"""Dec 10: liquidity alerts past 60 days are archived (not deleted) and the reports union them back."""
import json, os, sys, tempfile
from datetime import datetime, timezone
import liquidity_monitor as lm
import last50_report as L

OK, BAD = [], []
def ok(n, c): (OK if c else BAD).append(n); print(("ok   " if c else "FAIL ") + n)

N = datetime(2026, 12, 21, 20, 0, tzinfo=timezone.utc)
cut = "2026-10-22T20:00:00Z"
al = [{"key": "a", "alerted_utc": "2026-10-22T14:20:54Z", "result": "W"},
      {"key": "b", "alerted_utc": "2026-10-23T10:00:00Z", "result": None},
      {"key": "c", "alerted_utc": "2026-12-20T10:00:00Z", "result": None}]
with tempfile.TemporaryDirectory() as d:
    st = {}
    keep = lm.roll_alerts(list(al), cut, N, st, out_dir=d)
    ok("alert past 60 days leaves the live export", [a["key"] for a in keep] == ["b", "c"])
    arch = json.load(open(os.path.join(d, "alerts_archive", "2026-10-22.json")))["alerts"]
    ok("...and is in the archive with its result", arch == [al[0]])
    ok("nothing dropped on a second run the same day", lm.roll_alerts(list(al), cut, N, st, out_dir=d) == al)
    # reports: union live + archive, live first, no duplicates
    cwd = os.getcwd(); os.chdir(d)
    try:
        os.makedirs("liquidity/alerts_archive", exist_ok=True)
        json.dump({"alerts": [al[0], al[2]]}, open("liquidity/alerts_archive/2026-10-22.json", "w"))
        u = L.with_archive([al[1], dict(al[2], result="L")])
    finally:
        os.chdir(cwd)
    ok("reports see the archived alert again", [x["key"] for x in u] == ["b", "c", "a"])
    ok("the live export's newer result wins over an archived copy", [x for x in u if x["key"] == "c"][0]["result"] == "L")
with tempfile.TemporaryDirectory() as d:
    orig_save = lm.save
    lm.save = lambda path, obj: (_ for _ in ()).throw(OSError("disk"))
    try:
        try:
            keep = lm.roll_alerts(list(al), cut, N, {}, out_dir=d)
        except OSError:
            keep = list(al)            # the caller keeps every alert when the roll raises
    finally:
        lm.save = orig_save
    ok("archive write failure: nothing is dropped", len(keep) == 3)
print(f"\n{len(OK)} passed, {len(BAD)} failed"); sys.exit(1 if BAD else 0)
