"""Dec 10 (Peter: "GO", item 2 - speed). The price probe starts in the background right after the Novig catalogue,
for every new play (a lone BM1 flag used to wait for the positions read and guards, then probe serially), and the bot
job no longer checks out the two moves.json files nobody in it reads. OFFLINE, source checks only."""
import ast
import glob
import os

HERE = os.path.dirname(os.path.abspath(__file__))
src = open(os.path.join(HERE, "executor.py")).read()
tree = ast.parse(src)
fns = {n.name: n for n in ast.walk(tree) if isinstance(n, ast.FunctionDef)}
main = fns["main"]
OK, BAD = [], []


def ok(name, cond, got=""):
    (OK if cond else BAD).append(name)
    print(("PASS  " if cond else "FAIL  ") + name + ("" if cond else f"   got: {got}"))


w = next((n for n in ast.walk(main) if isinstance(n, ast.FunctionDef) and n.name == "_warm_early"), None)
ok("the early warm helper exists inside main()", w is not None)
call = next(n for n in ast.walk(w) if isinstance(n, ast.Call) and isinstance(n.func, ast.Name) and n.func.id == "evaluate")
sig = [a.arg for a in fns["evaluate"].args.args]
args = {sig[i]: a for i, a in enumerate(call.args)}
ok("it passes pos, taken and held as None (positions are not read yet; no Gmail conflict search)",
   all(isinstance(args[k], ast.Constant) and args[k].value is None for k in ("pos", "taken", "held")))
ok("a warm failure cannot break the run", any(isinstance(n, ast.ExceptHandler) for n in ast.walk(w)))
i_mkt = src.index('MKT["evs"], MKT["mks"] = evs_by, mks_by_event')
i_start = src.index("_early = [_early_tp.submit(_warm_early, p) for p in new]")
i_pos = src.index('with perf("positions read (first attempt)")')
i_join = src.index('with perf("probe prefetch (early, joined)"')
i_old = src.index("PARALLEL PROBE PREFETCH")
i_serial = src.index('None if p.get("source") in ("rules", "lane2") else taken')
ok("started after the Novig catalogue is mapped", i_mkt < i_start)
ok("started BEFORE the venue positions read (runs alongside it)", i_start < i_pos)
ok("joined after the guards, before the Nov 11 prefetch and the serial loop", i_pos < i_join < i_old < i_serial)
ok("results discarded: futures are only waited on", "_f.result()" in src[i_join:i_old] and "= _f.result()" not in src[i_join:i_old])
ok("the pool is bounded and shut down", "ThreadPoolExecutor(max_workers=PREFETCH_WORKERS)" in src[i_start - 200:i_start]
   and "_early_tp.shutdown(wait=True)" in src[i_join:i_old])

y = open(os.path.join(HERE, ".github/workflows/executor-dry-run.yml")).read()
ok("checkout skips exactly the two moves.json files",
   "!/liquidity/moves.json" in y and "!/liquidity-extra/moves.json" in y and "sparse-checkout-cone-mode: false" in y
   and y.count("!/") == 2)
readers = sorted(os.path.basename(f) for f in glob.glob(os.path.join(HERE, "*.py"))
                 if "moves.json" in open(f, encoding="utf-8", errors="ignore").read()
                 and not os.path.basename(f).startswith("test_"))
ok("only liquidity_monitor reads moves.json (and the bot never calls its moves log)", readers == ["liquidity_monitor.py"],
   readers)

print(f"\n{len(OK)} passed, {len(BAD)} failed")
raise SystemExit(1 if BAD else 0)
