"""Dec 4: shard results round-trip through (fake) Gmail, chunked, newest complete upload wins, foreign mail ignored."""
import os, email, fair_replay as fr
os.environ.update(GMAIL_ADDRESS="bot@x.com", GMAIL_APP_PASSWORD="p", REPLAY_PER_LEAGUE="300")
BOX = []
class S:
    def __init__(self, *a, **k): pass
    def __enter__(self): return self
    def __exit__(self, *a): pass
    def login(self, *a): pass
    def sendmail(self, f, t, raw): BOX.append(raw.encode() if isinstance(raw, str) else raw)
class I:
    def __init__(self, *a, **k): pass
    def login(self, *a): pass
    def select(self, *a, **k): return "OK", [b""]
    def logout(self): pass
    def uid(self, cmd, *a):
        if cmd == "SEARCH":
            return "OK", [b" ".join(str(i).encode() for i in range(len(BOX)))]
        m = email.message_from_bytes(BOX[int(a[0])])
        if "HEADER" in a[1]:
            return "OK", [(b"", f"Subject: {m['Subject']}\r\nFrom: {m['From']}\r\n\r\n".encode())]
        return "OK", [(b"", BOX[int(a[0])])]
fr.smtplib.SMTP_SSL = S
import imaplib; imaplib.IMAP4_SSL = I
fr.CHUNK = 1000                     # force several parts
big = {"rows": [{"x": "y" * 50, "i": i} for i in range(400)], "prints": {"f": {("v", "t", "s", 1.5): [(1, 2)]}},
       "games": 3, "nopin": 0, "errs": 0, "nodl": 0, "stopped": False, "vdiag": {}, "n": 3}
import random; random.seed(1)
big["rows"] += [{"r": random.random()} for _ in range(300)]     # incompressible -> multi-part
fr._shard_send(0, 2, {**big, "games": 1})
import time; time.sleep(1.1)
fr._shard_send(0, 2, big)            # newer upload of shard 0 wins
assert dict(fr._shard_load(2, want_blobs=False)) == {0: None}
fr._shard_send(1, 2, {**big, "games": 5})
BOX.append(b"Subject: Bets fair-replay shard 20261020-300-2 1 99999999999999 0 1\r\nFrom: evil@y.com\r\n\r\nx")
got = dict(fr._shard_load(2))
assert sorted(got) == [0, 1] and got[0]["games"] == 3 and got[1]["games"] == 5, {k: v["games"] for k, v in got.items()}
assert ("v", "t", "s", 1.5) in got[0]["prints"]["f"]
print("ok", len(BOX), "emails")
