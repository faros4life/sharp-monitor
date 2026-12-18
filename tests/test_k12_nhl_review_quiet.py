#!/usr/bin/env python3
"""Dec 18 (Peter): 12K NHL is paper only - the puck-line review is logged, never sent to Telegram."""
import os
src = open(os.path.join(os.path.dirname(os.path.dirname(os.path.abspath(__file__))), "k12_nhl_pl_track.py")).read()
i = src.index("for n in REVIEW:")
blk = src[i:i + 1600]
assert 'if getattr(ex, "K12_NHL_PAPER", True):' in blk, "paper gate missing"
assert blk.index("K12_NHL_PAPER") < blk.index("ex.tg("), "the gate must come before the Telegram send"
assert "continue" in blk[blk.index("K12_NHL_PAPER"):blk.index("ex.tg(")], "paper path must skip the send"
os.environ.pop("EXEC_12K_NHL_PAPER", None)
import sys
sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
import executor as ex
assert ex.K12_NHL_PAPER is True, "NHL paper must be the default"
print("test_k12_nhl_review_quiet: OK")
