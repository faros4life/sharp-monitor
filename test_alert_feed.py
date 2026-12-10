"""alert_feed: cumulative merge never drops or erases, ids are stable, BM1 keeps every status, no amounts leak."""
import alert_feed as af


def test_merge_never_drops_and_fills_unknowns():
    old = [{"id": "a", "lane": "BM1", "result": None, "alert_utc": "1"},
           {"id": "gone", "lane": "12K", "result": "W", "alert_utc": "0"}]
    new = [{"id": "a", "lane": "BM1", "result": "L", "alert_utc": "1"},
           {"id": "b", "lane": "HR1", "result": None, "alert_utc": "2"}]
    out, added = af.merge(old, new)
    by = {e["id"]: e for e in out}
    assert set(by) == {"a", "gone", "b"} and added == 1
    assert by["a"]["result"] == "L"
    assert by["gone"]["result"] == "W"          # rolled out of the source: kept
    # a later None never erases a known value
    out2, _ = af.merge(out, [{"id": "a", "lane": "BM1", "result": None, "alert_utc": "1"}])
    assert {e["id"]: e for e in out2}["a"]["result"] == "L"


def test_ids_stable():
    assert af.aid("BM1", "g", "t") == af.aid("BM1", "g", "t") != af.aid("BM1", "g", "u")


def test_bm1_every_status_and_manual_placement():
    plays = [{"gd": ["e1", "total", "OVER"], "utc": "2026-12-06T08:50:06Z", "status": "switch_off", "game": "A @ B",
              "league": "NFL", "market": "total", "side": "OVER", "line": 36.5, "hr_price": -110},
             {"gd": ["e2", "moneyline", "San Jose Sharks"], "utc": "2026-12-10T00:30:42Z", "status": "to_bot",
              "game": "San Jose Sharks @ Los Angeles Kings", "league": "NHL", "market": "moneyline",
              "side": "San Jose Sharks", "line": None, "hr_price": 170}]
    placed = [{"action": "placed", "gd": ["e1", "total", "OVER"], "source": "manual", "venue": "hardrock",
               "line": 36.5, "net_dec": 1.9091}]
    out = af.bm1(plays, placed, {"e2|moneyline|San Jose Sharks": "L"})
    assert len(out) == 2
    assert out[0]["outcome"]["placed"] is True and out[0]["outcome"]["fire_status"] == "switch_off"
    assert out[1]["outcome"] == {"fire_status": "to_bot"} and out[1]["result"] == "L"


def test_hr1_unpushed_labelled_not_hidden():
    out = af.hr1([{"game": "X @ Y", "bet": "Under 131.5 (-110)", "alert_utc": "t", "kind": "tot",
                   "source": "pass_not_pushed", "hr_line": 131.5, "hr_price": -110}])
    assert len(out) == 1 and "NOT pushed" in out[0]["note"] and out[0]["market"] == "total"


def test_no_amount_fields():
    e = af.entry("BM1", ("k",), game="g")
    assert not any(w in k for k in e for w in ("stake", "amount", "risk", "dollar", "balance"))


def test_bm1_health_into_lane_errors():
    from datetime import datetime, timezone
    now = datetime(2026, 12, 10, 17, 0, tzinfo=timezone.utc)
    ok = {"updated_utc": "2026-12-10T16:46:41Z", "guard": "readable", "watching": 0}
    assert af.bm1_health(ok, now) is None
    assert "missing" in af.bm1_health(None, now)
    assert "stale" in af.bm1_health(dict(ok, updated_utc="2026-12-10T15:50:00Z"), now)
    assert "guard" in af.bm1_health(dict(ok, guard="UNREADABLE (pushes withheld)"), now)
    assert "0 Pinnacle" in af.bm1_health(dict(ok, watching=4, last_5min={"pinnacle_lines": 0}), now)
    assert af.bm1_health(dict(ok, watching=4, last_5min={"pinnacle_lines": 12}), now) is None


if __name__ == "__main__":
    for n, f in list(globals().items()):
        if n.startswith("test_"):
            f()
    print("ok")
