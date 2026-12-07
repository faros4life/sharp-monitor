"""Permanent storage for the minute-by-minute odds the live monitors already collect (Dec 7, Peter: "Yes. We want to be
smart and efficient").

The sharp monitor and the BM1 watcher write every odds response they pay for to odds_minutes/ (sharp_monitor.
archive_snapshot) and upload it as a 90-day run artifact - temporary storage. Once a day this job copies every such
artifact not yet stored into ONE tar part, kept like the history (frstore.py): plain on a release of the private
novig-runner repo, AES-256-GCM encrypted on a release of this repo, with a manifest of every artifact stored. About
15 MB a day, so a single part per day; a missed day is simply picked up by the next run (artifacts live 90 days).

  python minstore.py save                 copy every new odds artifact into permanent storage
  python minstore.py restore <dir>        unpack everything stored into <dir> (for a test)

Counts only in the logs. Nothing here touches betting."""
import io
import json
import os
import subprocess
import sys
import tarfile
import tempfile
import zipfile
from datetime import datetime, timezone

import frstore as fs

REPO = os.environ.get("GITHUB_REPOSITORY", "") or "faros4life/sharp-monitor"
PRIMARY = ("faros4life/novig-runner", "odds-minutes")
BACKUP = ("faros4life/sharp-monitor", "odds-minutes-backup")
PREFIXES = ("odds-", "bm1-odds-")
MAX_PER_RUN = int(os.environ.get("MINSTORE_MAX", "") or "3000")


def _api(path):
    r = subprocess.run(["gh", "api", path], env=dict(os.environ, GH_TOKEN=os.environ.get("GH_TOKEN", "")),
                       capture_output=True)
    if r.returncode != 0:
        raise RuntimeError(f"gh api failed ({r.returncode}): {(r.stderr or b'').decode()[:160]}")
    return r.stdout


def artifacts():
    """Every unexpired odds artifact of this repo, oldest first."""
    out, page = [], 1
    while True:
        d = json.loads(_api(f"repos/{REPO}/actions/artifacts?per_page=100&page={page}"))
        a = d.get("artifacts") or []
        out += [x for x in a if str(x.get("name", "")).startswith(PREFIXES) and not x.get("expired")]
        if len(a) < 100:
            break
        page += 1
    return sorted(out, key=lambda x: x.get("created_at") or "")


def _manifest():
    """(manifest, source) from the primary, else the backup; absent on both = first run; unreadable = refuse."""
    with tempfile.TemporaryDirectory() as td:
        r = fs._gh(PRIMARY[0], "release", "download", PRIMARY[1], "-p", "manifest.json", "-D", td, check=False)
        if r.returncode == 0:
            return json.load(open(os.path.join(td, "manifest.json"))), "primary"
        b = fs._gh(BACKUP[0], "release", "download", BACKUP[1], "-p", "manifest.json.enc", "-D", td, check=False)
        if b.returncode == 0:
            fs.decrypt_file(os.path.join(td, "manifest.json.enc"), os.path.join(td, "m.json"))
            return json.load(open(os.path.join(td, "m.json"))), "backup"
        gone = lambda x: "not found" in (x.stderr or "").lower() or "no assets" in (x.stderr or "").lower()
        if gone(r) and gone(b):
            return {"version": 1, "parts": [], "artifacts": {}}, "new"
    raise RuntimeError("odds manifest unreadable on both copies - refusing to continue (fail closed)")


def _put(path):
    fs._gh(PRIMARY[0], "release", "upload", PRIMARY[1], path, "--clobber")
    fs.encrypt_file(path, path + ".enc")
    fs._gh(BACKUP[0], "release", "upload", BACKUP[1], path + ".enc", "--clobber")
    os.remove(path + ".enc")


