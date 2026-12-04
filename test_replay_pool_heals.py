"""Dec 4: compute workers are SPAWNED with a memory cap and the mkmap; a spawned worker runs _one cleanly."""
import multiprocessing as mp
from concurrent.futures import ProcessPoolExecutor
import fair_replay as fr
src = open("fair_replay.py").read()
assert 'get_context("spawn")' in src and "initializer=_winit" in src and "re-running" in src
if __name__ == "__main__":
    with ProcessPoolExecutor(2, mp_context=mp.get_context("spawn"), initializer=fr._winit, initargs=(4.5, {"a": 1})) as ex:
        out = list(ex.map(fr._one, [(0, "no-such-fixture", {"lg": "NBA"})] * 3))
    assert all(o[0] == "no-such-fixture" and o[3] in (False, True) for o in out), out
    print("ok", out[0][2])
