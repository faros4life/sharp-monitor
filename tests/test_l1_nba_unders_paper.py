"""Dec 18, 2:20 PM (Peter): pause automated Lane 1 NBA Unders; continue paper tracking; leave everything else."""
import os, subprocess, sys
ROOT = os.path.join(os.path.dirname(os.path.abspath(__file__)), "..")
sys.path.insert(0, ROOT)
os.environ.pop("EXEC_L1_NBA_UNDERS_PAPER", None)
import executor as ex
assert ex.L1_NBA_UNDERS_PAPER is True, "default: paused"
u = {"sport": "NBA", "game": "Orlando Magic @ Brooklyn Nets", "bet": "Under 214.5", "source": "rules"}
o = dict(u, bet="Over 214.5")
nfl = dict(u, sport="NFL", game="Atlanta Falcons @ Cleveland Browns", bet="Under 36.5")
sp = dict(u, bet="Orlando Magic -3.5")
assert ex.l1_nba_under(u) and not ex.l1_nba_under(o) and not ex.l1_nba_under(nfl) and not ex.l1_nba_under(sp)
R = lambda p, lane=None: {"play": p, "live": ({"lane": lane} if lane else {})}
assert ex.l1_nba_unders_paper(R(u)), "Lane 1 NBA under -> paper"
for x in (R(o), R(nfl), R(sp), R(u, "board"), R(u, "bm1"), R(u, "12k"), R(u, "dogs")):
    assert not ex.l1_nba_unders_paper(x), x
# every order entry refuses it before anything is sent
src = open(os.path.join(ROOT, "executor.py")).read()
lo = src.index("def live_order(")
assert src.index("if l1_nba_unders_paper(r):", lo) < src.index("POSITIONS_BLOCK", lo), "first gates of live_order"
rb = src.index("def rest_bid(")
assert 0 < src.index("if l1_nba_unders_paper(r):", rb) - rb < 3000, "rest_bid guard"
assert "elif ok and L1_NBA_UNDERS_PAPER and l1_nba_under(p):" in src, "the Lane 1 decision marks it not-live"
r = ex.rest_bid(R(u)) if hasattr(ex, "rest_bid") else None
assert r == {"status": "refused", "reason": ex.L1_NBA_UNDERS_PAPER_WHY}, r
# only "off" re-arms
off = subprocess.run([sys.executable, "-c", "import executor as ex; print(ex.L1_NBA_UNDERS_PAPER)"], cwd=ROOT,
                     env=dict(os.environ, EXEC_L1_NBA_UNDERS_PAPER="off"), capture_output=True, text=True)
assert off.stdout.strip().endswith("False"), off.stdout[-200:] + off.stderr[-300:]
# the phone label calls it PAPER, never LIVE
import sharp_monitor as sm
lab = sm.phase1_label({"book": "prophetx", "kind": "tot", "text": "Under 214.5 at ProphetX", "price": -105}, "NBA", "A", 600, False, False)
assert lab[0] is False and lab[1][0].startswith("Lane 1 NBA unders paused"), lab
for w in ("executor-dry-run.yml", "sharp-monitor.yml"):
    assert "EXEC_L1_NBA_UNDERS_PAPER: ${{ vars.EXEC_L1_NBA_UNDERS_PAPER || 'on' }}" in open(os.path.join(ROOT, ".github/workflows", w)).read(), w
print("test_l1_nba_unders_paper: OK")
