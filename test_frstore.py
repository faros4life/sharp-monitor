"""frstore.py (Dec 7): permanent storage for the fair-replay history. Runs offline against a fake `gh` release store."""
import gzip
import json
import os
import shutil
import sys
import tempfile
import time
import types

os.environ["TRACKER_PASSPHRASE"] = "test-only-passphrase"
OK, BAD = [], []


def ok(name, cond, info=""):
    (OK if cond else BAD).append(name)
    print(("PASS " if cond else "FAIL ") + name + ("" if cond else f"  {str(info)[:200]}"))


root = tempfile.mkdtemp()
os.environ["HCACHE_DIR"] = os.path.join(root, "frcache")
import frstore as fs  # noqa: E402

fs.DIR = os.environ["HCACHE_DIR"]
os.makedirs(fs.DIR)
STORE, CALLS = {}, []


def fake_gh(repo, *args, check=True):
    CALLS.append((repo,) + args)
    rel = STORE.get(repo, {})
    r = types.SimpleNamespace(returncode=0, stderr="", stdout="")
    if args[:2] == ("release", "view"):
        r.returncode = 0 if args[2] in rel else 1
    elif args[:2] == ("release", "create"):
        STORE.setdefault(repo, {})[args[2]] = {}
    elif args[:2] == ("release", "upload"):
        if args[2] not in rel:
            r.returncode, r.stderr = 1, "release not found"
        else:
            rel[args[2]][os.path.basename(args[3])] = open(args[3], "rb").read()
    elif args[:2] == ("release", "download"):
        tag, name, d = args[2], args[args.index("-p") + 1], args[args.index("-D") + 1]
        if tag not in rel:
            r.returncode, r.stderr = 1, "release not found"
        elif name not in rel[tag]:
            r.returncode, r.stderr = 1, "no assets match the file pattern"
        else:
            open(os.path.join(d, name), "wb").write(rel[tag][name])
    if check and r.returncode:
        raise RuntimeError(r.stderr)
    return r


fs._gh = fake_gh


def write(name, obj, age=600):
    p = os.path.join(fs.DIR, name)
    with gzip.open(p, "wt") as fh:
        json.dump(obj, fh)
    t = time.time() - age
    os.utime(p, (t, t))
    return p


# 1 encryption: round trip across chunks, tamper and truncation fail
fs.CHUNK = 1000
src = os.path.join(root, "plain.bin")
open(src, "wb").write(os.urandom(3500))
fs.encrypt_file(src, src + ".enc")
fs.decrypt_file(src + ".enc", src + ".dec")
ok("backup encryption round-trips over several chunks", open(src, "rb").read() == open(src + ".dec", "rb").read())
ok("the backup file is not the plain bytes", open(src, "rb").read()[:100] not in open(src + ".enc", "rb").read())
raw = bytearray(open(src + ".enc", "rb").read())
raw[60] ^= 1
open(src + ".bad", "wb").write(bytes(raw))
try:
    fs.decrypt_file(src + ".bad", src + ".x")
    ok("a flipped byte fails the decrypt", False)
except Exception:
    ok("a flipped byte fails the decrypt", True)
full = open(src + ".enc", "rb").read()
cut = 24 + 4 + 1000 + 16          # header + the first chunk only
open(src + ".cut", "wb").write(full[:cut])
try:
    fs.decrypt_file(src + ".cut", src + ".x")
    ok("a truncated backup fails the decrypt (no silent partial restore)", False)
except Exception:
    ok("a truncated backup fails the decrypt (no silent partial restore)", True)
_pw = os.environ.pop("TRACKER_PASSPHRASE")
try:
    fs.encrypt_file(src, src + ".nokey")
    ok("no passphrase -> refuses to write an unencrypted backup", False)
except RuntimeError:
    ok("no passphrase -> refuses to write an unencrypted backup", True)
os.environ["TRACKER_PASSPHRASE"] = _pw
fs.CHUNK = 16 * 2**20

# 2 first save: both releases created, parts within the cap, manifest on both copies
for i in range(6):
    write(f"g{i}__pinnacle.json.gz", {"markets": {"m": {"ticks": list(range(400))}}, "i": i})
write("g9__novig.us.json.gz", {"_empty_by": "paid"})
young = write("g7__pinnacle.json.gz", {"x": 1}, age=10)
broken = os.path.join(fs.DIR, "g8__kalshi.json.gz")
open(broken, "wb").write(gzip.compress(json.dumps({"a": list(range(1000))}).encode())[:200])
os.utime(broken, (time.time() - 600, time.time() - 600))
fs.PART_MAX = 2500
res = fs.save("checkpoint")
ok("both releases exist after the first save", fs.PRIMARY[1] in STORE.get(fs.PRIMARY[0], {})
   and fs.BACKUP[1] in STORE.get(fs.BACKUP[0], {}))
