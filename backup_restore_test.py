"""Read-only restoration test of every permanent backup (Dec 7, Peter: "Verify every backup using checksums and
perform an actual restoration test"). Changes nothing: downloads into a temp directory, checks, prints COUNTS only.

  tracker   every asset of the release "tracker-state": sha256 against GitHub's own recorded digest, decrypts with the
            tracker key, counts bets; the newest stored copy is compared with the repo copy (same or newer, never fewer
            bets) and its age is reported.
  history   every part in the frstore manifest: the PRIMARY copy's sha256 against the manifest, then the independent
            BACKUP copy decrypted and checked against the same sha256, then unpacked and every file opened.
  odds      the same for the minute-by-minute odds (minstore).
Exit 1 if anything fails."""
import gzip
import hashlib
import json
import os
import subprocess
import sys
import tarfile
import tempfile
import time

import frstore as fs
import minstore as ms
import tracker_build as tb

FAIL = []


def sha(p):
    h = hashlib.sha256()
    with open(p, "rb") as f:
        for b in iter(lambda: f.read(2**20), b""):
            h.update(b)
    return h.hexdigest()


def check(name, ok, detail=""):
    print(("PASS " if ok else "FAIL ") + name + (f" - {detail}" if detail else ""), flush=True)
    if not ok:
        FAIL.append(name)


def tracker(td):
    rel = json.loads(subprocess.run(["gh", "api", "repos/faros4life/sharp-monitor/releases/tags/tracker-state"],
                                    capture_output=True, text=True, check=True).stdout)
    assets = {a["name"]: a for a in rel["assets"]}
    encs = sorted(n for n in assets if n.endswith(".enc"))
    r = subprocess.run(["gh", "release", "download", "tracker-state", "-D", td, "--clobber", "-R",
                        "faros4life/sharp-monitor"], capture_output=True, text=True)
    check("tracker: every stored copy downloads", r.returncode == 0, f"{len(encs)} copies")
    good, counts = 0, {}
    for n in encs:
        p = os.path.join(td, n)
        dg = str(assets[n].get("digest") or "")
        ok_sha = dg.startswith("sha256:") and sha(p) == dg.split(":", 1)[1]
        try:
            d = tb.dec(json.load(open(p)))
            nb = len(d.get("bets") or {})
            ok_dec = isinstance(d.get("bets"), dict) and nb > 0
        except Exception:
            nb, ok_dec = 0, False
        counts[n] = nb
        good += int(ok_sha and ok_dec)
        if not (ok_sha and ok_dec):
            check(f"tracker: {n}", False, f"checksum {'ok' if ok_sha else 'MISMATCH'}, decrypt {'ok' if ok_dec else 'FAILED'}")
    check("tracker: every copy matches GitHub's sha256 and decrypts to a tracker", good == len(encs),
          f"{good} of {len(encs)}")
    try:
        repo = len(tb.dec(json.load(open("tracker/state.enc"))).get("bets") or {})
    except Exception:
        repo = -1
    newest = counts.get("state.enc", 0)
    age = (time.time() - int(open(os.path.join(td, "stamp.txt")).read().strip())) / 60
    check("tracker: the newest stored copy holds at least every bet the repo copy holds", newest >= repo >= 0,
          f"stored {newest} bets, repo {repo} bets")
    check("tracker: the newest stored copy is fresh (under 35 min old)", age < 35, f"{age:.0f} min old")
    slots = sorted(n for n in encs if n.startswith("state-slot-"))
    print(f"  tracker restore points: {len(slots)} 30-minute slots, bets {min(counts[n] for n in slots) if slots else 0}"
          f"..{max(counts[n] for n in slots) if slots else 0}")


def parts(label, primary, backup, manifest, td, member_check):
    names = [p["name"] for p in manifest["parts"]]
    okp = okb = files = bad = 0
    for p in manifest["parts"]:
        n = p["name"]
        a = fs._gh(primary[0], "release", "download", primary[1], "-p", n, "-D", td, "--clobber", check=False)
        pa = os.path.join(td, n)
        okp += int(a.returncode == 0 and sha(pa) == p["sha256"])
        b = fs._gh(backup[0], "release", "download", backup[1], "-p", n + ".enc", "-D", td, "--clobber", check=False)
        if b.returncode == 0:
            fs.decrypt_file(os.path.join(td, n + ".enc"), pa + ".b")
            okb += int(sha(pa + ".b") == p["sha256"])
            os.remove(os.path.join(td, n + ".enc"))
        with tarfile.open(pa) as tf:
            for mem in tf.getmembers():
                if mem.isfile():
                    files += 1
                    bad += int(not member_check(mem.name, tf.extractfile(mem).read()))
        for x in (pa, pa + ".b"):
            if os.path.exists(x):
                os.remove(x)
    check(f"{label}: every PRIMARY part matches its manifest sha256", okp == len(names), f"{okp} of {len(names)}")
    check(f"{label}: every independent BACKUP part decrypts to the same sha256", okb == len(names), f"{okb} of {len(names)}")
    check(f"{label}: every restored file opens", bad == 0, f"{files} files, {bad} unreadable")


def opens(name, b):
    """A restored file opens: gzip data decompresses, and anything named .json parses."""
    try:
        if b[:2] == b"\x1f\x8b":
            b = gzip.decompress(b)
            name = name[:-3] if name.endswith(".gz") else name
        if name.endswith(".json"):
            json.loads(b)
        return len(b) > 0
    except Exception:
        return False


if __name__ == "__main__":
    with tempfile.TemporaryDirectory() as td:
        tracker(td)
        m, src = fs.load_manifest()
        check("history: manifest readable", bool(m["parts"]), f"{len(m['parts'])} parts, {len(m['files'])} files, from {src}")
        parts("history", fs.PRIMARY, fs.BACKUP, m, td, opens)
        mm, src2 = ms._manifest()
        check("odds: manifest readable", bool(mm["parts"]), f"{len(mm['parts'])} parts, {len(mm['artifacts'])} artifacts, from {src2}")
        parts("odds", ms.PRIMARY, ms.BACKUP, mm, td, opens)
    print(f"\nRESTORE TEST: {'ALL PASSED' if not FAIL else str(len(FAIL)) + ' FAILED: ' + '; '.join(FAIL)}")
    sys.exit(1 if FAIL else 0)
