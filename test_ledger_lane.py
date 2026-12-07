"""Dec 5: every ledger row names its lane, so per-lane CLV is possible going forward."""
src = open("executor.py").read()
i = src.index("def ledger_row(")
blk = src[i:src.index("\ndef ", i + 10)]   # the whole function (Dec 7: BM1 fields lengthened it)
assert '"lane": lv.get("lane")' in blk and '"lane_unit": lv.get("unit")' in blk
# a board/r1/lane2 row keeps its own lane; a bare live phase-1 row defaults to lane1
assert 'or ("lane1" if lv.get("go") and not lv.get("lane") else None)' in blk
print("ok")
