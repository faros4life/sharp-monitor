#!/usr/bin/env python3
"""Pro-systems #1 on EXACT pre-game Kalshi trades (research_kalshi_hist.py output). Same cells and role math as
research_kalshi_fl.py (whose bucket-price run is VOID): league x family (ML / spread+total) x 5c taker-price band x
role (taker / maker). Every contract at the price it actually traded. Discovery 2025-26; frozen cells = >= 40 events,
ROI > 0 and both halves > 0; 2026 validation read once; event-clustered p, Holm over every cell. 0 credits."""
import gzip
import json
from collections import defaultdict

import research_kalshi_fl as F
import research_money as RM


def main():
    cl, bk = RM.r2()
    rows = []
    for i in range(3):
        k = f"research/kalshi_hist/shard{i}of3.jsonl.gz"
        try:
            rows += [json.loads(l) for l in gzip.decompress(cl.get_object(Bucket=bk, Key=k)["Body"].read()).decode().splitlines() if l]
        except Exception:
            print(f"MISSING {k}")
    cells = defaultdict(list)
    cov = defaultdict(set)
    for m in rows:
        for key, c in (m.get("h") or {}).items():
            side, cent = key[0], int(key[1:])
            if not (1 <= cent <= 99) or c <= 0:
                continue
            p = cent / 100
            won = (m["result"] == "yes") == (side == "y")
            band = min(int(p / F.BAND), int(1 / F.BAND) - 1)
            cells[(m["per"], m["lg"], F.fam(m["kind"]), band)].append((m["start"], m["ev"], p, c, won))
            cov[(m["per"], m["lg"])].add(m["ev"])
    print(f"markets {len(rows)}")
    for k in sorted(cov):
        print(f"  {k}: events {len(cov[k])}")
    print("\nFAVORITE-LONGSHOT CURVE (discovery, exact prices): band | contracts | implied | actual | taker ROI | maker ROI")
    for f in ("ML", "SPTOT"):
        for band in range(int(1 / F.BAND)):
            rs = [r for (per, lg, ff, b), v in cells.items() if per == "DISC" and ff == f and b == band for r in v]
            s, sm = F.stats(rs, "taker"), F.stats(rs, "maker")
            if s and s["contracts"] >= 1000:
                print(f"  {f} {band * 5:>2}-{band * 5 + 5:<3}c | {s['contracts']:>12,.0f} | {100 * s['implied']:5.1f}% | "
                      f"{100 * s['win']:5.1f}% | {100 * s['roi']:+6.1f}% | {100 * sm['roi']:+6.1f}% | events {s['events']}")
    k_tests = sum(1 for k in cells if k[0] == "DISC") * 2
    bar = 0.05 / max(1, k_tests)
    frozen = []
    for k in sorted(cells):
        if k[0] != "DISC":
            continue
        for role in ("taker", "maker"):
            s = F.stats(cells[k], role)
            if s and s["events"] >= 40 and s["roi"] > 0 and s["h1"] > 0 and s["h2"] > 0:
                frozen.append((k, role, s))
    frozen.sort(key=lambda x: x[2]["p"])
    print(f"\nCELLS {k_tests}; Holm bar {bar:.1g}. FROZEN at end of discovery: {len(frozen)}")
    passed = 0
    for (per, lg, f, band), role, s in frozen:
        v = F.stats(cells.get(("VAL", lg, f, band), []), role)
        ok = s["p"] <= bar and v is not None and v["roi"] > 0
        passed += ok
        print(f"### {lg} {f} {band * 5}-{band * 5 + 5}c {role.upper()}{'  <- PASSES Holm + validation' if ok else ''}")
        print(f"   DISC: events {s['events']} | contracts {s['contracts']:,.0f} | implied {100 * s['implied']:.1f}% actual "
              f"{100 * s['win']:.1f}% | ROI {100 * s['roi']:+.1f}% | halves {100 * s['h1']:+.1f}%/{100 * s['h2']:+.1f}% | "
              f"edge {100 * s['edge_c']:+.2f}c/contract | p {s['p']:.2g}")
        print("   VAL:  " + ("no data" if not v else
              f"events {v['events']} | contracts {v['contracts']:,.0f} | implied {100 * v['implied']:.1f}% actual "
              f"{100 * v['win']:.1f}% | ROI {100 * v['roi']:+.1f}% | halves {100 * v['h1']:+.1f}%/{100 * v['h2']:+.1f}% | "
              f"edge {100 * v['edge_c']:+.2f}c/contract | p {v['p']:.2g}"))
    print(f"\nPASSED (Holm in discovery AND positive in validation): {passed}")


if __name__ == "__main__":
    main()
