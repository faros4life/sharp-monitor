#!/usr/bin/env python3
"""ACCUMULATION storage (Peter, Dec 11 2026: "Store compressed data outside the GitHub repository, with verified
backups"; 90-day raw retention; trade prints and summaries kept indefinitely).

Everything lives in RELEASES, never in git (the repo is near its size quota):
  primary  faros4life/novig-runner (private, REGISTRY_TOKEN)
           accum-run-YYYYMMDD   one gzip JSONL file per collector run that UTC day (books, Novig trades)
           accum-kalshi-hist    Kalshi historical trade backfill parts (kept)
           accum-state          small state files (Novig last-seen trade per market, backfill progress)
           accum-day-YYYYMM     the daily merged files, made by accum_daily.py (books purged after 90 days; trades kept)
  backup   faros4life/sharp-monitor (the workflow's own token), the same daily files AES-256-GCM encrypted with the
           frstore key (TRACKER_PASSPHRASE), tag accum-backup-YYYYMM. Verified by download + sha256 by accum_daily.py.
Uses frstore's gh wrapper and cipher, so there is one token rule and one encryption format. Logs print counts only."""
import json
import os
import subprocess
import tempfile

import frstore as fs

PRIMARY_REPO = fs.PRIMARY[0]
BACKUP_REPO = fs.BACKUP[0]
NOTES = ("ACCUMULATION research capture (exchange order books and trade prints). Written by accum_*.py. Research data, "
         "paper only. Retention: raw books 90 days, trade prints and summaries kept.")


def ensure(repo, tag):
    if fs._gh(repo, "release", "view", tag, check=False).returncode == 0:
        return
    fs._gh(repo, "release", "create", tag, "--title", tag, "--latest=false", "--notes", NOTES)


def upload(repo, tag, path, clobber=True):
    ensure(repo, tag)
    fs._gh(repo, "release", "upload", tag, path, *(["--clobber"] if clobber else []))


def assets(repo, tag):
    r = fs._gh(repo, "release", "view", tag, "--json", "assets", check=False)
    if r.returncode != 0:
        return []
    return json.loads(r.stdout or "{}").get("assets") or []


def download(repo, tag, name, dest_dir):
    r = fs._gh(repo, "release", "download", tag, "-p", name, "-D", dest_dir, "--clobber", check=False)
    p = os.path.join(dest_dir, name)
    return p if r.returncode == 0 and os.path.exists(p) else None


def get_state(name, default):
    with tempfile.TemporaryDirectory() as td:
        p = download(PRIMARY_REPO, "accum-state", name, td)
        if not p:
            return default
        try:
            return json.load(open(p))
        except ValueError:
            return default


def put_state(name, obj):
    with tempfile.TemporaryDirectory() as td:
        p = os.path.join(td, name)
        json.dump(obj, open(p, "w"), separators=(",", ":"))
        upload(PRIMARY_REPO, "accum-state", p)


def delete_release(repo, tag):
    return fs._gh(repo, "release", "delete", tag, "--yes", "--cleanup-tag", check=False).returncode == 0
