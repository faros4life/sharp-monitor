"""Dec 17: ProphetX get_trades is a rolling ~60-day window; the archive keeps every trade ever seen."""
import os, sys
sys.path.insert(0, os.path.join(os.path.dirname(__file__), ".."))
import px_settled_fees as P
store = {}
class R:
    @staticmethod
    def read_json(path, timeout=15):
        return (store.get(path), "ok") if path in store else (None, "http 404")
    @staticmethod
    def put_json(path, obj, message=""):
        store[path] = obj; return True
sys.modules["registry"] = R
old = [{"id": 1, "matched_at": "2026-10-18T11:00:00Z", "fee": 0}, {"id": 2, "matched_at": "2026-11-01T00:00:00Z", "fee": 0}]
assert len(P.archive_merge(old)) == 2
now = [{"id": 2, "matched_at": "2026-11-01T00:00:00Z", "fee": 1}, {"id": 3, "matched_at": "2026-12-10T00:00:00Z", "fee": 0.36}]
out = P.archive_merge(now)
assert [t["id"] for t in out] == [1, 2, 3], "a trade the venue dropped is kept"
assert next(t for t in out if t["id"] == 2)["fee"] == 1, "the venue's current copy wins"
store.clear()
class Bad(R):
    @staticmethod
    def read_json(path, timeout=15):
        return None, "http 500"
sys.modules["registry"] = Bad
assert P.archive_merge(now) == now and not store, "unreadable archive: nothing written"
print("test_px_archive: OK")
