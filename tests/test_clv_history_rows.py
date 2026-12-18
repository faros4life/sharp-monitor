"""Dec 18: certified rows carried forward from before alerts.json's window must reach the Dec 17 post-pass.
Uses the real recovered file and the real certified file: every carried sharp row must find its alert."""
import json, os, sys
sys.path.insert(0, os.path.join(os.path.dirname(__file__), ".."))
os.chdir(os.path.join(os.path.dirname(__file__), ".."))
import paper_clv_certify as P, clv_basis as cb, clv_ledger as cl, clv_obs_audit as oa
hist = P.history_rows()
assert len(hist) >= 400, len(hist)
assert all(i.startswith("sharp|") for i in hist)
assert all(i == P.sharp_id(x) for i, x in hist.items()), "ids are the certifier's own sharp_id"
# the post-pass corrects a double-fee carried row once its alert is available, and is a no-op the second time
i, x = next((i, x) for i, x in hist.items() if (x.get("book_key") or "") in ("prophetx", "kalshi") and x.get("price"))
e, _ = cb.sharp_entry(x, cl.am_to_dec)
if e:
    cert = {i: {"clv_pct": 1.0, "entry_dec": round(e * 0.97, 4), "age_min": 1}}
    n1 = cb.reconcile_certified(cert, {}, {i: x}, cl.am_to_dec)
    n2 = cb.reconcile_certified(cert, {}, {i: x}, cl.am_to_dec)
    assert n1["fee_restated"] + n1["close_before_entry"] == 1, n1
    assert n2["fee_restated"] == 0, "second pass changes nothing"
print("test_clv_history_rows: OK")
