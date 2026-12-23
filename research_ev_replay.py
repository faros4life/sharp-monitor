#!/usr/bin/env python3
"""Replay of the approved price screen (ev_screen.py rules, unchanged) over every saved odds_screen.json in git history,
beside EXCHANGE MISPRICE over the same dates. Free: git history + ESPN finals. Read-only; prints records and ROI in units.
Look-ahead: each snapshot is judged at its own updated_utc; first qualifying price per game+market only.
usage: research_ev_replay.py <blobless clone of this repo with odds_screen.json blobs fetched>"""
import json, random, subprocess, sys
from collections import defaultdict
import ev_screen as e


def snapshots(repo):
    raw = subprocess.run(["git", "log", "--reverse", "--raw", "--no-abbrev", "--no-renames", "--format=", "--", "odds_screen.json"],
                         cwd=repo, capture_output=True, text=True, check=True).stdout
    oids = [l.split()[3] for l in raw.splitlines() if l.startswith(":") and set(l.split()[3]) != {"0"}]
    p = subprocess.Popen(["git", "cat-file", "--batch"], cwd=repo, stdin=subprocess.PIPE, stdout=subprocess.PIPE)
    for o in oids:
        p.stdin.write((o + "\n").encode()); p.stdin.flush()
        n = int(p.stdout.readline().split()[2]); b = p.stdout.read(n); p.stdout.read(1)
        try:
            yield json.loads(b)
        except Exception:
            yield None
    p.stdin.close()


def replay(repo):
    st, n, bad, last, back = {}, 0, 0, None, 0
    pend = {}
    for s in snapshots(repo):
        up = e.ts((s or {}).get("updated_utc"))
        if not up:
            bad += 1; continue
        if last and up <= last:
            back += 1; continue
        last = up; n += 1
        for r in e.scan(s, st, up):
            pend[id(r)] = r
        if pend:
            sub = {"signals": {k: r for k, r in st["signals"].items() if id(r) in pend}}
            e.second_reading(s, sub, up)
            pend = {i: r for i, r in pend.items() if r["second"] is None}
    print(f"snapshots used {n}, unreadable {bad}, out of order/repeat {back}, signals {len(st.get('signals', {}))}")
    return list(st.get("signals", {}).values())


def line(name, rs):
    """rs: dicts with result, units, day (cluster)"""
    rs = [r for r in rs if r.get("result") in ("W", "L", "P")]
    if not rs:
        return f"{name:34s} 0 settled"
    w, l, p = (sum(r["result"] == x for r in rs) for x in "WLP")
    u = [r["units"] for r in rs]; roi = 100 * sum(u) / len(u)
    by = defaultdict(list)
    for r in rs: by[r["day"]].append(r["units"])
    d = list(by.values()); rnd = random.Random(7); b = []
    for _ in range(4000):
        x = [v for _ in d for v in rnd.choice(d)]; b.append(100 * sum(x) / len(x))
    b.sort(); rs2 = sorted(rs, key=lambda r: r["t"]); h = len(rs2) // 2
    f = lambda q: 100 * sum(r["units"] for r in q) / len(q) if q else float("nan")
    return (f"{name:34s} n={len(rs):4d} {w}-{l}-{p} units {sum(u):+7.2f} ROI {roi:+6.1f}% range {b[100]:+.1f} to {b[3900]:+.1f} "
            f"halves {f(rs2[:h]):+.1f}/{f(rs2[h:]):+.1f}")


def main():
    import finals, registry
    out = []
    print = out.append   # results go to the private registry; the public log gets counts only
    sig = replay(sys.argv[1])
    ung = 0
    for r in sig:
        r["day"] = r["start_utc"][:10]
        res = finals.result_named(r["league"], r["game"], r["start_utc"], r["market"], r["side"], r["line"])
        if res in ("W", "L", "P"):
            r["result"] = res
            r["units"] = e.dec(r["price_after_fee"]) - 1 if res == "W" else (-1.0 if res == "L" else 0.0)
        else:
            ung += 1
    print(f"ungraded (not played yet or no final found): {ung}")
    print(line("SCREEN all", sig))
    for f in ("lead_bucket", "book", "market", "league"):
        for v in sorted({r[f] for r in sig}):
            print(line(f"  {f} {v}", [r for r in sig if r[f] == v]))
    for a, b in ((.02, .03), (.03, .05), (.05, 9)):
        print(line(f"  edge {a:.0%}-{b:.0%}", [r for r in sig if a <= r["ev"] < b]))
    held = [r for r in sig if (r.get("second") or {}).get("price") is not None and r["second"]["price"] >= r["price"]]
    print(line("  price still there ~5 min later", held))
    print(line("  price gone/worse ~5 min later", [r for r in sig if r not in held]))
    al = json.load(open("alerts.json"))["alerts"]
    first = min(r["t"] for r in sig)
    mis = []
    for a in al:
        if (a.get("sent_to_phone") and a.get("book_key") in e.EXCH and (a.get("edge_pct") or -99) >= 2 and a.get("pricing_bettable") is not False
                and a["alert_utc"] >= first):
            g = {"game": a["game"], "day": a["start_utc"][:10], "t": a["alert_utc"], "result": a.get("result"), "kind": a.get("kind"),
                 "lead": (e.ts(a["start_utc"]) - e.ts(a["alert_utc"])).total_seconds() / 3600}
            pr = a.get("price_after_fee") or a.get("price")
            if g["result"] in ("W", "L", "P"):
                g["units"] = e.dec(pr) - 1 if g["result"] == "W" else (-1.0 if g["result"] == "L" else 0.0)
            mis.append(g)
    print(line("MISPRICE same dates, all", mis))
    import exec_evidence as ee
    for v in ("0-4h", "4-12h", "12-24h", "24h+"):
        print(line(f"  lead_bucket {v}", [m for m in mis if ee.bucket(m["lead"]) == v]))
    mg = {(m["game"], m["day"]) for m in mis}
    print(line("SCREEN games MISPRICE also had", [r for r in sig if (r["game"], r["day"]) in mg]))
    print(line("SCREEN games MISPRICE did not", [r for r in sig if (r["game"], r["day"]) not in mg]))
    ok = registry.put_json("paper/ev_replay.json", {"lines": out, "signals": sig}, message="ev screen replay")
    sys.stdout.write(f"signals {len(sig)}, ungraded {ung}, misprice {len(mis)}; write {'ok' if ok else 'FAILED'}\n")
    return 0 if ok else 1


if __name__ == "__main__":
    sys.exit(main())
