#!/usr/bin/env python3
"""ACCUMULATION - store the order-book capture a liquidity-monitor run wrote (liquidity_monitor._accum_write) in the
accum-run-YYYYMMDD release of the private registry. Runs as its OWN continue-on-error step after the monitor and its
commit: whatever happens here cannot change an alert, a state file or the executor wake. Counts and bytes only."""
import glob
import os
import sys

import accum_store as st

d = sys.argv[1] if len(sys.argv) > 1 else "accum_out"
files = sorted(glob.glob(os.path.join(d, "*.jsonl.gz")))
ok = 0
for p in files:
    day = os.path.basename(p).rsplit("-", 1)[-1][:8]          # ...-YYYYMMDDTHHMMSSZ.jsonl.gz -> YYYYMMDD
    try:
        st.upload(st.PRIMARY_REPO, f"accum-run-{day}", p, clobber=False)
        ok += 1
    except Exception as x:
        print(f"ACCUMULATION upload failed for one file ({type(x).__name__}) - capture data only; monitor unaffected")
print(f"ACCUMULATION upload: {ok} of {len(files)} file(s) stored ({sum(os.path.getsize(p) for p in files) / 1e6:.2f} MB)")
