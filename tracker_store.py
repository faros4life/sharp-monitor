"""The encrypted tracker state outside git history (Dec 7, Peter: "DO IT EVERY HOUR SO THAT IF IT FAILS WE DONT LOSE
THAT MUCH MAYBE EVERY 30 MINUTES", "BE EFFICIENT AND SMART WITHOUT MAKING US LOSE ANY EDGE").

WHY: tracker/state.enc (~25 MB, AES-encrypted, so git cannot compress one version against the next) was committed by
the bets-board job ~385 times a day - about 8 GB a day of repo growth, and the repo is at its size quota.

NOW:
  every run   the newest state is saved to the release "tracker-state" of this repo (overwritten - no history growth),
              with stamp.txt (the save time) and a 30-minute restore slot (48 slots = the last 24 hours, overwritten in a
              ring), so a failed run loses at most that run;
  every run   the tracker step starts from the NEWEST copy: the release's if it is newer than the repo's and decrypts;
  30 minutes  the state is committed to the repo at most every TRACKER_GIT_EVERY_MIN minutes (default 30), so every
              report that reads tracker/state.enc from the repo is never more than 30 minutes behind.

The file is the same ciphertext the repo already holds publicly; no new secret. Counts only in the logs.

  python tracker_store.py restore     before tracker_build.py
  python tracker_store.py save        after the tracker steps
  python tracker_store.py due         prints 1 when the repo copy is due (>= TRACKER_GIT_EVERY_MIN old), else 0
  python tracker_store.py mark        records the repo copy's save time (tracker/state.stamp) when it is committed"""
import json
import os
import shutil
import subprocess
import sys
import tempfile
import time

STATE = "tracker/state.enc"
STAMP = "tracker/state.stamp"   # when the REPO copy was saved: git history cannot say (the workflow checkout is shallow)
TAG = "tracker-state"
EVERY_MIN = float(os.environ.get("TRACKER_GIT_EVERY_MIN", "") or "30")


def _gh(*args, check=True):
    r = subprocess.run(["gh", *args, "-R", os.environ.get("GITHUB_REPOSITORY", "faros4life/sharp-monitor")],
                       capture_output=True, text=True)
    if check and r.returncode != 0:
        raise RuntimeError(f"gh {' '.join(args[:2])} failed ({r.returncode}): {(r.stderr or '').strip()[:160]}")
    return r


def git_time(ref=None):
    """When the repo copy of the state was saved (tracker/state.stamp, on disk or on `ref`), 0 if never recorded.
    NOT the commit time: in the workflow's shallow checkout `git log -- path` answers the newest commit of anything."""
    try:
        if ref:
            r = subprocess.run(["git", "show", f"{ref}:{STAMP}"], capture_output=True, text=True)
            return int((r.stdout or "0").strip() or 0) if r.returncode == 0 else 0
        return int(open(STAMP).read().strip() or 0)
    except (OSError, ValueError):
        return 0


def mark(now=None):
    """The repo copy is being committed now: record when, beside it."""
    os.makedirs(os.path.dirname(STAMP), exist_ok=True)
    open(STAMP, "w").write(str(int(now or time.time())))


def readable(path):
    """True when the file decrypts to a tracker state (a dict with bets) - never copy a broken file over a good one."""
    try:
        import tracker_build as tb
        d = tb.dec(json.load(open(path)))
        return isinstance(d, dict) and isinstance(d.get("bets"), dict)
    except Exception:
        return False


def restore():
    gt = git_time()
    with tempfile.TemporaryDirectory() as td:
        r = _gh("release", "download", TAG, "-p", "state.enc", "-p", "stamp.txt", "-D", td, "--clobber", check=False)
        if r.returncode != 0:
            print("tracker state: no stored copy yet - the repo copy is used")
            return "repo"
        try:
            rt = int(open(os.path.join(td, "stamp.txt")).read().strip())
        except Exception:
            print("tracker state: stored copy has no readable stamp - the repo copy is used")
            return "repo"
        if rt <= gt:
            print(f"tracker state: the repo copy is the newest (stored copy {round((gt - rt) / 60)} min older)")
            return "repo"
        if not readable(os.path.join(td, "state.enc")):
            print("tracker state: stored copy does not decrypt - the repo copy is used (fail safe)")
            return "repo"
        os.makedirs(os.path.dirname(STATE), exist_ok=True)
        shutil.copyfile(os.path.join(td, "state.enc"), STATE)
        print(f"tracker state: newest copy from permanent storage ({round((rt - gt) / 60)} min newer than the repo's)")
        return "stored"


def save(now=None):
    if not os.path.exists(STATE) or not readable(STATE):
        print("tracker state: nothing readable to save - stored copy left as it was")
        return False
    now = int(now or time.time())
    if _gh("release", "view", TAG, check=False).returncode != 0:
        _gh("release", "create", TAG, "--title", "tracker state (encrypted)", "--latest=false",
            "--notes", "The bets-board tracker state, encrypted as in the repo. Written every run by tracker_store.py; "
                       "state-slot-NN.enc are 30-minute restore points for the last 24 hours. Do not delete.")
    with tempfile.TemporaryDirectory() as td:
        st = os.path.join(td, "state.enc")
        shutil.copyfile(STATE, st)
        slot = os.path.join(td, f"state-slot-{(now // 1800) % 48:02d}.enc")
        shutil.copyfile(STATE, slot)
        open(os.path.join(td, "stamp.txt"), "w").write(str(now))
        _gh("release", "upload", TAG, st, "--clobber")                 # the state first ...
        _gh("release", "upload", TAG, slot, "--clobber")
        _gh("release", "upload", TAG, os.path.join(td, "stamp.txt"), "--clobber")   # ... its stamp last
    print(f"tracker state: saved to permanent storage (slot {(now // 1800) % 48:02d})")
    return True


def due(now=None):
    return (int(now or time.time()) - git_time("origin/main")) >= EVERY_MIN * 60


if __name__ == "__main__":
    cmd = sys.argv[1] if len(sys.argv) > 1 else ""
    if cmd == "restore":
        restore()
    elif cmd == "save":
        save()
    elif cmd == "due":
        print("1" if due() else "0")
    elif cmd == "mark":
        mark()
    else:
        print("usage: tracker_store.py restore | save | due")
        sys.exit(2)
