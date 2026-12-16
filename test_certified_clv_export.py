"""certified_clv_export: certified only on clv_ledger's headline basis; every other row kept with its reason."""
import certified_clv_export as ce

TRK = {"a": {"bet": "X -3", "book": "novig", "placed": "2026-12-01"},
       "b": {"bet": "Y -3", "book": "novig", "placed": "2026-12-02"},
       "c": {"bet": "Z -3", "book": "novig", "placed": "2026-12-03"},
       "d": {"bet": "W -3", "book": "novig", "placed": "2026-12-04"},
       "e": {"bet": "V ML", "book": "prophetx", "placed": "2026-12-05"}}
ST = {"bets": {"a": {"clv": 0.0312, "how": "own line", "snap": {}},
               "b": {"clv": 0.05, "how": "main -2.5 moved to -3", "snap": {}},
               "d": {"clv": 0.02, "how": "own line", "fixture_doubt": True, "snap": {}},
               "e": {"clv": None, "done": True, "why": "no game found", "snap": {}}},
      "fixtures": {}}


def test_rows():
    out = {r["tracker_key"]: r for r in ce.rows(TRK, ST)}
    assert len(out) == 5
    assert out["a"]["certified"] == "Y" and out["a"]["certified_clv_pct"] == 3.12
    assert out["b"]["certified"] == "N" and out["b"]["certified_clv_pct"] == "" and "same-line" in out["b"]["not_certified_reason"]
    assert out["c"]["not_certified_reason"] == "not in the CLV ledger"
    assert out["d"]["certified"] == "N" and "doubt" in out["d"]["not_certified_reason"]
    assert out["e"]["not_certified_reason"] == "no game found"
    assert not any(k in ce.COLS for k in ("stake", "to_pay", "profit"))


if __name__ == "__main__":
    test_rows()
    print("ok")
