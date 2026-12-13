"""Dec 13: novig_place refuses an off-grid price BEFORE dispatch (untransmitted), and sends an on-grid one."""
import book_live as bl
OK, BAD = [], []
def ck(n, c): (OK if c else BAD).append(n); print(("  ok   " if c else "  FAIL ") + n)
sent = []
bl.NOVIG_SUBMIT = True
bl.preflight = lambda *a, **k: (True, "")
bl._dispatch_token = lambda: "t"
bl._gh = lambda *a, **k: (sent.append(1) or (204, ""))
r = bl.novig_place("o1", 0.523, 20300, "x", None, "k")
ck("0.523 (the -110 alert) is refused before dispatch", r.get("status") == "refused" and not sent and "grid" in r.get("reason", ""))
for px in (0.52, 0.525, 0.505, 0.51, 0.335, 0.50):
    sent.clear(); r = bl.novig_place("o1", px, 20300, "x", None, "k")
    ck(f"{px} is on the grid and is dispatched", r.get("status") == "placed" and len(sent) == 1)
sent.clear(); r = bl.novig_place("o1", 0.5238, 20300, "x", None, "k")
ck("0.5238 is refused", r.get("status") == "refused" and not sent)
print(f"\n{len(OK)} passed, {len(BAD)} failed"); raise SystemExit(1 if BAD else 0)
