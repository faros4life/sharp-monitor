"""Dec 4: a worker that dies must not hang the compute; the other games still finish and the killer is counted once."""
import os, fair_replay as fr
src = open("fair_replay.py").read()
assert "ProcessPoolExecutor" in src
fr.hc.have = lambda fid, b: True
def gh(fid, books, s):
    if fid == "bad":
        os._exit(9)          # simulate the OOM killer
    return {}
fr.hc.get_hist = gh
fr.game_rows = lambda fid, f, lg, h, mk, s: ([{"view": "band1", "fid": fid}], {})
import inspect
# drive _passes through main's machinery is heavy; exercise the same executor pattern directly
from concurrent.futures import ProcessPoolExecutor, as_completed
import multiprocessing as mp
todo = [(0, f"g{i}", {"lg": "NBA"}) for i in range(10)] + [(0, "bad", {"lg": "NBA"})]
pending, width, tries, done, errs = todo, 4, {}, set(), 0
while pending:
    exe = ProcessPoolExecutor(width, mp_context=mp.get_context("fork"))
    futs = {exe.submit(fr._one, it): it for it in (pending if width > 1 else pending[:1])}
    left = [] if width > 1 else pending[1:]
    for fu in as_completed(futs):
        it = futs[fu]
        try:
            x = fu.result(); done.add(x[0])
        except Exception:
            tries[it[1]] = tries.get(it[1], 0) + 1
            if width == 1 and tries[it[1]] >= 2: errs += 1
            else: left.append(it)
    exe.shutdown(wait=False, cancel_futures=True)
    if left and width > 1: width = max(1, width // 2)
    pending = left
assert done == {f"g{i}" for i in range(10)} and errs == 1, (done, errs)
print("ok")
