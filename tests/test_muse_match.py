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
