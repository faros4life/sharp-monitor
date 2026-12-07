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
os.chdir(HERE)
shutil.rmtree(root, ignore_errors=True)

Y = open(".github/workflows/bets-board.yml").read()
i_r, i_t = Y.index("python -u tracker_store.py restore"), Y.index("python -u tracker_build.py")
ok("workflow: restore runs before the tracker build", i_r < i_t)
ok("workflow: save runs every run, after the tracker and the recap", Y.index("python -u plays_recap.py")
   < Y.index("python -u tracker_store.py save") < Y.index("Commit lane log and encrypted tracker state"))
ok("workflow: a committed repo copy records its save time", "python3 tracker_store.py mark" in Y)
ok("workflow: the repo copy is held back only when THIS run's save succeeded and it is not due",
   '[ "$TSAVE" = "success" ] && [ "$(python3 tracker_store.py due)" = "0" ]' in Y and "TSAVE: ${{ steps.tsave.outcome }}" in Y)
print(f"\n{len(OK)} passed, {len(BAD)} failed")
sys.exit(1 if BAD else 0)
