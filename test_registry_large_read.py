#!/usr/bin/env python3
"""registry.read_json over 1 MB (Dec 20): the contents API returns encoding "none" and empty content; the file must be
read through its git blob, and a failed blob read must return a reason, never data."""
import base64, json, os, sys
os.environ["REGISTRY_TOKEN"] = "x"
import registry as R

ok = fail = 0
def check(n, c):
    global ok, fail
    ok, fail = ok + bool(c), fail + (not c)
    print(("PASS " if c else "FAIL ") + n)

doc = {"a": 1}
enc = base64.b64encode(json.dumps(doc).encode()).decode()
calls = []
def fake(blob_status):
    def _c(method, url, body=None, timeout=20):
        calls.append(url)
        if "/git/blobs/" in url:
            return blob_status, ({"content": enc, "encoding": "base64"} if blob_status == 200 else {})
        if url.endswith("small.json"):
            return 200, {"content": enc, "encoding": "base64", "sha": "s1"}
        return 200, {"content": "", "encoding": "none", "sha": "abc", "size": 1177276}
    return _c

R._call = fake(200)
check("small file read from contents", R.read_json("small.json") == (doc, None) and not any("blobs" in u for u in calls))
calls.clear()
check("large file read via blob", R.read_json("prints/state.json") == (doc, None) and calls[-1].endswith("/git/blobs/abc"))
R._call = fake(500)
d, why = R.read_json("prints/state.json")
check("failed blob read returns a reason, no data", d is None and why == "blob http 500")
print(f"PASS {ok} FAIL {fail}")
sys.exit(1 if fail else 0)
