"""Dec 17: the Muse match pairs venue codes with full team names, book names with venue keys, and several fills with one
Muse bet - and still refuses a different line or side."""
import os, sys
sys.path.insert(0, os.path.join(os.path.dirname(__file__), ".."))
import executed_clv as X
M = [{"event_et": "2026-11-01", "placed": "2026-11-01", "book": "Novig", "game": "Boston Celtics @ Orlando Magic", "bet": "Boston Celtics -5.5"},
     {"event_et": "2026-11-02", "placed": "2026-11-02", "book": "ProphetX", "game": "Memphis at Navy", "bet": "Over 66.5"}]
ours = [{"day": "2026-11-01", "venue": "novig.us", "game": "Boston Celtics @ Orlando Magic", "bet": "BOS -5.5"},
        {"day": "2026-11-02", "venue": "prophetx", "game": "Memphis at Navy", "bet": "over 66.5"},
        {"day": "2026-11-02", "venue": "prophetx", "game": "Memphis at Navy", "bet": "over 66.5"},     # second fill, same bet
        {"day": "2026-11-02", "venue": "prophetx", "game": "Memphis at Navy", "bet": "under 66.5"},    # other side
        {"day": "2026-11-01", "venue": "novig.us", "game": "Boston Celtics @ Orlando Magic", "bet": "BOS -6.5"},  # other line
        {"day": "2026-11-01", "venue": "hardrockbet", "game": "Boston Celtics @ Orlando Magic", "bet": "BOS -5.5"}]  # other book
r = X._match(ours, M)
assert [r[i] for i in range(6)] == [0, 1, 1, None, None, None], r
print("test_muse_match: OK")


def test_codes_not_prefixes():
    import executed_clv as xc
    assert xc.same_bet("NSH", "Nashville Predators ML", "Nashville Predators @ Vancouver Canucks")
    assert xc.same_bet("FLA -1.5", "Florida Panthers -1.5", "Florida Panthers @ Detroit Red Wings")
    assert xc.same_bet("WSH +1.5", "Washington Capitals +1.5", "Washington Capitals @ Dallas Stars")
    assert xc.same_bet("STL -1.5", "St. Louis Blues -1.5", "Winnipeg Jets @ St. Louis Blues")
    assert xc.same_bet("UNM -7.5", "New Mexico Lobos -7.5", "New Mexico @ Wyoming")
    assert xc.same_bet("UMES +31.5", "Maryland-Eastern Shore Hawks +31.5", "Maryland-Eastern Shore @ DePaul")
    # still refused: different line, different team at a different sign, other side's moneyline
    assert not xc.same_bet("Atlanta Falcons +3.5", "Atlanta Falcons +3", "Kansas City Chiefs at Atlanta Falcons")
    assert not xc.same_bet("UNM -7.5", "Wyoming Cowboys +7.5", "New Mexico @ Wyoming")
    assert not xc.same_bet("NSH", "Vancouver Canucks ML", "Nashville Predators @ Vancouver Canucks")


def test_two_muse_rows_same_bet():
    import executed_clv as xc
    mu = [{"event_et": "2026-12-01", "book": "Novig", "game": "A Bulls @ B Heat", "bet": "Under 220.5", "source": "Peter"},
          {"event_et": "2026-12-01", "book": "Novig", "game": "A Bulls @ B Heat", "bet": "Under 220.5", "source": "Bot (Lane 1)"}]
    o = [{"day": "2026-12-01", "venue": "novig.us", "game": "A Bulls @ B Heat", "bet": "under 220.5", "order_id": "x"},
         {"day": "2026-12-01", "venue": "novig.us", "game": "A Bulls @ B Heat", "bet": "under 220.5", "order_id": "x"},
         {"day": "2026-12-01", "venue": "novig.us", "game": "A Bulls @ B Heat", "bet": "under 220.5", "order_id": "y"}]
    assert xc._match(o, mu) == {0: 0, 1: 0, 2: 1}


def test_kalshi_phrasing_and_dates():
    import executed_clv as xc
    g = "Samford vs USC Upstate"
    assert xc.same_bet("NOT Samford wins by over 7.5 points", "South Carolina Upstate Spartans +7.5", g)
    assert not xc.same_bet("NOT Samford wins by over 7.5 points", "Samford Bulldogs +7.5", g)
    assert xc.same_bet("Las Vegas wins by over 3.5 points", "Las Vegas Raiders -3.5", "Los Angeles C vs Las Vegas")
    assert xc.same_bet("NOT Over 139.5 points", "Under 139.5", "Hawai'i vs Washington St.")
    assert not xc.same_bet("NOT Over 139.5 points", "Over 139.5", "Hawai'i vs Washington St.")
    mu = [{"event_et": "2026-11-18", "book": "Hard Rock", "game": "Chicago State Cougars @ UIC Flames", "bet": "Under 140.5"},
          {"event_et": "2026-12-05", "book": "Hard Rock", "game": "Chicago State Cougars @ UIC Flames", "bet": "Under 140.5"}]
    o = [{"day": "2026-11-20", "venue": "hardrockbet", "game": "Chicago State Cougars @ UIC Flames", "bet": "Under 140.5 (-110)"},
         {"day": "2026-11-27", "venue": "hardrockbet", "game": "Chicago State Cougars @ UIC Flames", "bet": "Under 140.5 (-110)"}]
    assert xc._match(o, mu) == {0: 0, 1: None}


test_codes_not_prefixes()
test_two_muse_rows_same_bet()
test_kalshi_phrasing_and_dates()
print("test_muse_match extra: OK")


def test_unsettled_is_not_missing():
    """Dec 18: Wizards @ Celtics Under 216.5 was in Muse's export with a blank status and was reported MISSING."""
    import sys, types, executed_clv as xc
    settled = {"rows": [{"placed": "2026-12-15", "event_et": "2026-12-15", "book": "Novig", "game": "A Bulls @ B Heat",
                         "bet": "Under 220.5", "source": "BM1"}]}
    pending = {"rows": [{"placed": "2026-12-16", "event_et": "2026-12-16 19:10", "book": "Novig", "status": "BLANK",
                         "game": "Washington Wizards @ Boston Celtics", "bet": "Under 216.5"}]}
    reg = types.ModuleType("registry")
    reg.read_json = lambda p, timeout=15: ({"holds/tracker_all_settled.json": settled,
                                            "holds/tracker_pending.json": pending}.get(p), None)
    old = sys.modules.get("registry"); sys.modules["registry"] = reg
    try:
        R = [{"day": "2026-12-15", "book": "novig.us", "game": "A Bulls @ B Heat", "bet": "under 220.5"},
             {"day": "2026-12-16", "book": "novig.us", "game": "Washington Wizards @ Boston Celtics", "bet": "Under 216.5"},
             {"day": "2026-12-16", "book": "novig.us", "game": "C Kings @ D Suns", "bet": "Over 230.5"}]
        out = xc.muse_match(R, [])
    finally:
        if old is not None:
            sys.modules["registry"] = old
    assert R[0]["muse"].startswith("matched")
    assert R[1]["muse"] == "IN MUSE TRACKER - NOT SETTLED (status BLANK)", R[1]["muse"]
    assert R[2]["muse"] == "MISSING FROM MUSE TRACKER"
    assert "1 of 3 of our rows matched a settled Muse row" in out[0] and "1 of ours missing" in out[0] and "1 in Muse's tracker but NOT SETTLED" in out[0], out[0]
    assert any(l.strip().startswith("MUSE NOT SETTLED:") and "Wizards" in l for l in out)


test_unsettled_is_not_missing()
print("test_muse_match unsettled: OK")
