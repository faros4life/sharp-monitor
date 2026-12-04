"""Read-only: why does a ProphetX position repeat in NEW POSITIONS? Prints COUNTS only."""
import hashlib, balances as b, executor as ex, px_live
b.prophetx()
tr = b.PX_OPEN.get("trades") or []
ids = [t.get("id") for t in tr]
print("px open trades:", len(tr), "distinct ids:", len(set(map(str, ids))), "missing ids:", sum(i in (None, "") for i in ids))
print("trade keys:", sorted(set(k for t in tr for k in t)))
toks = ["xmf" + hashlib.sha1(f"ProphetX|trade|{i}".encode()).hexdigest()[:12] for i in ids]
M = ex.imap_open()
try:
    print("tokens found in All Mail:", sum(bool(ex.gsearch(M, t)) for t in toks), "of", len(toks))
    print("subject 'Bets new positions' in All Mail:", len(ex.gsearch(M, "subject:(Bets new positions)")))
    print("xmfseed in All Mail:", len(ex.gsearch(M, "xmfseed")))
    for box in ('"[Gmail]/Trash"', '"[Gmail]/Sent Mail"'):
        M.select(box, readonly=True)
        print(box, "tokens:", sum(bool(ex.gsearch(M, t)) for t in toks),
              "'Bets new positions' msgs:", len(ex.gsearch(M, "subject:(Bets new positions)")))
finally:
    ex.imap_close(M)
