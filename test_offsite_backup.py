#!/usr/bin/env python3
"""offsite_backup.py against two fake S3 providers (moto): R2-style (expiry rules) and B2-style (Object Lock).
Fake GitHub releases with real SHA-256 digests. Offline: no network, no orders, nothing in the repo touched."""
import base64
import hashlib
import json
import os
import random
import shutil
import sys
import tempfile
from datetime import datetime, timedelta, timezone

os.environ.setdefault("TRACKER_PASSPHRASE", "test-passphrase-not-real")
os.environ.update(AWS_ACCESS_KEY_ID="x", AWS_SECRET_ACCESS_KEY="x", AWS_DEFAULT_REGION="us-east-1")
try:
    from moto import mock_aws
except ImportError:
    print("moto not installed - SKIPPED (pip install 'moto[s3]' boto3)")
    sys.exit(0)
import boto3

import offsite_backup as ob
import tracker_build as tb
import frstore as fs

OK, BAD = [], []


def ck(name, got, want=True):
    (OK if got == want else BAD).append(name)
    print(("  ok   " if got == want else "  FAIL ") + name + ("" if got == want else f": got {got!r} want {want!r}"))


def T(s):
    return datetime.fromisoformat(s.replace("Z", "+00:00"))


WORK = tempfile.mkdtemp()
FILES = {}   # (tag, name) -> path


def enc_tracker(nbets):
    return json.dumps(tb.enc({"bets": {f"b{i}": {"x": i} for i in range(nbets)}})).encode()


def asset(tag, name, data, updated):
    p = os.path.join(WORK, f"{tag}__{name}")
    open(p, "wb").write(data)
    FILES[(tag, name)] = p
    return {"name": name, "updated_at": updated, "size": len(data),
            "digest": "sha256:" + hashlib.sha256(data).hexdigest()}


def install_fake_github(releases):
    ob.release_assets = lambda tag: {a["name"]: a for a in releases.get(tag, [])}

    def fetch(tag, a, dest):
        dg = str(a.get("digest") or "")
        if not dg.startswith("sha256:"):
            raise RuntimeError(f"{tag}/{a['name']}: GitHub gave no SHA-256 digest - not copied unverified")
        p = os.path.join(dest, a["name"])
        shutil.copy(FILES[(tag, a["name"])], p)
        if ob._hashes(p)[0] != dg.split(":", 1)[1]:
            raise RuntimeError(f"{tag}/{a['name']}: downloaded bytes do not match GitHub's digest")
        return p, dg.split(":", 1)[1]
    ob.fetch_verified = fetch


