"""tracker_store.py (Dec 7): the encrypted tracker state outside git history - newest copy restored, every run saved,
the repo copy every 30 minutes. Offline: a scratch git repo and a fake release store."""
import json
import os
import shutil
import subprocess
import sys
import tempfile
import types

os.environ["TRACKER_PASSPHRASE"] = "test-only-passphrase"
HERE = os.path.dirname(os.path.abspath(__file__))
sys.path.insert(0, HERE)
import tracker_build as tb  # noqa: E402
import tracker_store as ts  # noqa: E402

OK, BAD = [], []


def ok(name, cond, info=""):
    (OK if cond else BAD).append(name)
    print(("PASS " if cond else "FAIL ") + name + ("" if cond else f"  {str(info)[:200]}"))


REL = {}


def fake_gh(*args, check=True):
    r = types.SimpleNamespace(returncode=0, stderr="", stdout="")
    if args[:2] == ("release", "view"):
        r.returncode = 0 if args[2] in REL else 1
    elif args[:2] == ("release", "create"):
        REL[args[2]] = {}
    elif args[:2] == ("release", "upload"):
        REL[args[2]][os.path.basename(args[3])] = open(args[3], "rb").read()
    elif args[:2] == ("release", "download"):
        tag, d = args[2], args[args.index("-D") + 1]
        names = [args[i + 1] for i, a in enumerate(args) if a == "-p"]
        if tag not in REL or any(n not in REL[tag] for n in names):
            r.returncode, r.stderr = 1, "release not found"
        else:
            for n in names:
                open(os.path.join(d, n), "wb").write(REL[tag][n])
    if check and r.returncode:
        raise RuntimeError(r.stderr)
    return r


ts._gh = fake_gh
root = tempfile.mkdtemp()
os.chdir(root)
run = lambda *a: subprocess.run(list(a), capture_output=True, text=True, check=True)
run("git", "init", "-q")
run("git", "config", "user.email", "t@t")
run("git", "config", "user.name", "t")
os.makedirs("tracker")
write = lambda bets: json.dump(tb.enc({"bets": bets}), open(ts.STATE, "w"))
bets_of = lambda: tb.dec(json.load(open(ts.STATE)))["bets"]
write({"a": 1})
import time as _tm
gt = int(_tm.time()) - 3600
ts.mark(now=gt)
run("git", "add", "-A")
run("git", "commit", "-q", "-m", "s1")
run("git", "commit", "-q", "--allow-empty", "-m", "a later commit of something else")

ok("no stored copy yet -> the repo copy is used", ts.restore() == "repo" and bets_of() == {"a": 1})
write({"a": 1, "b": 2})
ok("a run saves its state", ts.save(now=gt + 600) is True and set(REL["tracker-state"]) >= {"state.enc", "stamp.txt"})
ok("...with a 30-minute restore slot", any(n.startswith("state-slot-") for n in REL["tracker-state"]))
# Jan 2: --clobber deletes the asset first; one HTTP 500 must not leave the slot missing
_fails, _real, _wait = [1], ts._gh, ts.UPLOAD_WAIT_S
def _flaky(*args, check=True):
    if args[:2] == ("release", "upload") and "state-slot-" in args[3] and _fails:
        _fails.pop()
        REL[args[2]].pop(os.path.basename(args[3]), None)
        raise RuntimeError("gh release upload failed (1): HTTP 500")
    return _real(*args, check=check)
ts._gh, ts.UPLOAD_WAIT_S = _flaky, 0
_slot = f"state-slot-{((gt + 700) // 1800) % 48:02d}.enc"
ok("(Jan 2) a failed slot upload is retried and the slot still exists", ts.save(now=gt + 700) is True
   and not _fails and _slot in REL["tracker-state"])
ts._gh, ts.UPLOAD_WAIT_S = _real, _wait
run("git", "checkout", "-q", "--", ts.STATE)              # a fresh run: checkout holds the OLDER repo copy
ok("the next run starts from the NEWER stored copy", ts.restore() == "stored" and bets_of() == {"a": 1, "b": 2})
REL["tracker-state"]["stamp.txt"] = str(gt - 60).encode()
run("git", "checkout", "-q", "--", ts.STATE)
ok("a stored copy older than the repo's is ignored", ts.restore() == "repo" and bets_of() == {"a": 1})
REL["tracker-state"]["stamp.txt"] = str(gt + 900).encode()
REL["tracker-state"]["state.enc"] = b'{"broken": true}'
ok("a stored copy that does not decrypt is never copied over the repo's", ts.restore() == "repo" and bets_of() == {"a": 1})
open(ts.STATE, "w").write("garbage")
ok("an unreadable local state is never saved over the stored one", ts.save(now=gt + 1200) is False
   and REL["tracker-state"]["state.enc"] == b'{"broken": true}')
