"""Dec 12 (Peter: "Why am I getting MISSED ALERT ..."). The 12K and BM1 play caps counted every play TWICE: the ledger
pass added both "12k|NHL|x" and "NHL|x" to the counted set, so 3 NHL plays read 6/6 and the 4th-6th were refused.
Reproduces today's registry: three placed NHL 12K resting bids, prefixed keys, one leg each."""
import executor as ex


def _row(key, src, oid, ts="2026-12-12T13:06:04Z"):
    return {"key": key, "source": src, "decided_utc": ts,
            "live_rest": {"status": "placed", "order_id": oid, "book": "novig", "asked_stake": 100.0}}


def _reset():
    ex.k12v2_loss_ok = lambda league=None: (True, "ok")   # the $1,000 loss stop has its own tests
    ex._unit_ledger_mode = lambda: "on"
    for d in (ex.K12, ex.K12N, ex.BM1):
        d.update(risk=0.0, keys=set(), known=True)


def test_three_nhl_plays_count_three():
    _reset()
    now = ex.datetime.now(ex.lm.ET).strftime("%Y-%m-%dT%H:%M:%S")
    rows = [_row("12k|NHL|Florida vs Detroit|side|Florida", "12k", "o1", now),
            _row("12k|NHL|Vancouver vs Los Angeles|side|Los Angeles", "12k", "o2", now),
            _row("12k|NHL|Winnipeg vs Minnesota|side|Minnesota", "12k", "o3", now),
            _row("12k|NFL|Los Angeles C vs Las Vegas|side|Las Vegas", "12k", "o4", now)]
    ex._account_rows(rows, {}, {}, set(), {}, {})
    assert len(ex.K12N["keys"]) == 3, ex.K12N["keys"]
    assert len(ex.K12["keys"]) == 1, ex.K12["keys"]
    ok, why = ex.k12_gate(100, "NHL|Anaheim vs Buffalo|side|Buffalo", "NHL")
    assert ok, why
    assert "3/" in why, why
    # a retry of a play already on file is not a new play, in either key form
    ok2, _ = ex.k12_gate(100, "12k|NHL|Florida vs Detroit|side|Florida", "NHL")
    assert ok2


def test_cap_still_refuses_the_seventh():
    _reset()
    ex.K12["keys"] = {f"NFL|g{i}|side|x" for i in range(6)}
    ok, why = ex.k12_gate(100, "NFL|g7|side|x", "NFL")
    assert not ok and "play cap" in why and "cap 6" in why, why


def test_nhl_cap_is_15():
    """Dec 12, 12:33 PM (Peter: "Make it 15"): NHL 15 games, NFL stays 6."""
    _reset()
    assert ex.K12_NHL_MAX_PLAYS == 15
    ex.K12N["keys"] = {f"NHL|g{i}|side|x" for i in range(14)}
    ok, why = ex.k12_gate(50, "NHL|g15|side|x", "NHL")
    assert ok, why
    ex.K12N["keys"].add("NHL|g15|side|x")
    ok, why = ex.k12_gate(50, "NHL|g16|side|x", "NHL")
    assert not ok and "cap 15" in why, why


def test_bm1_one_play_two_rows_counts_once():
    _reset()
    now = ex.datetime.now(ex.lm.ET).strftime("%Y-%m-%dT%H:%M:%S")
    rows = [_row("bm1|NHL|Nashville @ Vancouver|side|Nashville", "bm1", "b1", now),
            _row("NHL|Nashville @ Vancouver|side|Nashville", "bm1", "b2", now)]
    ex._account_rows(rows, {}, {}, set(), {}, {})
    assert len(ex.BM1["keys"]) == 1, ex.BM1["keys"]


if __name__ == "__main__":
    test_three_nhl_plays_count_three(); print("ok three NHL plays count 3, a 4th is allowed")
    test_cap_still_refuses_the_seventh(); print("ok NFL's 7th is still refused")
    test_nhl_cap_is_15(); print("ok NHL cap 15")
    test_bm1_one_play_two_rows_counts_once(); print("ok BM1 one play counts once")
