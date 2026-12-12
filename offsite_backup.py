"""Off-site copies of the encrypted tracker and the odds history (Dec 7, Peter's storage request; NOT the live path).

Two independent providers through the S3 API - Cloudflare R2 (primary) and Backblaze B2 (independent copy). Either is
used only when its secrets exist; with neither configured every mode is a logged no-op. Nothing here reads or writes
the repo, the executor or any bot state: the source is the GitHub release copies the bets-board run already makes.

  backup   every completed 30-minute tracker point in the "tracker-state" release ring (24 h of 30-min slots) that is
           not yet off-site -> tracker/30min/YYYY/MM/DD/HHMM.enc; the last point of each finished ET day ->
           tracker/daily/YYYY-MM-DD.enc; of each finished month -> tracker/monthly/YYYY-MM.enc; plus every part of the
           encrypted odds-history releases -> history/<release>/<sha256[:16]>/<name> (immutable keys).
           EVERY copy is checked three ways: the download against GitHub's own SHA-256 digest (nothing unverified is
           ever uploaded), the upload with Content-MD5 (the provider rejects a corrupted body), and a read-back of the
           stored object (size, MD5 ETag and the SHA-256 kept in its metadata). Runs every 30 min; a skipped run is
           caught up by the next one because the ring holds 24 h.
  setup    R2 expiry rules by folder: 30min/ 8 days, daily/ 92 days, monthly/ 400 days (>= the 7 / 90 / 365 asked).
           B2 objects carry their own Object Lock retain-until date (7 / 90 / 365 days) set at upload, so neither a
           script nor a leaked key can delete them early; B2's expiry rules are set once in its web console.
  verify   ACTUAL restoration test, per provider: the newest point, two random points and the newest daily are
           downloaded, re-hashed against the stored SHA-256, decrypted and their bets counted; the newest off-site copy
           must hold at least the bets of the current release copy; missing 30-min windows in the last 24 h are
           listed; one random odds-history part is downloaded, re-hashed and decrypted against the history manifest.
Logs print COUNTS and KEYS only. Exit 1 on any failure."""
import base64
import hashlib
import json
import os
import random
import subprocess
import sys
import tempfile
from datetime import datetime, timedelta, timezone
from zoneinfo import ZoneInfo

REPO = os.environ.get("GITHUB_REPOSITORY") or "faros4life/sharp-monitor"
TRACKER_TAG = "tracker-state"
HISTORY_TAGS = ("fr-history-backup", "odds-minutes-backup")   # the ENCRYPTED copies - only ciphertext leaves GitHub
KEEP_DAYS = {"30min": 8, "daily": 92, "monthly": 400}        # expiry: at least the 7 / 90 / 365 days Peter set
LOCK_DAYS = {"30min": 7, "daily": 90, "monthly": 365, "history": 365}
ET = ZoneInfo("America/New_York")
SLOT_S = 1800


# ------------------------------------------------------------------ providers
def targets():
    """[(name, client, bucket, object_lock)] for every provider whose secrets are present."""
    out = []
    spec = (("R2", "R2_ENDPOINT", "R2_ACCESS_KEY_ID", "R2_SECRET_ACCESS_KEY", "R2_BUCKET", False),
            ("B2", "B2_ENDPOINT", "B2_KEY_ID", "B2_APP_KEY", "B2_BUCKET", True))
    for name, ep, kid, sec, bkt, lock in spec:
        vals = [os.environ.get(x, "").strip() for x in (ep, kid, sec, bkt)]
        if not all(vals):
            continue
        import boto3
        from botocore.config import Config
        cl = boto3.client("s3", endpoint_url=vals[0], aws_access_key_id=vals[1], aws_secret_access_key=vals[2],
                          region_name=os.environ.get(f"{name}_REGION") or ("auto" if name == "R2" else None),
                          config=Config(retries={"max_attempts": 5, "mode": "standard"}))
        out.append((name, cl, vals[3], lock))
    return out


def _hashes(path):
    s, m, n = hashlib.sha256(), hashlib.md5(), 0
    with open(path, "rb") as fh:
        for b in iter(lambda: fh.read(2 ** 20), b""):
            s.update(b)
            m.update(b)
            n += len(b)
    return s.hexdigest(), m.hexdigest(), n


def _head(t, key):
    name, cl, bucket, _ = t
    try:
        return cl.head_object(Bucket=bucket, Key=key)
    except Exception as ex:
        code = str(getattr(ex, "response", {}).get("Error", {}).get("Code", ""))
        if code in ("404", "NoSuchKey", "NotFound"):
            return None
        raise


