#!/usr/bin/env python3
"""Dec 7: the per-play budget matcher missed 2 of 111 DOGS rows against their main-feed twins - a neutral-site title
game listed home/away both ways (Indiana @ UCLA / UCLA Bruins @ Indiana Hoosiers) and "Miami Florida" vs "Miami
Hurricanes". Both are joined now; the home-and-home rule is unchanged. Offline, no orders."""
import sys

import executor as ex
import review_integration as ri

OK, BAD = [], []


def ck(name, got, want=True):
    (OK if got == want else BAD).append(name)
    print(("  ok   " if got == want else "  FAIL ") + name + ("" if got == want else f": got {got!r} want {want!r}"))


K = lambda lg, g, m, s: ri.key_from_registry(f"{lg}|{g}|{m}|{s}")   # noqa: E731


def matcher(play_start, legs_and_starts):
    rows = [{"key": k, "start_utc": st} for k, st in legs_and_starts]
    return ex._unit_ledger_matcher({"start_utc": play_start}, rows)


# --- neutral site: same day, home/away flipped -------------------------------------------------------
LEG = K("NCAAF", "UCLA Bruins @ Indiana Hoosiers", "side", "Indiana Hoosiers")
fn = matcher("2026-12-07T01:00:00Z", [(LEG, "2026-12-07T01:00:00Z")])
ck("Big Ten title: 'Indiana @ UCLA' Indiana = 'UCLA Bruins @ Indiana Hoosiers' Indiana, same day -> ONE play",
   fn({"key": LEG}, K("NCAAF", "Indiana @ UCLA", "side", "Indiana")))
ck("...the other side of that game is NOT the same play",
   fn({"key": LEG}, K("NCAAF", "Indiana @ UCLA", "side", "UCLA")), False)
ck("...a total on it is a different market", fn({"key": LEG}, K("NCAAF", "Indiana @ UCLA", "total", "OVER")), False)
fn2 = matcher("2026-12-08T01:00:00Z", [(LEG, "2026-12-07T01:00:00Z")])
ck("flipped listing on a DIFFERENT day is not joined (that is a home-and-home)",
   fn2({"key": LEG}, K("NCAAF", "Indiana @ UCLA", "side", "Indiana")), False)
fn3 = matcher("2026-12-07T01:00:00Z", [])
ck("flipped listing with the leg's day UNREAD: old answer kept (not joined)",
   fn3({"key": LEG, "placed_utc": "2026-12-06T20:00:00Z"}, K("NCAAF", "Indiana @ UCLA", "side", "Indiana")), False)
ck("plain call without a read day: home-and-home rule unchanged",
   ex._ledger_same_play(K("NHL", "Colorado Avalanche @ Dallas Stars", "total", "OVER"),
                        K("NHL", "Dallas Stars @ Colorado Avalanche", "total", "OVER")), False)
H = K("NHL", "Colorado Avalanche @ Dallas Stars", "total", "OVER")
fn4 = matcher("2026-12-08T01:00:00Z", [(H, "2026-12-07T01:00:00Z")])
ck("NHL home-and-home on consecutive nights stays two plays",
   fn4({"key": H}, K("NHL", "Dallas Stars @ Colorado Avalanche", "total", "OVER")), False)

# --- Miami ------------------------------------------------------------------------------------------
W = K("NCAAF", "Wake Forest Demon Deacons @ Miami Hurricanes", "side", "Wake Forest Demon Deacons")
fn5 = matcher("2026-12-06T01:00:00Z", [(W, "2026-12-06T01:00:00Z")])
ck("ACC title: 'Wake Forest @ Miami Florida' Wake = 'Wake Forest Demon Deacons @ Miami Hurricanes' Wake",
   fn5({"key": W}, K("NCAAF", "Wake Forest @ Miami Florida", "side", "Wake Forest")))
ck("'Miami Florida' = 'Miami Hurricanes' = 'Miami (FL)'",
   ex._ledger_team_eq("Miami Florida", "Miami Hurricanes", "NCAAF") and ex._ledger_team_eq("Miami (FL)", "Miami Hurricanes", "NCAAF"))
ck("'Miami Florida' is NOT Miami (OH) / RedHawks",
   ex._ledger_team_eq("Miami Florida", "Miami (OH)", "NCAAF") or ex._ledger_team_eq("Miami Florida", "Miami RedHawks", "NCAAF"), False)
ck("bare 'Miami' still is not 'Miami (OH)'", ex._ledger_team_eq("Miami", "Miami (OH)", "NCAAF"), False)
ck("'Florida' alone is still the Gators, not Miami", ex._ledger_team_eq("Florida", "Miami Florida", "NCAAF"), False)
ck("NBA 'Miami Heat' unchanged", ex._ledger_team_eq("Miami", "Miami Heat", "NBA"))

print(f"\n{len(OK)} passed, {len(BAD)} failed")
sys.exit(1 if BAD else 0)
