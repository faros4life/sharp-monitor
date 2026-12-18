"""Dec 18: a Novig MAIN-wallet fill (Peter's own wallet) is never tagged a bot fill by a game+side key match.
Measured: 4 BM1 manual plays (bot order unfilled -> Peter bet by hand on Novig) were in the AUTOMATED record."""
import os, sys
sys.path.insert(0, os.path.join(os.path.dirname(__file__), ".."))
import tracker_build as tb
assert tb.novig_main({"book": "Novig", "wallet": "main"}) is True
assert tb.novig_main({"book": "Novig", "wallet": "sub"}) is False
assert tb.novig_main({"book": "ProphetX"}) is False
src = open(os.path.join(os.path.dirname(__file__), "..", "tracker_build.py")).read()
# both source lines (open and settled rows) route main-wallet rows away from bot_match and a sticky prior "bot"
assert src.count("if novig_main(") == 2
i = src.index("if novig_main(b):"); j = src.index("else:", i)
assert "bot_match" not in src[i:j], "open main-wallet rows never use the key match"
i = src.index("if novig_main(s):"); j = src.index("else:", i)
assert "bot_match" not in src[i:j], "settled main-wallet rows never use the key match"
# the wallet travels on the row
assert src.count('"wallet": p.get("wallet")') == 1 and src.count('"wallet": r.get("wallet")') == 1
# the ledger's order-id join still runs afterwards and remains the only way a main-wallet fill becomes a bot fill
assert src.index("if novig_main(s):") < src.index('LOG["ledger_attr"] = ledger_attribution(bets)')
print("test_novig_main_wallet: OK")
