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


def test_settlement_units():
    sd = {"markets": {"101": {"outcomes": {"101": {"players": {"0": {"result": "WIN"}}},
                                           "102": {"players": {"0": {"result": "LOSE"}}}}},
                      "1056": {"outcomes": {"1056": {"players": {"0": {"result": "HALFWIN"}}}}}}}
    assert os_.result_of(sd, 101, 101) == "WIN"
    assert os_.result_of(sd, "101", "102") == "LOSE"
    assert os_.result_of(sd, 999, 1) is None
    assert abs(os_.units("WIN", 2.1) - 1.1) < 1e-9
    assert abs(os_.units("HALFWIN", 1.9) - 0.45) < 1e-9
    assert os_.units("HALFLOSS", 1.9) == -0.5
    assert os_.units("LOSE", 1.9) == -1.0
    assert os_.units("PUSH", 1.9) == 0.0
    assert os_.units("UNDECIDED", 1.9) is None
    assert os_.units(None, 1.9) is None


if __name__ == "__main__":
    n = 0
    for f in (test_keep_tennis, test_keep_soccer_and_mma, test_settlement_units):
        f()
        n += 1
        print(f"  PASS  {f.__name__}")
    print(f"{n} passed, 0 failed")