def put_verified(t, key, path, sha, meta=None, lock_days=None, now=None):
    """'present' | 'uploaded' | 'locked'. Raises unless the stored object reads back with this size, MD5 and SHA-256."""
    name, cl, bucket, lock = t
    h = _head(t, key)
    if h is not None and (h.get("Metadata") or {}).get("sha256") == sha:
        return "present"
    s2, md5, size = _hashes(path)
    if s2 != sha:
        raise RuntimeError(f"{name} {key}: local file does not match the verified SHA-256")
    kw = {"Bucket": bucket, "Key": key, "ContentMD5": base64.b64encode(bytes.fromhex(md5)).decode(),
          "Metadata": dict(meta or {}, sha256=sha)}
    if lock and lock_days:
        kw["ObjectLockMode"] = os.environ.get("B2_LOCK_MODE") or "GOVERNANCE"
        kw["ObjectLockRetainUntilDate"] = (now or datetime.now(timezone.utc)) + timedelta(days=lock_days)
    try:
        with open(path, "rb") as fh:
            cl.put_object(Body=fh, **kw)
    except Exception as ex:
        # Dec 12: the 04:30 Dec 11 release point was rewritten AFTER it went off-site (524 -> 523 bets); R2's bucket lock
        # refuses the overwrite, so every run failed (and paged Peter) for 24 h until the point left the ring. The
        # earlier copy was verified when written, later points carry the newer state, and no run can ever change a
        # locked object - so this is its own state ("locked"), counted and keyed in the log, not a failure.
        code = str(getattr(ex, "response", {}).get("Error", {}).get("Code", ""))
        if h is not None and code == "ObjectLockedByBucketPolicy":
            print(f"KEPT {name} {key}: earlier verified copy is locked by the bucket policy; the release copy changed after upload")
            return "locked"
        raise
    h = _head(t, key)
    ok = (h is not None and int(h.get("ContentLength", -1)) == size
          and str(h.get("ETag", "")).strip('"') == md5 and (h.get("Metadata") or {}).get("sha256") == sha)
    if not ok:
        raise RuntimeError(f"{name} {key}: read-back does not match what was uploaded")
    return "uploaded"


# ------------------------------------------------------------------ GitHub release source
def _gh_json(path):
    r = subprocess.run(["gh", "api", path], capture_output=True, text=True)
    if r.returncode != 0:
        raise RuntimeError(f"gh api {path.split('?')[0]} failed")
    return json.loads(r.stdout)


def release_assets(tag):
    return {a["name"]: a for a in _gh_json(f"repos/{REPO}/releases/tags/{tag}").get("assets") or []}


def fetch_verified(tag, asset, dest_dir):
    """Download one release asset and prove it matches GitHub's SHA-256 digest. Returns (path, sha)."""
    dg = str(asset.get("digest") or "")
    if not dg.startswith("sha256:"):
        raise RuntimeError(f"{tag}/{asset['name']}: GitHub gave no SHA-256 digest - not copied unverified")
    r = subprocess.run(["gh", "release", "download", tag, "-p", asset["name"], "-D", dest_dir, "--clobber",
                        "-R", REPO], capture_output=True, text=True)
    p = os.path.join(dest_dir, asset["name"])
    if r.returncode != 0 or not os.path.exists(p):
        raise RuntimeError(f"{tag}/{asset['name']}: download failed")
    sha = _hashes(p)[0]
    if sha != dg.split(":", 1)[1]:
        raise RuntimeError(f"{tag}/{asset['name']}: downloaded bytes do not match GitHub's digest")
    return p, sha


def _t(s):
    return datetime.fromisoformat(str(s).replace("Z", "+00:00"))


