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


PUBLIC_URL = "https://github.com/{repo}/releases/download/" + TAG + "/{name}"
_SAVED_AT = None     # unix time of the copy this process reads (release stamp, or the repo copy's), set by fresh()


def _download(td):
    """Fetch stamp.txt and state.enc of the release into td. gh first (token); the repo is public, so a plain HTTPS
    download of the release assets is the fallback for jobs that carry no GH_TOKEN. Stamp FIRST: a save landing in
    between can only make the state newer than its stamp, never older. Returns True when both arrived."""
    r = _gh("release", "download", TAG, "-p", "stamp.txt", "-D", td, "--clobber", check=False)
    if r.returncode == 0:
        r = _gh("release", "download", TAG, "-p", "state.enc", "-D", td, "--clobber", check=False)
        if r.returncode == 0:
            return True
    if os.environ.get("GITHUB_ACTIONS") != "true":
        return False          # tests and local runs never reach the network
    import urllib.request
    repo = os.environ.get("GITHUB_REPOSITORY", "faros4life/sharp-monitor")
    try:
        for name in ("stamp.txt", "state.enc"):
            with urllib.request.urlopen(PUBLIC_URL.format(repo=repo, name=name), timeout=60) as resp, \
                    open(os.path.join(td, name), "wb") as fh:
                shutil.copyfileobj(resp, fh)
        return True
    except Exception:
        return False


WHY = ""          # why the last restore() kept or replaced the checkout's copy
HOLD_MIN = float(os.environ.get("TRACKER_HOLD_MIN", "") or "45")


def _why(w):
    global WHY
    WHY = w


def restore():
    global _SAVED_AT
    gt = git_time()
    _SAVED_AT = gt or None
    with tempfile.TemporaryDirectory() as td:
        if not _download(td):
            _why("unreachable")
            print("tracker state: no stored copy yet - the repo copy is used")
            return "repo"
        try:
            rt = int(open(os.path.join(td, "stamp.txt")).read().strip())
        except Exception:
            _why("no stamp")
            print("tracker state: stored copy has no readable stamp - the repo copy is used")
            return "repo"
        if rt <= gt:
            _why("repo newest")
            print(f"tracker state: the repo copy is the newest (stored copy {round((gt - rt) / 60)} min older)")
            return "repo"
        if not readable(os.path.join(td, "state.enc")):
            _why("unreadable")
            print("tracker state: stored copy does not decrypt - the repo copy is used (fail safe)")
            return "repo"
        os.makedirs(os.path.dirname(STATE), exist_ok=True)
        shutil.copyfile(os.path.join(td, "state.enc"), STATE)
        _SAVED_AT = rt
        _why("stored")
        print(f"tracker state: newest copy from permanent storage ({round((rt - gt) / 60)} min newer than the repo's)")
        return "stored"


_FRESH = None


def fresh():
    """EVERY reader of the tracker goes through here (Dec 8, Peter: "speed it up" - readers off the repo copy, so the
    30-minute repo commit can stop). Inside GitHub Actions, once per process, tracker/state.enc on disk is replaced by
    the newest copy in the "tracker-state" release when that copy is newer than the repo's and decrypts; otherwise
    the repo copy stays (fail safe: never worse than today). Returns the path to open.
    Off: outside Actions (tests, local), and where TRACKER_FETCH=0 - the bets-board job, which WRITES the tracker
    and restores it itself (a fetch there could put an older copy over the state it just built)."""
    global _FRESH
    if _FRESH is None:
        _FRESH = "local"
        if os.environ.get("GITHUB_ACTIONS") == "true" and os.environ.get("TRACKER_FETCH", "1") != "0":
            try:
                _FRESH = restore()
            except Exception as ex:
                print(f"tracker state: newest-copy fetch failed ({type(ex).__name__}) - the repo copy is used")
                _FRESH = "repo"
    return STATE


def load():
    """The decrypted tracker state from the newest copy - what every reader should call."""
    import tracker_build as tb
    return tb.dec(json.load(open(fresh())))


def saved_at():
    """When the copy being read was saved (aware UTC datetime), or None when unknown."""
    from datetime import datetime, timezone
    t = _SAVED_AT or git_time()
    return datetime.fromtimestamp(t, timezone.utc) if t else None


UPLOAD_TRIES, UPLOAD_WAIT_S = 3, 5


def _upload(path):
    """Jan 2: `release upload --clobber` DELETES the old asset before uploading, so one HTTP 500 (Jan 1 15:58Z) left no
    state-slot-31 at all: the 1530 restore point was lost and the off-site restore test failed for the next 24 hours.
    A retry re-creates the asset; only a repeated failure is raised."""
    for i in range(UPLOAD_TRIES):
        try:
            return _gh("release", "upload", TAG, path, "--clobber")
        except RuntimeError as ex:
            if i == UPLOAD_TRIES - 1:
                raise
            print(f"tracker state: upload of {os.path.basename(path)} failed, retrying ({str(ex)[:80]})")
            time.sleep(UPLOAD_WAIT_S * (i + 1))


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
        _upload(st)                                                    # the state first ...
        _upload(slot)
        _upload(os.path.join(td, "stamp.txt"))                         # ... its stamp last
    print(f"tracker state: saved to permanent storage (slot {(now // 1800) % 48:02d})")
    return True


def restore_or_hold(now=None):
    """The tracker-WRITING job's start (bets-board). Dec 8 (Peter: stop the 30-minute repo commit): the repo copy now
    goes stale, so building from it when the newest copy cannot be read would SAVE AN OLD TRACKER OVER THE NEWER ONE
    and lose every row added since. So: newest copy restored -> 0, build. Repo copy genuinely the newest, or no older
    than HOLD_MIN minutes (always true before the cutover) -> 0, build. Otherwise -> 3: HOLD - this run builds and
    saves nothing, the stored copy is left as it was, and the next run tries again."""
    r = restore()
    if r == "stored" or WHY == "repo newest":
        return 0
    age = (int(now or time.time()) - git_time()) / 60
    if age <= HOLD_MIN:
        return 0
    print(f"tracker state: HOLD - the newest copy could not be read ({WHY}) and the repo copy is {round(age)} min old; "
          f"this run builds and saves no tracker, so an old copy never replaces the newer one")
    return 3


def due(now=None):
    return (int(now or time.time()) - git_time("origin/main")) >= EVERY_MIN * 60


if __name__ == "__main__":
    cmd = sys.argv[1] if len(sys.argv) > 1 else ""
    if cmd == "restore":
        restore()
    elif cmd == "restore-or-hold":
        sys.exit(restore_or_hold())
    elif cmd == "save":
        save()
    elif cmd == "due":
        print("1" if due() else "0")
    elif cmd == "mark":
        mark()
    else:
        print("usage: tracker_store.py restore | save | due")
        sys.exit(2)
