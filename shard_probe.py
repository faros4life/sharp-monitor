"""Read-only: why can't the merge find the shard emails? Counts only."""
import imaplib, os
u, p = os.environ["GMAIL_ADDRESS"], os.environ["GMAIL_APP_PASSWORD"]
M = imaplib.IMAP4_SSL("imap.gmail.com"); M.login(u, p)
for box in ('"[Gmail]/All Mail"', '"[Gmail]/Sent Mail"', 'INBOX', '"[Gmail]/Spam"', '"[Gmail]/Trash"'):
    t, _ = M.select(box, readonly=True)
    def n(*q):
        try:
            t, d = M.uid("SEARCH", *q); return len(d[0].split()) if t == "OK" and d and d[0] else 0
        except Exception as x: return type(x).__name__
    print(box, t, "SUBJECT fair-replay shard:", n(None, "SUBJECT", '"fair-replay shard"'),
          "| raw shard newer_than:1d:", n("X-GM-RAW", '"shard newer_than:1d"'),
          "| bounces 1d:", n("X-GM-RAW", '"from:mailer-daemon newer_than:1d"'),
          "| FAIR-VALUE REPLAY 1d:", n("X-GM-RAW", '"FAIR-VALUE REPLAY newer_than:1d"'))
M.logout()
