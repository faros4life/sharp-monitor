"""Permanent storage for the fair-replay history (Dec 7, Peter: "Establish permanent storage with a separate backup. Do
not rely on temporary GitHub artifacts. Make the download resumable" and "save every hour so data is not lost").

WHY: the history lived only in GitHub's Actions cache. A repo gets 10 GB of cache and GitHub deletes the least
recently used entry once it is over; the shared history cache alone is ~7.6 GB, so the idle replay cache was deleted
between Dec 5 and Dec 6. Releases do not expire and are not part of that 10 GB.

WHERE:
  primary  release "fr-history" in the PRIVATE repo faros4life/novig-runner (REGISTRY_TOKEN), plain tar parts.
  backup   release "fr-history-backup" in faros4life/sharp-monitor (the workflow's own token), every part AES-256-GCM
           encrypted with a key derived from TRACKER_PASSPHRASE - a separate repo, so losing one copy loses nothing.
  manifest manifest.json (primary) / manifest.json.enc (backup): every part with its sha256, and every stored file name.

HOW:
  save        every cache file not yet in the manifest, older than 2 minutes (a download may still be writing it) and
              readable to the last byte (a run killed mid-write leaves a broken file: it is DELETED so it downloads
              again) goes into new tar parts of at most PART_MAX bytes, uploaded to both releases; the manifest goes last.
  checkpoint  save, from inside a running download (fair_replay calls it every CHECKPOINT_MIN minutes).
  restore     --mode list: write the stored names to a list file (HCACHE_REMOTE_LIST) so a download run skips them and
              needs no data at all; --mode full: download every part (primary, else the backup), check its sha256 and
              unpack it - for compute and backtest runs.
  verify      counts only: per league, finished games in the period vs games with every book stored, and the original
              Dec 5 sample (newest 300 finished games per league) rebuilt from the fixtures and checked game by game.

Logs print COUNTS only - no tokens, no prices."""
import gzip
import hashlib
import json
import os
import struct
import subprocess
import sys
import tarfile
import tempfile
import time
from datetime import datetime, timedelta, timezone

DIR = os.environ.get("HCACHE_DIR", "") or "frcache"
PRIMARY = ("faros4life/novig-runner", "fr-history")
BACKUP = ("faros4life/sharp-monitor", "fr-history-backup")
PART_MAX = int(os.environ.get("FRSTORE_PART_MAX", "") or str(1800 * 2**20))   # release assets cap at 2 GiB
SETTLE_S = 120
CHECKPOINT_MIN = float(os.environ.get("FRSTORE_CHECKPOINT_MIN", "") or "30")
MAGIC = b"FRB1"
CHUNK = 16 * 2**20


def _tok(repo):
    """The token for a repo, never printed: REGISTRY_TOKEN for the private repo, the workflow token for this one."""
    return os.environ.get("REGISTRY_TOKEN" if repo == PRIMARY[0] else "GH_TOKEN", "")


def _gh(repo, *args, check=True):
    env = dict(os.environ, GH_TOKEN=_tok(repo))
    r = subprocess.run(["gh", *args, "-R", repo], env=env, capture_output=True, text=True)
    if check and r.returncode != 0:
        # the error text can carry a URL but never a token; keep it short anyway
        raise RuntimeError(f"gh {args[0]} {args[1] if len(args) > 1 else ''} failed ({r.returncode}): "
                           f"{(r.stderr or '').strip()[:160]}")
    return r


def _ensure_release(repo, tag, title):
    if _gh(repo, "release", "view", tag, check=False).returncode == 0:
        return
    _gh(repo, "release", "create", tag, "--title", title, "--latest=false",
        "--notes", "Fair-replay odds history (research data). Written by fair-replay.yml through frstore.py. "
                   "Do not delete: this is the permanent copy.")


# ---------------------------------------------------------------- encryption for the backup copy
def _key(salt):
    from cryptography.hazmat.primitives.kdf.scrypt import Scrypt
    pw = os.environ.get("TRACKER_PASSPHRASE", "")
    if not pw:
        raise RuntimeError("TRACKER_PASSPHRASE missing - the backup copy cannot be encrypted")
    return Scrypt(salt=salt, length=32, n=2**15, r=8, p=1).derive(pw.encode())


