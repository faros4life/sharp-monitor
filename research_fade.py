#!/usr/bin/env python3
"""Pro-systems test #6 (registration research/REGISTRATION_2026-12-15_pro_systems.md + amendment A2): fade exchange
over-reaction. 0 Odds API credits (uses the snapshots already bought for the money research).

A2 trigger (Pinnacle is stored only at money-research snapshot times, so "Pinnacle did not move over the same window" is
replaced by "Kalshi now sits away from Pinnacle"): a Kalshi moneyline side's pre-game last price rises >= 5c versus its
last price at least 15 min earlier (first bucket to cross); at the next 10-minute snapshot time t (Pinnacle stored there),
Kalshi's price for that side is >= 3pp above Pinnacle's no-vig probability. Bet the OTHER side on Kalshi, priced at the
first Kalshi trade bucket at or after t (never the spike bucket itself, whose last print is the sweep's extreme), plus 1c
slippage and the taker fee. No favourites shorter than -150. Moneyline result from Kalshi settlement.
DISCOVERY = 2025-26 (partial snapshot coverage, reported), VALIDATION = 2026 (read once). Counts and units only.
"""
import math
import random

import research_money as RM


def main():
    cl, bk = RM.r2()
    ev = RM.selections(RM.load_markets(cl, bk), RM.load_starts(cl, bk))
    RM.snap_index(cl, bk, sorted(set(RM.SPORT.values())))
    rows, stats = [], {"spikes": 0, "no_snap": 0, "no_gap": 0, "no_entry": 0}
    for key, e in ev.items():
        lg = key[1]
        if lg not in RM.SPORT or not e.get("start") or e.get("tennis_cutoff"):
            continue
        kp = e.get("kpx") or {}
        for i in (0, 1):
            pts = sorted((k, p) for (s, k), p in kp.items() if s == f"ML{i}")
            if len(pts) < 2:
                continue
            for j in range(1, len(pts)):
                k, p = pts[j]
                prev = [q for q in pts[:j] if q[0] <= k - RM.BUCKET]
                if not prev or p - prev[-1][1] < 0.05:
                    continue
                stats["spikes"] += 1
                t = RM.grid_up(k + RM.BUCKET)
                if t >= e["start"]:
                    break
                x, names = RM.match_at(cl, bk, RM.SPORT[lg], t, e, lg)
                if not x:
                    stats["no_snap"] += 1
                    break
                f = RM.fair(x, "h2h", names[i], None)
                if f is None or p - f < 0.03:
                    stats["no_gap"] += 1
                    break
                ent = [q for q in pts if q[0] >= t and q[0] + RM.BUCKET <= e["start"]]
                if not ent:
                    stats["no_entry"] += 1
                    break
                other = 1 - ent[0][1] + 0.01                     # the faded side's price, plus 1c slippage
                if not (0.02 < other < 0.98):
                    break
                dec = RM.after_fee(1 / other, "kalshi")
                if dec is None or dec < RM.ML_MIN_DEC:
                    break
                res = (e.get("ml_res") or {}).get(1 - i)
                xc, nc = RM.match_at(cl, bk, RM.SPORT[lg], int((e["start"] - 300) // 600 * 600), e, lg)
                cf = RM.fair(xc, "h2h", nc[1 - i], None) if xc else None
                rows.append({"per": key[0], "lg": lg, "t": ent[0][0], "game": f"{key[0]}|{key[2]}", "dec": dec, "res": res,
                             "clv": (dec * cf - 1) if cf else None, "gap": p - f})
                break                                              # first trigger per game-side
    print(f"spikes {stats['spikes']}, no Pinnacle snapshot {stats['no_snap']}, gap < 3pp {stats['no_gap']}, "
          f"no later Kalshi trade {stats['no_entry']}, bets {len(rows)}")
    k = 2 * 6
    print(f"\n#6 FADE KALSHI SPIKES AWAY FROM PINNACLE (Holm bar {0.05 / k:.2g}, k={k})")
    for lg in sorted({r["lg"] for r in rows}) + ["ALL"]:
        print(f" {lg}")
        for per, lab in (("DISC", "DISCOVERY 2025-26"), ("VAL", "VALIDATION 2026")):
            rs = [r for r in rows if r["per"] == per and (lg == "ALL" or r["lg"] == lg)]
            print("   " + RM.card(rs, lab, k))


if __name__ == "__main__":
    main()
