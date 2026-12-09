#!/usr/bin/env python3
"""Dec 9 (Peter: "ok lets follow and report back to me"): the Liquidity Overs $25-50k paper split. Pure, synthetic rows."""
import splits as sp


def a(t, side="OVER", money=30000, book="novig", league="NBA", market="total", teams=("A", "B"), start="2026-12-10T00:00:00Z",
      game="A vs B: Total Points", **kw):
    return dict(alerted_utc=t, side=side, new_money=money, book=book, league=league, market=market, teams=list(teams),
                start_utc=start, game=game, **kw)


def t_rules():
    rows = [a("2026-12-09T15:00:00Z"),                                              # qualifies
            a("2026-12-09T15:05:00Z", book="kalshi", game="A at B"),                # same game, later, other venue: once
            a("2026-12-09T15:00:00Z", teams=("C", "D"), game="C vs D", money=60000),  # first print 60k: not this band
            a("2026-12-09T15:10:00Z", teams=("C", "D"), game="C vs D", money=30000),  # later 30k on that game: still out
            a("2026-12-09T15:00:00Z", teams=("E", "F"), game="E vs F", side="UNDER"),  # under: out
            a("2026-12-09T15:00:00Z", teams=("G", "H"), game="G vs H", book="polymarket"),  # Polymarket Global: out
            a("2026-12-09T15:00:00Z", teams=("I", "J"), game="I vs J", market="spread"),     # not a total: out
            a("2026-12-09T15:00:00Z", teams=("K", "L"), game="K vs L", league="TENNIS"),     # league: out
            a("2026-12-09T15:00:00Z", teams=("M", "N"), game="M vs N", league="NCAAB", book="prophetx"),  # NCAAB: in
            a("2026-12-09T15:00:00Z", teams=("O", "P"), game="O vs P", artifact=True),      # artifact: out
            a("2026-12-09T15:00:00Z", teams=("Q", "R"), game="Q vs R", money=50000)]        # 50k is the next band: out
    keys = sp.liq_overs_keys(rows)
    got = sorted(k[0] for k in keys)
    assert got == ["a vs b: total points", "m vs n"], got


def t_wired():
    ids = [x[0] for x in sp.LIQ]
    assert "liq_overs" in ids and sp.LIQ_START["liq_overs"] == "2026-12-09T14:40:00Z"
    assert sp.LIQ_EXTRA_POOL == {"liq_overs"}            # only this split reads the extra feed; the others are unchanged
    assert set(sp.LIQ_OVERS_BOOKS) == {"kalshi", "novig", "prophetx"}


for f in (t_rules, t_wired):
    f()
print("liq overs split tests: OK")
