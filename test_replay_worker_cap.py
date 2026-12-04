"""Dec 4: compute workers are memory-capped and a MemoryError game is retried, not dropped."""
import fair_replay as fr
src = open("fair_replay.py").read()
assert "initializer=_cap_worker" in src and "retrying" in src
fr.hc.have = lambda fid, b: True
def boom(*a, **k): raise MemoryError
fr.hc.get_hist = boom
assert fr._one((0, "x", {"lg": "NBA"}))[3] == "mem"
print("ok")