run("git", "checkout", "-q", "--", ts.STATE)
# due(): measured on origin/main - point a fake remote ref at HEAD
run("git", "update-ref", "refs/remotes/origin/main", "HEAD")
ok("repo copy not due inside 30 minutes", ts.due(now=gt + 29 * 60) is False)
ok("repo copy due at 30 minutes", ts.due(now=gt + 30 * 60) is True)
ok("the repo copy's age comes from its own stamp, not from the newest commit of anything (shallow checkout)",
   ts.git_time() == gt and ts.git_time("origin/main") == gt)

# Dec 8: fresh() / load() - the one door every reader uses
REL["tracker-state"]["state.enc"] = json.dumps(tb.enc({"bets": {"a": 1, "b": 2, "c": 3}})).encode()
REL["tracker-state"]["stamp.txt"] = str(gt + 1800).encode()


def fresh_run(env):
    for k in ("GITHUB_ACTIONS", "TRACKER_FETCH"):
        os.environ.pop(k, None)
    os.environ.update(env)
    ts._FRESH, ts._SAVED_AT = None, None
    run("git", "checkout", "-q", "--", ts.STATE)


fresh_run({})
ok("outside Actions: load() reads the repo copy, no fetch", ts.load()["bets"] == {"a": 1} and ts._FRESH == "local")
fresh_run({"GITHUB_ACTIONS": "true"})
ok("in Actions: load() reads the NEWER stored copy", ts.load()["bets"] == {"a": 1, "b": 2, "c": 3})
ok("... and saved_at() is the stored copy's stamp", int(ts.saved_at().timestamp()) == gt + 1800)
calls = []
real = ts._gh
ts._gh = lambda *a, **k: calls.append(a) or real(*a, **k)
ts.load()
ok("... fetched once per process, not once per read", calls == [])
ts._gh = real
fresh_run({"GITHUB_ACTIONS": "true", "TRACKER_FETCH": "0"})
ok("TRACKER_FETCH=0 (the job that writes the tracker): never fetched over", ts.load()["bets"] == {"a": 1})
REL["tracker-state"]["stamp.txt"] = str(gt - 60).encode()
fresh_run({"GITHUB_ACTIONS": "true"})
ok("a stored copy OLDER than the repo's is not used", ts.load()["bets"] == {"a": 1})
ok("... and saved_at() is then the repo copy's stamp", int(ts.saved_at().timestamp()) == gt)
REL["tracker-state"]["stamp.txt"] = str(gt + 1800).encode()
REL["tracker-state"]["state.enc"] = b'{"broken": true}'
fresh_run({"GITHUB_ACTIONS": "true"})
ok("a stored copy that does not decrypt is not used (repo copy read)", ts.load()["bets"] == {"a": 1})
saved_net = ts._download
ts._download = lambda td: (_ for _ in ()).throw(OSError("network down"))
fresh_run({"GITHUB_ACTIONS": "true"})
ok("a failed fetch falls back to the repo copy, never to nothing", ts.load()["bets"] == {"a": 1} and ts._FRESH == "repo")
ts._download = saved_net
for k in ("GITHUB_ACTIONS", "TRACKER_FETCH"):
    os.environ.pop(k, None)

# Dec 8: restore_or_hold - the tracker-WRITING job never builds on a stale repo copy when the newest one is unreadable
REL["tracker-state"]["state.enc"] = json.dumps(tb.enc({"bets": {"a": 1, "b": 2, "c": 3}})).encode()
REL["tracker-state"]["stamp.txt"] = str(gt + 1800).encode()
run("git", "checkout", "-q", "--", ts.STATE)
ok("hold-check: newest stored copy restored -> build (0)", ts.restore_or_hold(now=gt + 7200) == 0 and bets_of()["c"] == 3)
REL["tracker-state"]["stamp.txt"] = str(gt - 60).encode()
run("git", "checkout", "-q", "--", ts.STATE)
ok("hold-check: the repo copy is genuinely the newest -> build (0)", ts.restore_or_hold(now=gt + 7200) == 0)
saved_net = ts._download
ts._download = lambda td: False
run("git", "checkout", "-q", "--", ts.STATE)
ok("hold-check: stored copy unreachable but the repo copy is fresh (<= 45 min, i.e. before the cutover) -> build (0)",
   ts.restore_or_hold(now=gt + 30 * 60) == 0)