def save():
    m, src = _manifest()
    todo = [a for a in artifacts() if str(a["id"]) not in m["artifacts"]][:MAX_PER_RUN]
    if not todo:
        print(f"minstore: nothing new ({len(m['artifacts'])} artifacts stored, manifest from {src})")
        return 0
    fs._ensure_release(*PRIMARY, "minute-by-minute odds (primary)")
    fs._ensure_release(*BACKUP, "minute-by-minute odds (encrypted backup)")
    stamp = datetime.now(timezone.utc).strftime("%Y%m%dT%H%M%S")
    with tempfile.TemporaryDirectory() as td:
        groups, cur, size = [], [], 0
        for a in todo:
            if cur and size + int(a.get("size_in_bytes") or 0) > fs.PART_MAX:
                groups.append(cur)
                cur, size = [], 0
            cur.append(a)
            size += int(a.get("size_in_bytes") or 0)
        groups.append(cur)
        files = bad = 0
        for g in groups:
            name = f"odds-{len(m['parts']):05d}-{stamp}.tar"
            tp = os.path.join(td, name)
            ids = []
            with tarfile.open(tp, "w") as tf:
                for a in g:
                    try:
                        z = zipfile.ZipFile(io.BytesIO(_api(f"repos/{REPO}/actions/artifacts/{a['id']}/zip")))
                    except Exception:
                        bad += 1                 # left out of the manifest: the next run tries it again
                        continue
                    for n in z.namelist():
                        if n.endswith("/") or "/" in n.strip("/") or n.startswith("."):
                            continue             # plain files only, as archive_snapshot writes them
                        data = z.read(n)
                        ti = tarfile.TarInfo(f"{a['name']}/{n}")
                        ti.size, ti.mtime = len(data), 0
                        tf.addfile(ti, io.BytesIO(data))
                        files += 1
                    ids.append(a)
            if not ids:
                continue
            sha, nb = fs._sha(tp), os.path.getsize(tp)
            _put(tp)
            os.remove(tp)
            m["parts"].append({"name": name, "sha256": sha, "bytes": nb, "artifacts": len(ids),
                               "from": ids[0].get("created_at"), "to": ids[-1].get("created_at"),
                               "utc": datetime.now(timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ")})
            for a in ids:
                m["artifacts"][str(a["id"])] = {"name": a["name"], "part": name, "created": a.get("created_at")}
            mp = os.path.join(td, "manifest.json")
            json.dump(m, open(mp, "w"), separators=(",", ":"))
            _put(mp)                             # after every part: a kill between parts loses nothing stored
    print(f"minstore: {sum(1 for _ in todo) - bad} artifacts ({files} files) stored in permanent storage, "
          f"{bad} not downloadable (retried next run); total {len(m['artifacts'])} artifacts, {len(m['parts'])} parts")
    return files


def restore(dest):
    m, src = _manifest()
    os.makedirs(dest, exist_ok=True)
    got = 0
    with tempfile.TemporaryDirectory() as td:
        for p in m["parts"]:
            n = p["name"]
            ok = fs._gh(PRIMARY[0], "release", "download", PRIMARY[1], "-p", n, "-D", td, "--clobber",
                        check=False).returncode == 0 and fs._sha(os.path.join(td, n)) == p["sha256"]
            if not ok:
                if fs._gh(BACKUP[0], "release", "download", BACKUP[1], "-p", n + ".enc", "-D", td, "--clobber",
                          check=False).returncode != 0:
                    raise RuntimeError(f"part {n} unreadable on both copies")
                fs.decrypt_file(os.path.join(td, n + ".enc"), os.path.join(td, n))
                if fs._sha(os.path.join(td, n)) != p["sha256"]:
                    raise RuntimeError(f"part {n} fails its sha256 on both copies")
            with tarfile.open(os.path.join(td, n)) as tf:
                tf.extractall(dest, filter="data")
            got += 1
    print(f"minstore restore: {got} parts unpacked into {dest} (manifest from {src})")
    return dest


if __name__ == "__main__":
    if sys.argv[1:2] == ["save"]:
        save()
    elif sys.argv[1:2] == ["restore"] and len(sys.argv) > 2:
        restore(sys.argv[2])
    else:
        print("usage: minstore.py save | restore <dir>")
        sys.exit(2)
