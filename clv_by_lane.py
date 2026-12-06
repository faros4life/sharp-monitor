#!/usr/bin/env python3
"""Closing-line value BY LANE, from the live CLV ledger's own scored rows (Peter, Dec 6: "Go").

The ledger email splits CLV only into bot / ntfy / Street Value / Peter other. Each scored row's snap carries the
tracker's lane (copy_phase1), so this reads the encrypted ledger state and groups the same rows by lane, and the bot's
rows also by league x market. Same CLV the ledger reports (close win chance x after-fee payout - 1), same exclusion of
fixture-doubt rows. Counts and percentages only - no stakes, no dollars.
"""
import json
import statistics as st

import tracker_build as tb

STATE = "clv/state.enc"


def mtype(bet):
    b = f" {str(bet or '').lower()} "
    if " over " in b or " under " in b or b.strip().startswith(("over", "under")):
        return "total"
    if " ml" in b or "moneyline" in b:
        return "moneyline"
    return "spread"


def line(label, xs):
    n = len(xs)
    if not n:
        return
    c = [100 * r["clv"] for r in xs]
    m = st.mean(c)
    se = st.stdev(c) / n ** .5 if n > 1 else float("nan")
    beat = sum(1 for v in c if v > 0)
    xs = sorted(xs, key=lambda r: r.get("scored") or "")
    h = n // 2
    a = st.mean([100 * r["clv"] for r in xs[:h]]) if h else float("nan")
    b = st.mean([100 * r["clv"] for r in xs[h:]]) if n - h else float("nan")
    print(f"  {label:34s} n {n:4d}  CLV {m:+6.2f}% +/-{se:4.2f} (1 s.e.)  beat close {beat:3d}/{n:<4d}  "
          f"halves {a:+6.2f}% / {b:+6.2f}%")


def main():
    d = tb.dec(json.load(open(STATE)))
    rows = [r for r in (d.get("bets") or {}).values() if r.get("clv") is not None and not r.get("fixture_doubt")]
    bot = [r for r in rows if (r.get("snap") or {}).get("source") == "bot"]
    man = [r for r in rows if (r.get("snap") or {}).get("source") != "bot"]
    print(f"CLV BY LANE - {len(rows)} scored rows (fixture-doubt rows excluded), per fill")
    line("ALL", rows)
    print("BOT, by lane (the tracker's lane on the row; 'unlabelled' = row predates lane stamping)")
    line("bot - all", bot)
    lanes = sorted({str((r.get("snap") or {}).get("lane") or "unlabelled") for r in bot})
    for ln in lanes:
        line(f"bot {ln}", [r for r in bot if str((r.get("snap") or {}).get("lane") or "unlabelled") == ln])
    print("BOT, by league x market")
    keys = sorted({(str(r["snap"].get("league") or "?"), mtype(r["snap"].get("bet"))) for r in bot})
    for lg, mt in keys:
        line(f"bot {lg} {mt}", [r for r in bot if str(r["snap"].get("league") or "?") == lg
                                 and mtype(r["snap"].get("bet")) == mt])
    print("PETER / OTHER, by source tag")
    for s in sorted({str((r.get("snap") or {}).get("source") or "?") for r in man}):
        line(s, [r for r in man if str((r.get("snap") or {}).get("source") or "?") == s])


if __name__ == "__main__":
    main()