ok("hold-check: stored copy unreachable and the repo copy is stale -> HOLD (3), checkout copy untouched",
   ts.restore_or_hold(now=gt + 3 * 3600) == 3 and bets_of() == {"a": 1})
ts._download = saved_net
REL["tracker-state"]["stamp.txt"] = str(gt + 1800).encode()
REL["tracker-state"]["state.enc"] = b'{"broken": true}'
run("git", "checkout", "-q", "--", ts.STATE)
ok("hold-check: stored copy unreadable and the repo copy is stale -> HOLD (3)", ts.restore_or_hold(now=gt + 3 * 3600) == 3)
os.chdir(HERE)
shutil.rmtree(root, ignore_errors=True)

Y = open(".github/workflows/bets-board.yml").read()
i_r, i_t = Y.index("python -u tracker_store.py restore"), Y.index("python -u tracker_build.py")
ok("workflow: restore runs before the tracker build", i_r < i_t)
ok("workflow: save runs every run, after the tracker and the recap", Y.index("python -u plays_recap.py")
   < Y.index("python -u tracker_store.py save") < Y.index("Commit lane log and encrypted tracker state"))
ok("workflow: a committed repo copy records its save time", "python3 tracker_store.py mark" in Y)
ok("workflow (Dec 8): the state is committed ONLY when this run's release save FAILED (held or saved runs commit none)",
   '[ "$TSAVE" != "failure" ] && git cat-file -e origin/main:tracker/state.enc' in Y and "TSAVE: ${{ steps.tsave.outcome }}" in Y
   and "tracker_store.py due" not in Y)
ok("workflow (Dec 8): the tracker job starts with restore-or-hold, and a hold skips build, recap and save",
   "python -u tracker_store.py restore-or-hold" in Y and Y.count("if: steps.trestore.outcome == 'success'") == 3)

# Dec 8 completeness guard: once the repo copy stops updating, a reader that opens tracker/state.enc directly would
# read a FROZEN tracker without a word. Every reader must go through tracker_store.load() (or fresh()).
import glob  # noqa: E402
import re  # noqa: E402
ALLOWED = {"tracker_store.py", "tracker_build.py", "backup_restore_test.py", "offsite_backup.py"}
raw = []
for f in sorted(glob.glob(os.path.join(HERE, "*.py"))):
    b = os.path.basename(f)
    if b in ALLOWED or b.startswith("test_"):
        continue
    s = open(f).read()
    names = ["tb.STATE", "tracker_build.STATE", '"tracker/state.enc"', "'tracker/state.enc'"] + \
        re.findall(r'^(\w+)\s*=\s*["\']tracker/state\.enc["\']', s, re.M)
    for nm in names:
        if re.search(r'open\(\s*' + re.escape(nm) + r'\s*[,)]', s):
            raw.append(f"{b}: open({nm})")
ok("every tracker reader goes through tracker_store (none opens tracker/state.enc directly)", not raw, raw)
ok("the job that writes the tracker never fetches over it (TRACKER_FETCH=0 at job level)",
   'TRACKER_FETCH: "0"' in Y)
# Dec 9: a tracker READER in Actions leaves tracker/state.enc modified (fresh() swaps in the newest copy). A workflow that
# then commits with "pull --rebase" (no --autostash) refuses on the unstaged file - bot-live-export failed so on Dec 8.
stuck = []
for f in sorted(glob.glob(os.path.join(HERE, ".github", "workflows", "*.yml"))):
    w = open(f).read()
    if "TRACKER_PASSPHRASE" in w and re.search(r"git pull[^\n]*--rebase", w) and "--autostash" not in w \
            and "TRACKER_FETCH" not in w and "git checkout -- tracker/state.enc" not in w:
        stuck.append(os.path.basename(f))
ok("every tracker-reading workflow that commits discards the swapped-in state before pull --rebase", not stuck, stuck)
print(f"\n{len(OK)} passed, {len(BAD)} failed")
sys.exit(1 if BAD else 0)
