"""other_sports.py: competition filter and settlement grading (Dec 5)."""
import os
import sys

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
import other_sports as os_


def test_keep_tennis():
    assert os_.keep("TENNIS", {"categoryName": "ATP", "tournamentName": "Shanghai, China"})
    assert os_.keep("TENNIS", {"categoryName": "WTA", "tournamentName": "Wuhan, China"})
    assert not os_.keep("TENNIS", {"categoryName": "Challenger", "tournamentName": "Orleans, France"})
    assert not os_.keep("TENNIS", {"categoryName": "WTA 125K", "tournamentName": "Angers, France"})
    assert not os_.keep("TENNIS", {"categoryName": "ITF Men", "tournamentName": "M15"})
    assert not os_.keep("TENNIS", {"categoryName": "ATP", "tournamentName": "Shanghai, China, Doubles"})


def test_keep_soccer_and_mma():
    assert os_.keep("SOCCER", {"categoryName": "England", "tournamentName": "Premier League"})
    assert not os_.keep("SOCCER", {"categoryName": "Russia", "tournamentName": "Premier League"})
    assert not os_.keep("SOCCER", {"categoryName": "England", "tournamentName": "Premier League 2"})
    assert os_.keep("SOCCER", {"categoryName": "International Clubs", "tournamentName": "UEFA Champions League"})
    assert not os_.keep("SOCCER", {"categoryName": "International Clubs", "tournamentName": "UEFA Youth League"})
    assert not os_.keep("SOCCER", {"categoryName": "England", "tournamentName": "Premier League, Women"})
    assert os_.keep("MMA", {"categoryName": "UFC", "tournamentName": "UFC 320"})
    assert not os_.keep("MMA", {"categoryName": "PFL", "tournamentName": "PFL Europe"})


def test_grade_from_scores():
    soc = {"scores": {"periods": {"result": {"participant1Score": 4, "participant2Score": 1},
                                  "fulltime": {"participant1Score": 3, "participant2Score": 1}}}}
    ten = {"scores": {"periods": {"result": {"participant1Score": 2, "participant2Score": 1}}}}
    S = lambda **k: dict({"league": "SOCCER", "entry_dec_after_fee": 2.0}, **k)
    # soccer uses the 90-minute score (3-1), never the extra-time "result" (4-1)
    assert os_.grade(S(market="totals", side="Over", line=3.5), soc) == 1.0
    assert os_.grade(S(market="totals", side="Under", line=3.5), soc) == -1.0
    assert os_.grade(S(market="totals", side="Over", line=4.0), soc) == 0.0
    assert os_.grade(S(market="spreads", side="1", line=-2.0), soc) == 0.0
    assert os_.grade(S(market="spreads", side="2", line=1.5), soc) == -1.0
    # quarter lines: -1.75 on a 2-goal win = half win at -1.5, half push at -2.0 -> +0.5
    assert abs(os_.grade(S(market="spreads", side="1", line=-2.25), soc) - (-0.5)) < 1e-9
    assert abs(os_.grade(S(market="spreads", side="1", line=-1.75), soc) - 0.5) < 1e-9
    assert abs(os_.grade(S(market="totals", side="Over", line=3.75), soc) - 0.5) < 1e-9     # 4 goals: half win
    assert abs(os_.grade(S(market="totals", side="Under", line=3.75), soc) - (-0.5)) < 1e-9  # ...half loss
    T = lambda **k: dict({"league": "TENNIS", "entry_dec_after_fee": 1.8, "line": None}, **k)
    assert abs(os_.grade(T(market="moneyline", side="1"), ten) - 0.8) < 1e-9
    assert os_.grade(T(market="moneyline", side="2"), ten) == -1.0
    assert os_.grade(T(market="totals", side="Over", line=2.5), ten) > 0
    assert os_.grade(T(market="moneyline", side="1"), {"scores": {"periods": {}}}) is None
    assert os_.grade(T(market="moneyline", side="1"), None) is None

if __name__ == "__main__":
    n = 0
    for f in (test_keep_tennis, test_keep_soccer_and_mma, test_grade_from_scores):
        f()
        n += 1
        print(f"  PASS  {f.__name__}")
    print(f"{n} passed, 0 failed")