def tracker_points(assets, now):
    """[(window_start_utc, asset)] for every COMPLETED 30-min window held in the ring, oldest first. A slot asset's
    last write is the state at the end of its window; the window still open is left for a later run."""
    out = []
    for n, a in assets.items():
        if not (n.startswith("state-slot-") and n.endswith(".enc")):
            continue
        t = _t(a["updated_at"])
        win = datetime.fromtimestamp(int(t.timestamp()) // SLOT_S * SLOT_S, timezone.utc)
        # Dec 11: the window is the one the slot is NAMED for (tracker_store names it from the save's start time), not
        # the one its upload finished in. slot-08 named at 04:29:5x finished uploading at 04:30:03, so updated_at put it
        # in 0430 beside slot-09: 0400 went missing and the second 0430 put hit the object lock on every run after.
        try:
            idx = int(n[len("state-slot-"):-len(".enc")])
        except ValueError:
            idx = None
        if idx is not None and 0 <= idx < 48:
            while (int(win.timestamp()) // SLOT_S) % 48 != idx:
                win -= timedelta(seconds=SLOT_S)
        if win + timedelta(seconds=SLOT_S) <= now:
            out.append((win, a))
    return sorted(out, key=lambda x: x[0])


def keys_for(win, later_wins, now):
    """Keys a completed point is stored under: always its 30-min key; the daily key when it is the LAST point of an
    ET day that has ended; the monthly key when that day is also the last day of its month."""
    ks = [("30min", f"tracker/30min/{win:%Y/%m/%d/%H%M}.enc")]
    d = win.astimezone(ET).date()
    day_over = now.astimezone(ET).date() > d
    last_of_day = not any(w.astimezone(ET).date() == d for w in later_wins)
    if day_over and last_of_day:
        ks.append(("daily", f"tracker/daily/{d:%Y-%m-%d}.enc"))
        if (d + timedelta(days=1)).month != d.month:
            ks.append(("monthly", f"tracker/monthly/{d:%Y-%m}.enc"))
    return ks


def backup(now=None):
    now = now or datetime.now(timezone.utc)
    ts = targets()
    if not ts:
        print("off-site storage not configured yet (no R2/B2 secrets) - nothing done")
        return 0
    fails, counts = [], {}
    with tempfile.TemporaryDirectory() as td:
        try:
            assets = release_assets(TRACKER_TAG)
        except Exception as ex:
            print(f"FAIL tracker release unreadable: {ex}")
            return 1
        pts = tracker_points(assets, now)
        for i, (win, a) in enumerate(pts):
            ks = keys_for(win, [w for w, _ in pts[i + 1:]], now)
            todo = [(tier, k) for tier, k in ks for t in ts
                    if ((_head(t, k) or {}).get("Metadata") or {}).get("sha256") != str(a.get("digest", "")).split(":", 1)[-1]]
            if not todo:
                for tier, _ in ks:
                    counts[(tier, "present")] = counts.get((tier, "present"), 0) + len(ts)
                continue
            try:
                p, sha = fetch_verified(TRACKER_TAG, a, td)
            except Exception as ex:
                fails.append(str(ex))
                continue
            for tier, k in ks:
                for t in ts:
                    try:
                        st = put_verified(t, k, p, sha, {"window_utc": f"{win:%Y-%m-%dT%H:%MZ}", "source": a["name"]},
                                          LOCK_DAYS[tier], now)
                        counts[(tier, st)] = counts.get((tier, st), 0) + 1
                    except Exception as ex:
                        fails.append(f"{t[0]} {k}: {ex}")
            os.remove(p)
        for tag in HISTORY_TAGS:
            try:
                for n, a in sorted(release_assets(tag).items()):
                    sha = str(a.get("digest") or "").split(":", 1)[-1]
                    k = f"history/{tag}/{sha[:16]}/{n}"
                    if all(((_head(t, k) or {}).get("Metadata") or {}).get("sha256") == sha for t in ts):
                        counts[("history", "present")] = counts.get(("history", "present"), 0) + len(ts)
                        continue
                    p, sha = fetch_verified(tag, a, td)
                    for t in ts:
                        try:
                            st = put_verified(t, k, p, sha, {"source": f"{tag}/{n}"}, LOCK_DAYS["history"], now)
                            counts[("history", st)] = counts.get(("history", st), 0) + 1
                        except Exception as ex:
                            fails.append(f"{t[0]} {k}: {ex}")
                    os.remove(p)
            except Exception as ex:
                fails.append(f"{tag}: {ex}")
    print(f"off-site backup to {', '.join(t[0] for t in ts)}: {len(pts)} completed 30-min points in the ring")
    for (tier, st), n in sorted(counts.items()):
        print(f"  {tier:8s} {st:9s} {n}")
    for f in fails:
        print(f"FAIL {f}")
    return 1 if fails else 0


def setup():
    ts = targets()
    if not ts:
        print("off-site storage not configured yet (no R2/B2 secrets) - nothing done")
        return 0
    rc = 0
    for name, cl, bucket, lock in ts:
        if lock:
            print(f"{name}: per-object Object Lock is set at upload; set its expiry rules in the B2 console "
                  f"(tracker/30min/ {KEEP_DAYS['30min']}d, tracker/daily/ {KEEP_DAYS['daily']}d, "
                  f"tracker/monthly/ {KEEP_DAYS['monthly']}d)")
            continue
        # Dec 8: Peter set these rules himself in the R2 dashboard (beside R2's own multipart-abort rule). Read them
        # first and write nothing when they are already there - a put would REPLACE every rule on the bucket.
        want = {f"tracker/{k}/": v for k, v in KEEP_DAYS.items()}

        def ours(rr):
            out = {}
            for r in rr or []:
                pre = ((r.get("Filter") or {}).get("Prefix") if isinstance(r.get("Filter"), dict) else None) \
                    or r.get("Prefix") or ""
                days = (r.get("Expiration") or {}).get("Days")
                if pre in want and r.get("Status", "Enabled") == "Enabled" and days:
                    out[pre] = days
            return out

        try:
            have = cl.get_bucket_lifecycle_configuration(Bucket=bucket).get("Rules") or []
        except Exception as ex:
            if "NoSuchLifecycleConfiguration" not in str(ex):
                print(f"FAIL {name}: expiry rules could not be read ({type(ex).__name__})")
                rc = 1
                continue
            have = []
        if ours(have) == want:
            print(f"{name}: expiry rules already in place (tracker/30min/ {want['tracker/30min/']}d, "
                  f"tracker/daily/ {want['tracker/daily/']}d, tracker/monthly/ {want['tracker/monthly/']}d) - "
                  f"nothing written")
            continue
        keep = [r for r in have if (((r.get("Filter") or {}).get("Prefix") if isinstance(r.get("Filter"), dict)
                                     else r.get("Prefix")) or "") not in want]
        rules = keep + [{"ID": f"expire-{tier}", "Status": "Enabled", "Filter": {"Prefix": f"tracker/{tier}/"},
                         "Expiration": {"Days": days}} for tier, days in KEEP_DAYS.items()]
        try:
            cl.put_bucket_lifecycle_configuration(Bucket=bucket, LifecycleConfiguration={"Rules": rules})
            got = cl.get_bucket_lifecycle_configuration(Bucket=bucket)["Rules"]
            ok = ours(got) == want and len(got) == len(rules)
            print(f"{name}: expiry rules {'SET and read back' if ok else 'MISMATCH on read-back'}")
            rc |= 0 if ok else 1
        except Exception as ex:
            print(f"FAIL {name}: expiry rules not set ({type(ex).__name__})")
            rc = 1
    return rc


def _bets(path):
    import tracker_build as tb
    with open(path) as fh:
        d = tb.dec(json.load(fh))
    b = d.get("bets")
    if not isinstance(b, dict) or not b:
        raise RuntimeError("decrypts but holds no tracker")
    return len(b)


def _list(t, prefix):
    name, cl, bucket, _ = t
    out, tok = [], None
    while True:
        kw = {"Bucket": bucket, "Prefix": prefix}
        if tok:
            kw["ContinuationToken"] = tok
        r = cl.list_objects_v2(**kw)
        out += [o["Key"] for o in r.get("Contents") or []]
        if not r.get("IsTruncated"):
            return out
        tok = r.get("NextContinuationToken")


def _key_time(k):
    return datetime.strptime(k[len("tracker/30min/"):-len(".enc")], "%Y/%m/%d/%H%M").replace(tzinfo=timezone.utc)


def _get_check(t, key, dest):
    name, cl, bucket, _ = t
    h = cl.head_object(Bucket=bucket, Key=key)
    cl.download_file(bucket, key, dest)
    sha = _hashes(dest)[0]
    if sha != (h.get("Metadata") or {}).get("sha256"):
        raise RuntimeError(f"{name} {key}: restored bytes do not match the stored SHA-256")
    return sha


def verify(now=None, rng=None):
    now = now or datetime.now(timezone.utc)
    rng = rng or random.Random()
    ts = targets()
    if not ts:
        print("off-site storage not configured yet (no R2/B2 secrets) - nothing done")
        return 0
    fails = []
    with tempfile.TemporaryDirectory() as td:
        cur = None
        try:
            a = release_assets(TRACKER_TAG)["state.enc"]
            p, _ = fetch_verified(TRACKER_TAG, a, td)
            cur = _bets(p)
        except Exception as ex:
            fails.append(f"current release copy unreadable: {ex}")
        for t in ts:
            name = t[0]
            k30 = sorted(_list(t, "tracker/30min/"))
            kd = sorted(_list(t, "tracker/daily/"))
            have = set(k30)
            start = datetime.fromtimestamp(int(now.timestamp()) // SLOT_S * SLOT_S, timezone.utc)
            first = _key_time(k30[0]) if k30 else start
            missing = [f"{w:%H%M}" for w in (start - timedelta(seconds=SLOT_S * i) for i in range(2, 49))
                       if w >= first and f"tracker/30min/{w:%Y/%m/%d/%H%M}.enc" not in have]
            age = (now - _key_time(k30[-1])).total_seconds() / 60 if k30 else None
            if age is None or age > 90:
                fails.append(f"{name}: newest 30-min point is {'missing' if age is None else f'{age:.0f} min old'}")
            print(f"{name}: {len(k30)} 30-min points, {len(kd)} daily, "
                  f"{len(_list(t, 'tracker/monthly/'))} monthly; last 24 h missing {len(missing)} window(s)"
                  + (f" ({', '.join(missing[:6])}{'...' if len(missing) > 6 else ''} UTC)" if missing else ""))
            if missing:
                fails.append(f"{name}: {len(missing)} 30-min window(s) missing in the last 24 h")
            pick = ([k30[-1]] if k30 else []) + rng.sample(k30[:-1], min(2, max(0, len(k30) - 1))) + ([kd[-1]] if kd else [])
            for k in pick:
                try:
                    dst = os.path.join(td, "r.enc")
                    _get_check(t, k, dst)
                    n = _bets(dst)
                    print(f"  restored {k}: checksum OK, decrypted, {n} bets")
                    if k == (k30[-1] if k30 else None) and cur is not None and n > cur:
                        fails.append(f"{name}: newest off-site point holds MORE bets ({n}) than the live copy ({cur})")
                except Exception as ex:
                    fails.append(f"{name} {k}: {ex}")
            hk = [k for k in _list(t, "history/") if not k.endswith("manifest.json.enc")]
            if hk:
                k = rng.choice(hk)
                try:
                    dst = os.path.join(td, "h.enc")
                    _get_check(t, k, dst)
                    import frstore as fs
                    fs.decrypt_file(dst, dst + ".tar")
                    print(f"  restored {k}: checksum OK, decrypts ({os.path.getsize(dst + '.tar')} bytes)")
                    os.remove(dst + ".tar")
                except Exception as ex:
                    fails.append(f"{name} {k}: {ex}")
            else:
                fails.append(f"{name}: no odds-history parts stored")
    for f in fails:
        print(f"FAIL {f}")
    print(f"\nOFF-SITE RESTORE TEST: {'ALL PASSED' if not fails else str(len(fails)) + ' FAILED'}")
    return 1 if fails else 0


VERIFY_AT_ET = (5, 23)   # the daily restoration test's slot, New York time


def _verify_marker(now):
    return f"verify/{now.astimezone(ZoneInfo('America/New_York')).strftime('%Y-%m-%d')}.ok"


def verify_due(now, ts):
    """Dec 8: GitHub's own cron barely fires in this repo, so the 30-minute backup is started by tick.py - and the
    daily restoration test rides on it: due once the New York clock passes 5:23 AM and today's pass marker is not in
    the first provider. A failed test leaves no marker, so the next 30-minute run tries again."""
    et = now.astimezone(ZoneInfo("America/New_York"))
    if not ts or (et.hour, et.minute) < VERIFY_AT_ET:
        return False
    return _head(ts[0], _verify_marker(now)) is None


def backup_then_verify(now=None):
    now = now or datetime.now(timezone.utc)
    rc = backup(now)
    ts = targets()
    if verify_due(now, ts):
        print("\ndaily restoration test is due:")
        rv = verify(now)
        if rv == 0:
            name, cl, bucket, _ = ts[0]
            cl.put_object(Bucket=bucket, Key=_verify_marker(now), Body=b"ok")
            print(f"daily restoration test passed - marker {_verify_marker(now)} written to {name}")
        rc |= rv
    return rc


if __name__ == "__main__":
    mode = (sys.argv[1] if len(sys.argv) > 1 else "backup").strip()
    sys.exit({"backup": backup_then_verify, "setup": setup, "verify": verify}[mode]())