prim, back = STORE[fs.PRIMARY[0]][fs.PRIMARY[1]], STORE[fs.BACKUP[0]][fs.BACKUP[1]]
m = json.loads(prim["manifest.json"])
ok("7 settled, readable files saved (young one waits, broken one excluded)", res["files"] == 7 and len(m["files"]) == 7, res)
ok("the broken file is DELETED so the next download fetches it again", not os.path.exists(broken) and res["broken"] == 1)
ok("a file still being written is left for the next save", "g7__pinnacle.json.gz" not in m["files"] and os.path.exists(young))
ok("parts split at the size cap", len(m["parts"]) >= 2 and all(p["bytes"] <= 2500 + 10240 * 2 for p in m["parts"]), m["parts"])
ok("every part is on the primary in plain form and on the backup encrypted",
   all(p["name"] in prim and p["name"] + ".enc" in back and back[p["name"] + ".enc"][:4] == fs.MAGIC for p in m["parts"]))
ok("the backup manifest is encrypted too", back["manifest.json.enc"][:4] == fs.MAGIC and "manifest.json" not in back)
ok("a paid-key empty answer is stored but flagged (it is re-fetched, not trusted)", m["paid_empty"] == ["g9__novig.us.json.gz"])

# 3 a second save stores only what is new
os.utime(young, (time.time() - 600, time.time() - 600))
n_parts = len(m["parts"])
res2 = fs.save("t2")
m = json.loads(prim["manifest.json"])
ok("second save uploads only the new file", res2["files"] == 1 and len(m["files"]) == 8 and len(m["parts"]) == n_parts + 1)
ok("nothing new -> no upload", fs.save("t3")["files"] == 0)

# 4 restore (list): stored names minus paid-empty, and hist_cache treats them as present
lp = fs.restore("list", os.path.join(root, "have.txt"))
names = open(lp).read().split()
ok("list restore names every stored file except paid-empty ones", len(names) == 7 and "g9__novig.us.json.gz" not in names)
os.environ["HCACHE_REMOTE_LIST"] = lp
import hist_cache as hc  # noqa: E402
hc.DIR = os.path.join(root, "empty")
hc._REMOTE["set"] = None
ok("hist_cache: a stored file counts as downloaded", hc.have("g3", "pinnacle") is True)
ok("hist_cache: an unstored file is still missing", hc.have("g3", "kalshi") is False)
ok("hist_cache: a paid-empty answer is not on the list, so it re-fetches", "g9__novig.us.json.gz" not in hc.remote())
del os.environ["HCACHE_REMOTE_LIST"]

# 5 restore (full): every part unpacked and verified; a corrupt primary part comes from the backup
shutil.rmtree(fs.DIR)
os.makedirs(fs.DIR)
first = m["parts"][0]["name"]
good = prim[first]
prim[first] = good[:-5] + b"xxxxx"
fs.restore("full")
got = sorted(os.listdir(fs.DIR))
ok("full restore unpacks every stored file", len(got) == 8, got)
ok("a corrupt primary part is replaced from the encrypted backup (sha256 checked)",
   json.load(gzip.open(os.path.join(fs.DIR, "g0__pinnacle.json.gz"), "rt"))["i"] == 0)
del back[first + ".enc"]
shutil.rmtree(fs.DIR)
os.makedirs(fs.DIR)
try:
    fs.restore("full")
    ok("a part unreadable on BOTH copies fails the restore loudly", False)
except RuntimeError:
    ok("a part unreadable on BOTH copies fails the restore loudly", True)
prim[first] = good

# 6 manifest safety
STORE[fs.PRIMARY[0]][fs.PRIMARY[1]].pop("manifest.json")
mm, src_ = fs.load_manifest()
ok("primary manifest missing -> the backup's is used", src_ == "backup" and len(mm["files"]) == 8)
_real = fs._gh
fs._gh = lambda repo, *a, check=True: types.SimpleNamespace(returncode=1, stderr="HTTP 502 bad gateway", stdout="")
try:
    fs.load_manifest()
    ok("an UNREADABLE manifest is never mistaken for a first run (fail closed)", False)
except RuntimeError:
    ok("an UNREADABLE manifest is never mistaken for a first run (fail closed)", True)
fs._gh = _real

# 7 wiring
Y = open(".github/workflows/fair-replay.yml").read()
ok("workflow: no Actions cache for the history any more", "actions/cache" not in Y and "fairrep-" not in Y)
ok("workflow: raw ticks (no thinning)", 'HCACHE_THIN_S: "0"' in Y)
ok("workflow: save runs even when the run is stopped", "if: always() && inputs.phase != 'compute'" in Y
   and "python -u frstore.py save" in Y)
ok("workflow: checkpoints every 30 minutes inside the download", 'FRSTORE_CHECKPOINT_MIN: "30"' in Y and 'FRSTORE: "1"' in Y)
ok("workflow: BM1 board games only", "REPLAY_ONLY: bm1board" in Y)
ok("workflow: can write its own backup release", "contents: write" in Y)
E = open(".github/workflows/edge-tests.yml").read()
ok("backtests restore from permanent storage, not the cache", "frstore.py restore --mode full" in E and "fairrep-" not in E)
R = open("fair_replay.py").read()
ok("replay checkpoints from inside the download loop", "frstore.checkpoint_due()" in R and "frstore.checkpoint()" in R)
ok("replay unpacks the full history before computing", 'frstore.restore("full")' in R)

shutil.rmtree(root, ignore_errors=True)
print(f"\n{len(OK)} passed, {len(BAD)} failed")
sys.exit(1 if BAD else 0)
