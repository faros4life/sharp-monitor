"""accum_daily (Dec 14): a day bigger than one release asset is stored as parts, every line is kept, both copies are
verified, the run release goes only after that, and a failure says WHY in the log (Dec 13 printed only the class)."""
import gzip
import io
import json
import os
import shutil
import sys
import tempfile
from contextlib import redirect_stdout
from datetime import date, datetime, timezone

R = []


def ok(name, cond, got=None):
    R.append(bool(cond))
    print(("PASS  " if cond else "FAIL  ") + name + ("" if cond else f"   got: {got}"))


import accum_daily as ad

ok("plan_parts: groups in order under the cap", ad.plan_parts([4, 4, 4, 4, 4], 10) == [[0, 1], [2, 3], [4]],
   ad.plan_parts([4, 4, 4, 4, 4], 10))
ok("plan_parts: one part when everything fits", ad.plan_parts([1, 2, 3], 100) == [[0, 1, 2]])
ok("plan_parts: an oversize file gets its own part", ad.plan_parts([5, 20, 5], 10) == [[0], [1], [2]])
ok("plan_parts: no files, no parts", ad.plan_parts([], 10) == [])
ok("one part keeps the old name", ad.part_name("books", date(2026, 12, 12), 1, 1) == "books-20261212.jsonl.gz")
ok("parts are -pN and retention still reads the date at [6:14]",
   ad.part_name("books", date(2026, 12, 12), 2, 3) == "books-20261212-p2.jsonl.gz"
   and ad.part_name("books", date(2026, 12, 12), 2, 3)[6:14] == "20261212")
ok("default part size is under GitHub's 2 GiB asset limit", ad.PART_MAX < 2 * 1024 ** 3)

# ---- do_day end to end against a fake release store
root = tempfile.mkdtemp()
store = {}                                   # (repo, tag) -> dir
deleted = []


def _dir(repo, tag):
    d = store.setdefault((repo, tag), os.path.join(root, "store", repo.replace("/", "_"), tag))
    os.makedirs(d, exist_ok=True)
    return d


class St:
    PRIMARY_REPO, BACKUP_REPO = "p/p", "b/b"
    fail_upload_over = None

    @staticmethod
    def assets(repo, tag):
        d = store.get((repo, tag))
        return [{"name": n} for n in sorted(os.listdir(d))] if d and os.path.isdir(d) else []

    @staticmethod
    def download(repo, tag, name, dest):
        src = os.path.join(_dir(repo, tag), name)
        if not os.path.exists(src):
            return None
        shutil.copy(src, os.path.join(dest, name))
        return os.path.join(dest, name)

    @staticmethod
    def upload(repo, tag, path, clobber=True):
        if St.fail_upload_over is not None and os.path.getsize(path) > St.fail_upload_over:
            raise RuntimeError(f"gh release upload failed (1): HTTP 422: Validation Failed (name={os.path.basename(path)})")
        shutil.copy(path, os.path.join(_dir(repo, tag), os.path.basename(path)))

    @staticmethod
    def delete_release(repo, tag):
        deleted.append(tag)
        shutil.rmtree(_dir(repo, tag))
        store.pop((repo, tag), None)
        return True


class Fs:
    @staticmethod
    def encrypt_file(a, b):
        open(b, "wb").write(b"ENC" + open(a, "rb").read()[::-1])

    @staticmethod
    def decrypt_file(a, b):
        open(b, "wb").write(open(a, "rb").read()[3:][::-1])


ad.st, ad.fs = St, Fs
day = date(2026, 12, 12)
run = _dir("p/p", "accum-run-20261212")
n_lines = 0
for i in range(6):
    with gzip.open(os.path.join(run, f"books-main-20261212T{i:02d}0000Z.jsonl.gz"), "wt") as f:
        for j in range(50):
            f.write(json.dumps({"kind": "book_read", "ex": "novig", "url": f"https://x/{i}/{j}?a=1",
                                "cap_utc": f"2026-12-12T{i:02d}:00:{j:02d}Z"}) + "\n")
            n_lines += 1
with gzip.open(os.path.join(run, "novig-trades-20261212T010000Z.jsonl.gz"), "wt") as f:
    f.write(json.dumps({"kind": "trade", "ex": "novig", "marketId": "m1", "raw": {"outcomeId": "o", "qty": 3}}) + "\n")
one = max(os.path.getsize(os.path.join(run, n)) for n in os.listdir(run) if n.startswith("books-"))
ad.PART_MAX = one * 2 + 1                     # two run files per part -> three book parts
td = tempfile.mkdtemp()
summ = ad.do_day(day, td)
prim = sorted(os.listdir(_dir("p/p", "accum-day-202612")))
back = sorted(os.listdir(_dir("b/b", "accum-backup-202612")))
ok("books split into three parts plus trades and summary on the primary",
   prim == ["books-20261212-p1.jsonl.gz", "books-20261212-p2.jsonl.gz", "books-20261212-p3.jsonl.gz",
            "novig-trades-20261212.jsonl.gz", "summary-20261212.json"], prim)
ok("every primary file has an encrypted backup", back == [n + ".enc" for n in prim], back)
got = sum(1 for n in prim if n.startswith("books-") for _ in gzip.open(os.path.join(_dir("p/p", "accum-day-202612"), n), "rt"))
ok("every book line kept across the parts", got == n_lines == summ["files"]["books"]["lines"], (got, n_lines))
ok("summary counts run files and parts", summ["files"]["books"]["files"] == 6 and summ["files"]["books"]["parts"] == 3,
   summ["files"]["books"])
ok("summary reads all parts", summ["exchanges"]["novig"]["reads"] == n_lines and summ["exchanges"]["novig"]["distinct_urls"] == n_lines)
ok("trades kept as one file with its old name", summ["files"]["novig-trades"]["parts"] == 1
   and summ["novig_markets"]["m1"]["qty_by_outcome"] == {"o": 3.0})
ok("run release deleted only after both copies verified", deleted == ["accum-run-20261212"], deleted)

# ---- a refused upload keeps the run files and the log says why
deleted.clear()
day2 = date(2026, 12, 13)
run2 = _dir("p/p", "accum-run-20261213")
with gzip.open(os.path.join(run2, "books-main-20261213T000000Z.jsonl.gz"), "wt") as f:
    f.write(json.dumps({"kind": "book_read", "ex": "kalshi", "url": "u", "cap_utc": "2026-12-13T00:00:00Z"}) + "\n")
St.fail_upload_over = 0
ad.datetime = type("D", (), {"now": staticmethod(lambda tz=None: datetime(2026, 12, 14, 7, tzinfo=timezone.utc))})
ad.retention = lambda today: None
ad.ntfy = lambda t, m: None
ad.coverage = lambda d, s: []
os.environ["ACCUM_LOOKBACK_DAYS"] = "1"
buf = io.StringIO()
try:
    with redirect_stdout(buf):
        ad.main()
    code = 0
except SystemExit as e:
    code = e.code
out = buf.getvalue()
ok("a failed day exits non-zero", code == 1, code)
ok("the log carries the failure message, not only the class", "HTTP 422" in out and "RuntimeError:" in out, out)
ok("run files kept when the day did not store", deleted == [] and os.listdir(run2), deleted)

print(f"\n{sum(R)} passed, {len(R) - sum(R)} failed")
sys.exit(0 if all(R) else 1)