def ring(now, n, start_bets=600):
    """n completed 30-min slots ending one window before now, plus the slot still open."""
    out, base = [], datetime.fromtimestamp(int(now.timestamp()) // 1800 * 1800, timezone.utc)
    for i in range(n, -1, -1):
        w = base - timedelta(seconds=1800 * i)
        upd = (w + timedelta(minutes=27)).strftime("%Y-%m-%dT%H:%M:%SZ") if i else (now - timedelta(minutes=1)).strftime("%Y-%m-%dT%H:%M:%SZ")
        out.append(asset("tracker-state", f"state-slot-{int(w.timestamp()) // 1800 % 48:02d}.enc",
                         enc_tracker(start_bets + n - i), upd))
    out.append(asset("tracker-state", "state.enc", enc_tracker(start_bets + n), (now - timedelta(minutes=1)).strftime("%Y-%m-%dT%H:%M:%SZ")))
    return out


def history():
    src = os.path.join(WORK, "part.tar")
    open(src, "wb").write(os.urandom(4096))
    fs.encrypt_file(src, src + ".enc")
    return [asset("fr-history-backup", "part-00000-x.tar.enc", open(src + ".enc", "rb").read(), "2026-12-07T10:00:00Z"),
            asset("fr-history-backup", "manifest.json.enc", b"manifest-bytes", "2026-12-07T10:00:00Z")]


def configure():
    os.environ.update(R2_ENDPOINT="https://r2.invalid", R2_ACCESS_KEY_ID="k", R2_SECRET_ACCESS_KEY="s", R2_BUCKET="r2b",
                      B2_ENDPOINT="https://b2.invalid", B2_KEY_ID="k", B2_APP_KEY="s", B2_BUCKET="b2b")
    real = ob.targets.__wrapped__ if hasattr(ob.targets, "__wrapped__") else None
    cl = boto3.client("s3", region_name="us-east-1")
    cl.create_bucket(Bucket="r2b")
    cl.create_bucket(Bucket="b2b", ObjectLockEnabledForBucket=True)
    ob.targets = lambda: [("R2", cl, "r2b", False), ("B2", cl, "b2b", True)]
    return cl


with mock_aws():
    print("1. NOT CONFIGURED")
    saved = ob.targets
    for k in ("R2_ENDPOINT", "B2_ENDPOINT"):
        os.environ.pop(k, None)
    ck("no secrets: backup / setup / verify are logged no-ops that succeed", (ob.backup(), ob.setup(), ob.verify()), (0, 0, 0))

    print("\n2. BACKUP")
    cl = configure()
    now = T("2026-12-08T18:10:00Z")
    rel = {"tracker-state": ring(now, 6), "fr-history-backup": history(), "odds-minutes-backup": []}
    install_fake_github(rel)
    ck("first run succeeds", ob.backup(now), 0)
    r2 = sorted(o["Key"] for o in cl.list_objects_v2(Bucket="r2b").get("Contents", []))
    b2 = sorted(o["Key"] for o in cl.list_objects_v2(Bucket="b2b").get("Contents", []))
    t30 = [k for k in r2 if k.startswith("tracker/30min/")]
    ck("6 completed 30-min points stored; the window still open is left for later", len(t30), 6)
    ck("same keys on both providers", r2 == b2)
    ck("keys are the window start in UTC", t30[-1], "tracker/30min/2026/12/08/1730.enc")
    h = cl.head_object(Bucket="r2b", Key=t30[-1])
    a = [x for x in rel["tracker-state"] if x["updated_at"].startswith("2026-12-08T17:57")][0]
    ck("stored object carries GitHub's SHA-256 and its MD5 ETag", (h["Metadata"]["sha256"], h["ETag"].strip('"')),
       (a["digest"][7:], hashlib.md5(open(FILES[("tracker-state", a["name"])], "rb").read()).hexdigest()))
    ret = cl.head_object(Bucket="b2b", Key=t30[-1])
    ck("B2 copy is Object-Locked for 7 days", (ret["ObjectLockMode"], (ret["ObjectLockRetainUntilDate"].date() - now.date()).days), ("GOVERNANCE", 7))
    ck("R2 copy carries no lock header (R2 locks by bucket rule)", "ObjectLockMode" in cl.head_object(Bucket="r2b", Key=t30[-1]), False)
    hist = [k for k in r2 if k.startswith("history/")]
    ck("odds-history parts copied under immutable SHA-prefixed keys", len(hist) == 2 and all(k.split("/")[2] and len(k.split("/")[2]) == 16 for k in hist))
    ret = cl.head_object(Bucket="b2b", Key=hist[0])
    ck("history is locked 365 days on B2", (ret["ObjectLockRetainUntilDate"].date() - now.date()).days, 365)
    puts0 = len(r2) + len(b2)
    ck("second run uploads nothing new (idempotent)", (ob.backup(now), len(cl.list_objects_v2(Bucket="r2b")["Contents"])), (0, len(r2)))

    print("\n3. DAILY AND MONTHLY")
    now2 = T("2026-12-01T05:20:00Z")          # 12:20 AM ET Dec 1: Nov 30 ET has ended (and November)
    rel["tracker-state"] = ring(now2, 4)
    ck("run after midnight ET", ob.backup(now2), 0)
    keys = sorted(o["Key"] for o in cl.list_objects_v2(Bucket="r2b").get("Contents", []))
    ck("the last point of Nov 30 ET is the daily copy", "tracker/daily/2026-11-30.enc" in keys)
    ck("...and, being month end, the monthly copy", "tracker/monthly/2026-11.enc" in keys)
    d = cl.head_object(Bucket="r2b", Key="tracker/daily/2026-11-30.enc")["Metadata"]
    ck("...taken from the 11:30 PM ET point (04:30 UTC)", d["window_utc"], "2026-12-01T04:30Z")
    ck("no daily copy for Dec 1 while Dec 1 is still running", "tracker/daily/2026-12-01.enc" in keys, False)
    r = cl.head_object(Bucket="b2b", Key="tracker/monthly/2026-11.enc")
    ck("monthly locked 365 days, daily 90", ((r["ObjectLockRetainUntilDate"].date() - now2.date()).days,
       (cl.head_object(Bucket="b2b", Key="tracker/daily/2026-11-30.enc")["ObjectLockRetainUntilDate"].date() - now2.date()).days), (365, 90))

    print("\n4. CHECKSUMS REFUSE BAD COPIES")
    bad = dict(rel["tracker-state"][0], digest="sha256:" + "0" * 64)
    rel_bad = dict(rel, **{"tracker-state": [bad]})
    cl.delete_object(Bucket="r2b", Key=f"tracker/30min/{datetime.fromtimestamp(int(T(bad['updated_at']).timestamp()) // 1800 * 1800, timezone.utc):%Y/%m/%d/%H%M}.enc")
    install_fake_github(rel_bad)
    ck("GitHub digest does not match the download: nothing uploaded, run FAILS", ob.backup(now2), 1)
    install_fake_github(dict(rel, **{"tracker-state": [dict(rel["tracker-state"][0], digest=None)]}))
    ck("no digest from GitHub: refused, run FAILS", ob.backup(now2), 1)
    install_fake_github(rel)
    orig = cl.head_object

    def bad_head(**kw):     # the provider answers, but with a body that is not what was sent
        h = orig(**kw)
        return dict(h, ETag='"deadbeef"') if kw.get("Key", "").endswith("readback.enc") else h
    tgt = ("R2", cl, "r2b", False)
    p = FILES[("tracker-state", rel["tracker-state"][1]["name"])]
    sha = ob._hashes(p)[0]
    cl.head_object = bad_head
    try:
        ob.put_verified(tgt, "tracker/30min/test/readback.enc", p, sha)
        ck("a stored object that reads back wrong is a FAILURE", False)
    except RuntimeError as ex:
        ck("a stored object that reads back wrong is a FAILURE", "read-back" in str(ex))
    cl.head_object = orig

    # Dec 12: a release point rewritten after it went off-site; R2's bucket lock refuses the overwrite
    from botocore.exceptions import ClientError
    real_po = cl.put_object

    def locked_po(**kw):
        raise ClientError({"Error": {"Code": "ObjectLockedByBucketPolicy", "Message": "locked"}}, "PutObject")
    k_old = "tracker/30min/test/locked.enc"
    real_po(Bucket="r2b", Key=k_old, Body=b"earlier copy", Metadata={"sha256": "1" * 64})
    cl.put_object = locked_po
    try:
        ck("existing copy locked by the bucket policy: kept, reported as 'locked', not a failure",
           ob.put_verified(tgt, k_old, p, sha), "locked")
        try:
            ob.put_verified(tgt, "tracker/30min/test/never-there.enc", p, sha)
            ck("the same refusal with NO earlier copy is still a FAILURE", False)
        except ClientError:
            ck("the same refusal with NO earlier copy is still a FAILURE", True)
    finally:
        cl.put_object = real_po

    def denied_po(**kw):
        raise ClientError({"Error": {"Code": "AccessDenied", "Message": "no"}}, "PutObject")
    cl.put_object = denied_po
    try:
        ob.put_verified(tgt, k_old, p, sha)
        ck("any other refusal over an existing copy is still a FAILURE", False)
    except ClientError:
        ck("any other refusal over an existing copy is still a FAILURE", True)
    finally:
        cl.put_object = real_po
    cl.delete_object(Bucket="r2b", Key=k_old)

    print("\n5. EXPIRY RULES")
    ck("setup succeeds", ob.setup(), 0)
    rules = cl.get_bucket_lifecycle_configuration(Bucket="r2b")["Rules"]
    ck("R2 expiry: 30min 8 d, daily 92 d, monthly 400 d (>= 7 / 90 / 365)",
       sorted((x["Filter"]["Prefix"], x["Expiration"]["Days"]) for x in rules),
       [("tracker/30min/", 8), ("tracker/daily/", 92), ("tracker/monthly/", 400)])
    ck("no expiry rule touches odds history", all(not x["Filter"]["Prefix"].startswith("history") for x in rules))
    # Dec 8: Peter set the rules in the R2 dashboard beside R2's own multipart-abort rule. setup must not replace them.
    abort = {"ID": "Default Multipart Abort Rule", "Status": "Enabled", "Filter": {"Prefix": ""},
             "AbortIncompleteMultipartUpload": {"DaysAfterInitiation": 7}}
    cl.put_bucket_lifecycle_configuration(Bucket="r2b", LifecycleConfiguration={"Rules": [abort] + rules})
    calls = []
    real_put = cl.put_bucket_lifecycle_configuration
    cl.put_bucket_lifecycle_configuration = lambda **kw: calls.append(kw) or real_put(**kw)
    ck("rules already there: setup succeeds", ob.setup(), 0)
    ck("... and writes nothing", calls, [])
    cl.put_bucket_lifecycle_configuration = real_put
    real_put(Bucket="r2b", LifecycleConfiguration={"Rules": [abort]})
    ck("only the abort rule: setup succeeds", ob.setup(), 0)
    got = cl.get_bucket_lifecycle_configuration(Bucket="r2b")["Rules"]
    ck("... adds the three expiry rules and KEEPS the abort rule",
       (len(got), any(x.get("AbortIncompleteMultipartUpload") for x in got)), (4, True))

    print("\n6. RESTORATION TEST (verify)")
    cl.delete_object(Bucket="r2b", Key="tracker/30min/test/readback.enc")
    for b in ("r2b", "b2b"):     # clear and rebuild a clean 24 h on both
        for o in cl.list_object_versions(Bucket=b).get("Versions", []):
            cl.delete_object(Bucket=b, Key=o["Key"], VersionId=o["VersionId"], BypassGovernanceRetention=True)
    now3 = T("2026-12-09T15:10:00Z")
    rel = {"tracker-state": ring(now3, 47), "fr-history-backup": history(), "odds-minutes-backup": []}
    install_fake_github(rel)
    ck("backup of a full 24 h ring", ob.backup(now3), 0)
    ck("restore test passes: points restored, checksums match, decrypt, bets counted", ob.verify(now3, random.Random(7)), 0)
    gone = sorted(o["Key"] for o in cl.list_objects_v2(Bucket="b2b", Prefix="tracker/30min/").get("Contents", []))[20]
    v = cl.list_object_versions(Bucket="b2b", Prefix=gone)["Versions"][0]
    cl.delete_object(Bucket="b2b", Key=gone, VersionId=v["VersionId"], BypassGovernanceRetention=True)
    ck("a missing 30-min window in the last 24 h FAILS the test", ob.verify(now3, random.Random(7)), 1)
    ob.backup(now3)
    k = sorted(o["Key"] for o in cl.list_objects_v2(Bucket="r2b", Prefix="tracker/30min/")["Contents"])[-1]
    cl.put_object(Bucket="r2b", Key=k, Body=b"corrupted", Metadata={"sha256": cl.head_object(Bucket="r2b", Key=k)["Metadata"]["sha256"]})
    ck("a corrupted stored copy FAILS the test (restored bytes do not match)", ob.verify(now3, random.Random(7)), 1)
    ck("...and a backup run does not mask it: the daily test keeps failing until it is fixed",
       ob.backup(now3) == 0 and ob.verify(now3, random.Random(7)) == 1)
    ck("a stale off-site copy (newest point 3 h old) FAILS the test", ob.verify(now3 + timedelta(hours=3), random.Random(7)), 1)

    print("\n6b. DAILY RESTORE TEST RIDES ON THE 30-MINUTE BACKUP (Dec 8: GitHub cron barely fires; tick starts backups)")
    tsx = ob.targets()
    d0 = datetime(2026, 12, 9, 10, 0, tzinfo=timezone.utc)          # 5:00 AM ET - before the 5:23 slot
    ck("not due before 5:23 AM New York time", ob.verify_due(d0, tsx), False)
    d1 = datetime(2026, 12, 9, 10, 30, tzinfo=timezone.utc)         # 5:30 AM ET
    ck("due after 5:23 AM when today has no pass marker", ob.verify_due(d1, tsx), True)
    tsx[0][1].put_object(Bucket=tsx[0][2], Key=ob._verify_marker(d1), Body=b"ok")
    ck("not due again once today's pass marker is there", ob.verify_due(d1 + timedelta(hours=3), tsx), False)
    ck("due again the next New York day", ob.verify_due(d1 + timedelta(days=1), tsx), True)
    ck("no providers configured: never due", ob.verify_due(d1, []), False)
    ck("the workflow's default mode runs backup then the due test",
       "backup_then_verify" in open("offsite_backup.py").read().split('if __name__ == "__main__":')[1])
    import tick
    ck("tick.py starts the backup every 30 minutes", tick.JOBS.get("offsite-backup.yml"), 30)

    print("\n6c. SLOT WINDOW COMES FROM THE SLOT NAME (Dec 11)")
    now11 = datetime(2026, 12, 11, 10, 30, tzinfo=timezone.utc)
    late = {"state-slot-08.enc": {"name": "state-slot-08.enc", "updated_at": "2026-12-11T04:30:03Z"},
            "state-slot-09.enc": {"name": "state-slot-09.enc", "updated_at": "2026-12-11T04:58:59Z"},
            "state-slot-00.enc": {"name": "state-slot-00.enc", "updated_at": "2026-12-11T00:30:02Z"}}
    wins = {a["name"]: w for w, a in ob.tracker_points(late, now11)}
    ck("an upload that finishes just past the boundary keeps its own window",
       wins.get("state-slot-08.enc"), datetime(2026, 12, 11, 4, 0, tzinfo=timezone.utc))
    ck("so the next slot no longer collides with it", wins.get("state-slot-09.enc"),
       datetime(2026, 12, 11, 4, 30, tzinfo=timezone.utc))
    ck("slot 00 finishing past 00:30 stays at midnight", wins.get("state-slot-00.enc"),
       datetime(2026, 12, 11, 0, 0, tzinfo=timezone.utc))
    ck("a slot late across midnight goes back to its own day",
       [w for w, _ in ob.tracker_points({"state-slot-47.enc": {"name": "state-slot-47.enc",
                                                               "updated_at": "2026-12-11T00:00:04Z"}}, now11)],
       [datetime(2026, 12, 10, 23, 30, tzinfo=timezone.utc)])

    print("\n7. SAFETY")
    src = open("offsite_backup.py").read()
    ck("only the ENCRYPTED history releases leave GitHub", ob.HISTORY_TAGS == ("fr-history-backup", "odds-minutes-backup"))
    ck("never writes the repo, the executor or bot state",
       all(x not in src for x in ("git push", "git commit", "import registry", "import executor", "registry.")))
    ck("retention meets the request", ob.KEEP_DAYS["30min"] >= 7 and ob.KEEP_DAYS["daily"] >= 90 and ob.KEEP_DAYS["monthly"] >= 365)

print(f"\n{len(OK)} passed, {len(BAD)} failed")
sys.exit(1 if BAD else 0)