def encrypt_file(src, dst):
    """Chunked AES-256-GCM. Each chunk's nonce is the file's random prefix + the chunk number, and its AAD carries the
    number and a last-chunk flag, so chunks cannot be reordered, dropped or truncated without the decrypt failing."""
    from cryptography.hazmat.primitives.ciphers.aead import AESGCM
    salt, pre = os.urandom(16), os.urandom(4)
    a = AESGCM(_key(salt))
    size = os.path.getsize(src)
    n_chunks = max(1, -(-size // CHUNK))
    with open(src, "rb") as fi, open(dst, "wb") as fo:
        fo.write(MAGIC + salt + pre)
        for i in range(n_chunks):
            pt = fi.read(CHUNK)
            last = i == n_chunks - 1
            ct = a.encrypt(pre + struct.pack(">Q", i), pt, struct.pack(">Q?", i, last))
            fo.write(struct.pack(">I", len(ct)) + ct)


def decrypt_file(src, dst):
    from cryptography.hazmat.primitives.ciphers.aead import AESGCM
    with open(src, "rb") as fi, open(dst, "wb") as fo:
        if fi.read(4) != MAGIC:
            raise ValueError("not a frstore backup file")
        salt, pre = fi.read(16), fi.read(4)
        a = AESGCM(_key(salt))
        i, done = 0, False
        while True:
            h = fi.read(4)
            if not h:
                break
            ct = fi.read(struct.unpack(">I", h)[0])
            nxt = fi.peek(1)[:1] if hasattr(fi, "peek") else b""
            last = not nxt
            fo.write(a.decrypt(pre + struct.pack(">Q", i), ct, struct.pack(">Q?", i, last)))
            done = last
            i += 1
        if not done:
            raise ValueError("backup file truncated")


# ---------------------------------------------------------------- manifest
def _empty_manifest():
    return {"version": 1, "parts": [], "files": {}, "paid_empty": []}


def load_manifest(allow_backup=True):
    """(manifest, source). An absent manifest on BOTH copies is a first run (empty); an unreadable one raises - a save
    must never start a fresh manifest over a copy it merely failed to read."""
    with tempfile.TemporaryDirectory() as td:
        r = _gh(PRIMARY[0], "release", "download", PRIMARY[1], "-p", "manifest.json", "-D", td, check=False)
        if r.returncode == 0:
            return json.load(open(os.path.join(td, "manifest.json"))), "primary"
        prim_missing = "not found" in (r.stderr or "").lower() or "no assets" in (r.stderr or "").lower()
        if allow_backup:
            b = _gh(BACKUP[0], "release", "download", BACKUP[1], "-p", "manifest.json.enc", "-D", td, check=False)
            if b.returncode == 0:
                decrypt_file(os.path.join(td, "manifest.json.enc"), os.path.join(td, "m.json"))
                return json.load(open(os.path.join(td, "m.json"))), "backup"
            if prim_missing and ("not found" in (b.stderr or "").lower() or "no assets" in (b.stderr or "").lower()):
                return _empty_manifest(), "new"
        elif prim_missing:
            return _empty_manifest(), "new"
    raise RuntimeError("manifest unreadable on both copies - refusing to continue (fail closed)")


def _put_manifest(m):
    with tempfile.TemporaryDirectory() as td:
        p = os.path.join(td, "manifest.json")
        json.dump(m, open(p, "w"), separators=(",", ":"))
        _gh(PRIMARY[0], "release", "upload", PRIMARY[1], p, "--clobber")
        encrypt_file(p, p + ".enc")
        _gh(BACKUP[0], "release", "upload", BACKUP[1], p + ".enc", "--clobber")


def _sha(p):
    h = hashlib.sha256()
    with open(p, "rb") as f:
        for b in iter(lambda: f.read(2**20), b""):
            h.update(b)
    return h.hexdigest()


# ---------------------------------------------------------------- save / checkpoint
def _readable(p):
    """(ok, paid_empty). The whole gzip stream must decode and parse - a file cut off mid-write fails here."""
    try:
        with gzip.open(p, "rt") as fh:
            d = json.load(fh)
        return True, isinstance(d, dict) and d.get("_empty_by") == "paid"
    except Exception:
        return False, False


def save(tag="end"):
    """Upload every finished cache file not yet stored. Returns counts. Raises on an upload failure (the workflow
    step fails, so the chain stops rather than downloading data it cannot keep)."""
    if not os.path.isdir(DIR):
        print(f"frstore save ({tag}): no cache dir - nothing to save")
        return {"files": 0}
    m, src = load_manifest()
    stored = m["files"]
    now = time.time()
    new, broken, young, pe = [], 0, 0, set(m.get("paid_empty") or [])
    for n in sorted(os.listdir(DIR)):
        p = os.path.join(DIR, n)
        if not n.endswith(".json.gz") or not os.path.isfile(p):
            continue
        if n in stored and int(os.path.getmtime(p)) <= int((m.get("mtime") or {}).get(n, 0)):
            continue                     # stored, and unchanged since (a re-fetched file has a newer mtime)
        # only a CHECKPOINT runs beside a live download; at the end of a run nothing is writing any more, so a young
        # file is a finished one (a broken one still fails _readable below and is removed)
        if tag == "checkpoint" and now - os.path.getmtime(p) < SETTLE_S:
            young += 1                   # may still be being written: the next save takes it
            continue
        ok, paid_empty = _readable(p)
        if not ok:
            os.remove(p)                 # broken (cut off mid-write): gone, so the download fetches it again
            broken += 1
            continue
        new.append((n, os.path.getsize(p), paid_empty))
    if not new:
        print(f"frstore save ({tag}): nothing new (stored {len(stored)} files; settling {young}; broken removed {broken})")
        return {"files": 0, "broken": broken}
    _ensure_release(*PRIMARY, "fair-replay history (primary)")
    _ensure_release(*BACKUP, "fair-replay history (encrypted backup)")
    run = os.environ.get("GITHUB_RUN_ID", "local")
    groups, cur, size = [], [], 0
    for n, sz, peb in new:
        if cur and size + sz > PART_MAX:
            groups.append(cur)
            cur, size = [], 0
        cur.append((n, peb))
        size += sz
    if cur:
        groups.append(cur)
    with tempfile.TemporaryDirectory() as td:
        for gi, g in enumerate(groups):
            # the sequence number makes every name unique - two saves in one second once overwrote a part
            name = f"part-{len(m['parts']):05d}-{run}-{datetime.now(timezone.utc):%Y%m%dT%H%M%S}.tar"
            if any(p_["name"] == name for p_ in m["parts"]):
                raise RuntimeError("part name collision - refusing to overwrite a stored part")
            tp = os.path.join(td, name)
            with tarfile.open(tp, "w") as tf:        # the files are gzip already: no second compression
                for n, _ in g:
                    tf.add(os.path.join(DIR, n), arcname=n)
            sha, nbytes = _sha(tp), os.path.getsize(tp)
            _gh(PRIMARY[0], "release", "upload", PRIMARY[1], tp, "--clobber")
            encrypt_file(tp, tp + ".enc")
            _gh(BACKUP[0], "release", "upload", BACKUP[1], tp + ".enc", "--clobber")
            os.remove(tp)
            os.remove(tp + ".enc")
            m["parts"].append({"name": name, "sha256": sha, "bytes": nbytes, "files": len(g),
                               "utc": datetime.now(timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ")})
            for n, peb in g:
                m["files"][n] = name
                m.setdefault("mtime", {})[n] = int(os.path.getmtime(os.path.join(DIR, n)))
                if peb:
                    pe.add(n)
                else:
                    pe.discard(n)
            m["paid_empty"] = sorted(pe)
            _put_manifest(m)                         # after EVERY part, so a kill between parts loses nothing stored
    games = len({n.split("__")[0] for n in m["files"]})
    print(f"frstore save ({tag}): {len(new)} new files in {len(groups)} part(s) -> primary + encrypted backup; "
          f"stored now {len(m['files'])} files, {games} games, {len(m['parts'])} parts; settling {young}; "
          f"broken removed {broken}; manifest read from {src}")
    return {"files": len(new), "parts": len(groups), "broken": broken}


_LAST = {"t": time.time()}


def checkpoint_due():
    return (time.time() - _LAST["t"]) / 60.0 >= CHECKPOINT_MIN


def checkpoint():
    """Called from inside a running download. Never raises: a failed checkpoint is retried at the next one and the
    end-of-run save (which does fail the step) still runs."""
    _LAST["t"] = time.time()
    try:
        return save("checkpoint")
    except Exception as ex:
        print(f"frstore checkpoint failed ({type(ex).__name__}) - retried at the next checkpoint and at the end")
        return None


# ---------------------------------------------------------------- restore
def restore(mode="list", list_path=None):
    m, src = load_manifest()
    os.makedirs(DIR, exist_ok=True)
    have = sorted(n for n in m["files"] if n not in set(m.get("paid_empty") or []))
    if mode == "list":
        list_path = list_path or os.path.join(tempfile.gettempdir(), "frstore_have.txt")
        with open(list_path, "w") as fh:
            fh.write("\n".join(have))
        print(f"frstore restore (list): {len(have)} stored files, "
              f"{len({n.split('__')[0] for n in have})} games, from {src}")
        return list_path
    got = bad = 0
    with tempfile.TemporaryDirectory() as td:
        for part in m["parts"]:
            n = part["name"]
            ok = _gh(PRIMARY[0], "release", "download", PRIMARY[1], "-p", n, "-D", td, "--clobber",
                     check=False).returncode == 0 and _sha(os.path.join(td, n)) == part["sha256"]
            if not ok:
                if _gh(BACKUP[0], "release", "download", BACKUP[1], "-p", n + ".enc", "-D", td, "--clobber",
                       check=False).returncode != 0:
                    bad += 1
                    continue
                decrypt_file(os.path.join(td, n + ".enc"), os.path.join(td, n))
                os.remove(os.path.join(td, n + ".enc"))
                if _sha(os.path.join(td, n)) != part["sha256"]:
                    bad += 1
                    continue
            with tarfile.open(os.path.join(td, n)) as tf:   # mtimes kept, so a restored file is not re-saved
                for mem in tf.getmembers():
                    # only plain files with plain names, written into the cache dir
                    if mem.isfile() and "/" not in mem.name and not mem.name.startswith(".") \
                            and m["files"].get(mem.name) == n:
                        tf.extract(mem, DIR, filter="data")
            os.remove(os.path.join(td, n))
            got += 1
    print(f"frstore restore (full): {got} of {len(m['parts'])} parts unpacked ({bad} unreadable on both copies), "
          f"{len(os.listdir(DIR))} files in {DIR}, manifest from {src}")
    if bad:
        raise RuntimeError(f"{bad} part(s) unreadable on both copies")
    return DIR


# ---------------------------------------------------------------- verify (counts only)
def verify(original_utc="2026-12-05T01:04:43Z", per=300):
    sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
    import fair_replay as fr
    import hist_cache as hc
    m, src = load_manifest()
    stored = set(n for n in m["files"] if n not in set(m.get("paid_empty") or []))
    books = ["pinnacle"] + list(fr.VENUES)
    full = lambda fid: all(f"{fid}__{b}.json.gz" in stored for b in books)
    fx = fr.fixtures()
    now = datetime.now(timezone.utc)
    import clv_ledger as cl
    period = [(cl.tp(f["start"]), fid, f) for fid, f in fx.items()
              if f.get("lg") in fr.LEAGUES and cl.tp(f.get("start")) and fr.FROM <= cl.tp(f["start"]) <= now - hc.FINAL_AFTER]
    scope = "every game"
    if os.environ.get("REPLAY_ONLY", "") == "bm1board":   # the same target set the download uses
        keep = fr.bm1_board_fids(fx)
        period = [x for x in period if x[1] in keep]
        scope = "BM1 board games only (Bets Board money in a BM1 market)"
    print(f"frstore verify ({scope}): manifest from {src}; {len(stored)} files stored; books per game {len(books)}")
    for lg in fr.LEAGUES:
        g = [x for x in period if x[2].get("lg") == lg]
        print(f"  {lg:6s} period games {len(g):5d}  all books stored {sum(1 for x in g if full(x[1])):5d}  "
              f"some books {sum(1 for x in g if not full(x[1]) and any(f'{x[1]}__{b}.json.gz' in stored for b in books)):4d}")
    cut = datetime.fromisoformat(original_utc.replace("Z", "+00:00")) - hc.FINAL_AFTER
    orig = []
    for lg in fr.LEAGUES:
        orig += sorted((x for x in period if x[2].get("lg") == lg and x[0] <= cut), key=lambda x: x[0], reverse=True)[:per]
    ok = sum(1 for x in orig if full(x[1]))
    print(f"  ORIGINAL SAMPLE (newest {per} per league as of {original_utc}, rebuilt from the fixtures"
          f"{', its games in this scope' if scope != 'every game' else ''}): "
          f"{ok} of {len(orig)} games stored with every book "
          f"({', '.join(f'{lg} {sum(1 for x in orig if x[2].get(chr(108) + chr(103)) == lg and full(x[1]))}/{sum(1 for x in orig if x[2].get(chr(108) + chr(103)) == lg)}' for lg in fr.LEAGUES)})")
    return ok, len(orig)


if __name__ == "__main__":
    cmd = sys.argv[1] if len(sys.argv) > 1 else ""
    if cmd == "save":
        save("end")
    elif cmd == "restore":
        mode = sys.argv[sys.argv.index("--mode") + 1] if "--mode" in sys.argv else "list"
        p = restore(mode)
        if mode == "list" and os.environ.get("GITHUB_ENV"):
            with open(os.environ["GITHUB_ENV"], "a") as fh:
                fh.write(f"HCACHE_REMOTE_LIST={p}\n")
    elif cmd == "verify":
        verify()
    else:
        print("usage: frstore.py save | restore --mode list|full | verify")
        sys.exit(2)
