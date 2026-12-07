"""minstore.py (Dec 7): minute-by-minute odds into permanent storage. Offline, against fake gh release and artifact APIs."""
import gzip
import io
import json
import os
import shutil
import sys
import tempfile
import types
import zipfile

os.environ["TRACKER_PASSPHRASE"] = "test-only-passphrase"
OK, BAD = [], []


def ok(name, cond, info=""):
    (OK if cond else BAD).append(name)
    print(("PASS " if cond else "FAIL ") + name + ("" if cond else f"  {str(info)[:200]}"))


import frstore as fs  # noqa: E402
import minstore as ms  # noqa: E402

STORE = {}


def fake_gh(repo, *args, check=True):
    rel = STORE.get(repo, {})
    r = types.SimpleNamespace(returncode=0, stderr="", stdout="")
    if args[:2] == ("release", "view"):
        r.returncode = 0 if args[2] in rel else 1
    elif args[:2] == ("release", "create"):
        STORE.setdefault(repo, {})[args[2]] = {}
    elif args[:2] == ("release", "upload"):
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


def zipped(files):
    b = io.BytesIO()
    with zipfile.ZipFile(b, "w") as z:
        for n, data in files.items():
            z.writestr(n, data)
    return b.getvalue()


ARTS = [{"id": 1, "name": "odds-100", "size_in_bytes": 50, "created_at": "2026-12-06T10:00:00Z", "expired": False},
        {"id": 2, "name": "bm1-odds-200", "size_in_bytes": 50, "created_at": "2026-12-06T11:00:00Z", "expired": False},
        {"id": 3, "name": "screen-300", "size_in_bytes": 50, "created_at": "2026-12-06T12:00:00Z", "expired": False},
        {"id": 4, "name": "odds-400", "size_in_bytes": 50, "created_at": "2026-12-05T09:00:00Z", "expired": True}]
ZIPS = {1: zipped({"basketball_nba-2026-12-06T100000Z.json.gz": gzip.compress(b'{"a":1}')}),
        2: zipped({"bm1_icehockey_nhl_e1-2026-12-06T110000Z.json.gz": gzip.compress(b'{"b":2}'), "../evil": b"x"})}
FAIL_ZIP = set()


def fake_api(path):
    if "/artifacts?" in path:
        return json.dumps({"artifacts": ARTS if "page=1" in path else []}).encode()
    aid = int(path.split("/artifacts/")[1].split("/")[0])
    if aid in FAIL_ZIP:
        raise RuntimeError("gone")
    return ZIPS[aid]


fs._gh, ms._api = fake_gh, fake_api
ok("only odds artifacts, unexpired, oldest first", [a["id"] for a in ms.artifacts()] == [1, 2])
FAIL_ZIP.add(2)
ms.save()
m = json.loads(STORE[ms.PRIMARY[0]][ms.PRIMARY[1]]["manifest.json"])
ok("first save stores what it could download", list(m["artifacts"]) == ["1"], m["artifacts"])
ok("a failed download is left for the next run", "2" not in m["artifacts"])
ok("backup copy is encrypted (part and manifest)", all(v[:4] == fs.MAGIC for v in STORE[ms.BACKUP[0]][ms.BACKUP[1]].values()))
FAIL_ZIP.clear()
ms.save()
m = json.loads(STORE[ms.PRIMARY[0]][ms.PRIMARY[1]]["manifest.json"])
ok("the next run picks it up", sorted(m["artifacts"]) == ["1", "2"] and len(m["parts"]) == 2)
ok("nothing new -> nothing uploaded", ms.save() == 0)
d = tempfile.mkdtemp()
STORE[ms.PRIMARY[0]][ms.PRIMARY[1]][m["parts"][0]["name"]] = b"corrupt"
ms.restore(d)
got = sorted(os.path.relpath(os.path.join(r, f), d) for r, _, fs_ in os.walk(d) for f in fs_)
ok("restore unpacks every stored file under its artifact name (corrupt primary part read from the backup)",
   got == ["bm1-odds-200/bm1_icehockey_nhl_e1-2026-12-06T110000Z.json.gz",
           "odds-100/basketball_nba-2026-12-06T100000Z.json.gz"], got)
ok("a path outside the archive never lands (only plain files are kept)", not os.path.exists(os.path.join(d, "..", "evil")))
shutil.rmtree(d, ignore_errors=True)
Y = open(".github/workflows/odds-minutes-store.yml").read()
ok("daily, off-peak, and on demand", 'cron: "23 9 * * *"' in Y and "workflow_dispatch" in Y)
ok("reads artifacts, writes only its own backup release", "actions: read" in Y and "contents: write" in Y)
print(f"\n{len(OK)} passed, {len(BAD)} failed")
sys.exit(1 if BAD else 0)
