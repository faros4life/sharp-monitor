#!/usr/bin/env python3
"""ROI SCAN - the whole exchange-money history, one pass, paper only (Dec 9, 2026; Peter: "we need largest roi ...
look bets board, data history, anything else we have ... figure out a model").

Judged on ROI only (Peter, Dec 9: "roi is the killer nothing else"). Built to resist the one way a search like this
lies: try enough slices and one of them wins by luck. So the search and the proof use DIFFERENT games.

FIXED BEFORE ANY ROI WAS LOOKED AT:
  Data       liquidity/alerts.json + liquidity-extra/alerts.json, result W/L/P, not artifact / close_suspect.
             Polymarket Global excluded (not bettable from the US). MLB excluded (off-season, 49 rows).
             Each alert gives two bets: FOLLOW (its side, units_flat) and FADE (the other side, fade_units).
  Once       first alert per direction + league + game + start day + market + side (games counted once).
  Split      SEARCH = alerts on or before 2026-11-19 ET (~60%); PROOF = 2026-11-20 ET onward (~40%), never searched.
  Cells      every single feature and every pair of features below, within one direction.
             league, market, side type (over / under / favorite / dog), price band, new-money band, lead-time band,
             venue, sharp tag (agree / oppose / none), depth rule met, money pulled, board call.
  Pick       cells with SEARCH n >= 60, ranked by SEARCH units/play; the top 25 go to PROOF.
  Model      logistic regression (L2) and gradient-boosted trees, trained on SEARCH only, predicting a win from the
             same features plus the price's implied chance. Bet PROOF rows where predicted chance - implied chance
             >= 3 or >= 6 points. 4 model variants.
  Proof      PROOF n >= 30, mean units/play > 0, one-sided bootstrap p (resampled by game) Holm-adjusted across all
             29 candidates at 0.05. Only a candidate that clears that is reported as found.
  Units      the alert's own price (alert basis, like VERDICTS' alert labels) - theoretical until filled.
Read-only. Prints counts and units only.
"""
import itertools
import json
import random
from collections import defaultdict
from datetime import datetime, timedelta, timezone

import numpy as np

FEEDS = ("liquidity/alerts.json", "liquidity-extra/alerts.json")
import os
CALLS = os.environ.get("SCAN_CALLS") or "board/calls.json"
SPLIT = "2026-11-19"
N_FIT, N_CHECK, TOP = 60, 30, 25
B, SEED = 4000, 7
ET = timezone(timedelta(hours=-5))


def et_day(s):
    return datetime.fromisoformat(s.replace("Z", "+00:00")).astimezone(ET).strftime("%Y-%m-%d")


def implied(am):
    am = float(am)
    return 100 / (am + 100) if am > 0 else -am / (-am + 100)


def band(v, cuts, labels):
    for c, l in zip(cuts, labels):
        if v < c:
            return l
    return labels[-1]


def price_band(p):        # implied chance of the bet
    return band(p, (0.25, 0.40, 0.50, 0.565, 0.67, 0.80), ("p<25", "p25-40", "p40-50", "p50-56", "p56-67", "p67-80", "p80+"))


def rows():
    calls = json.load(open(CALLS)).get("calls") or {}
    out = []
    for fn in FEEDS:
        for a in json.load(open(fn)).get("alerts") or []:
            if a.get("result") not in ("W", "L", "P") or a.get("artifact") or a.get("close_suspect"):
                continue
            if a.get("book") == "polymarket" or a.get("league") in ("MLB", None) or a.get("price_american") is None:
                continue
            k = f"{a.get('key') or ''}|{a.get('alerted_utc') or ''}"
            call = (calls.get(k) or {}).get("call") or "none"
            nm = a.get("new_money") or 0
            lead = a.get("lead_min")
            sharp = "oppose" if a.get("sharp_oppose") else ("agree" if a.get("sharp_agree") else "none")
            base = {"league": a["league"], "market": a.get("market"), "venue": a.get("book"),
                    "money": band(nm, (25e3, 50e3, 100e3, 250e3), ("<25k", "25-50k", "50-100k", "100-250k", "250k+")),
                    "lead": "?" if lead is None else band(lead, (60, 120, 240, 720), ("<1h", "1-2h", "2-4h", "4-12h", "12h+")),
                    "sharp": sharp, "depth": "depth" if a.get("rule_met") else "no-depth",
                    "pulled": "pulled" if a.get("pulled") else "stayed", "board": call,
                    "day": et_day(a["alerted_utc"]), "t": a["alerted_utc"],
                    "game": (a.get("game") or "").split(":")[0] + "|" + (a.get("start_utc") or "")[:10]}
            p = implied(a["price_american"])
            sd = (a.get("side") or "").upper()
            fside = sd if sd in ("OVER", "UNDER") else ("fav" if p > 0.5 else "dog")
            out.append(dict(base, dir="follow", stype=fside.lower(), pb=price_band(p), p=p, side=sd,
                            u=float(a.get("units_flat") or 0), res=a["result"]))
            if a.get("fade_units") is not None and a.get("fade_price"):
                fp = float(a["fade_price"])
                fs = {"OVER": "under", "UNDER": "over"}.get(sd, "dog" if p > 0.5 else "fav")
                fres = {"W": "L", "L": "W", "P": "P"}[a["result"]]
                out.append(dict(base, dir="fade", stype=fs, pb=price_band(fp), p=fp, side="~" + sd,
                                u=float(a["fade_units"]), res=fres))
    seen, ded = set(), []
    for r in sorted(out, key=lambda r: r["t"]):
        k = (r["dir"], r["league"], r["game"], r["market"], r["side"])
        if k not in seen:
            seen.add(k)
            ded.append(r)
    return ded


FEATS = ("league", "market", "stype", "pb", "money", "lead", "venue", "sharp", "depth", "pulled", "board")


def boot(rs, B=B, seed=SEED):
    by = defaultdict(list)
    for r in rs:
        by[r["game"]].append(r["u"])
    g = list(by)
    n = len(rs)
    m = sum(r["u"] for r in rs) / n
    rnd = random.Random(seed)
    ms = []
    for _ in range(B):
        s = c = 0
        for _ in g:
            v = by[g[rnd.randrange(len(g))]]
            s += sum(v)
            c += len(v)
        ms.append(s / c)
    ms.sort()
    p = sum(x <= 0 for x in ms) / B
    return m, ms[int(.025 * B)], ms[int(.975 * B) - 1], max(p, 1 / B)


def cells(R):
    out = []
    for d in ("follow", "fade"):
        rd = [r for r in R if r["dir"] == d]
        combos = [(f,) for f in FEATS] + list(itertools.combinations(FEATS, 2))
        for fs in combos:
            grp = defaultdict(list)
            for r in rd:
                grp[tuple(r[f] for f in fs)].append(r)
            for v, rs in grp.items():
                out.append((d, fs, v, rs))
    return out


def model_rows(R):
    from sklearn.ensemble import HistGradientBoostingClassifier
    from sklearn.linear_model import LogisticRegression
    cats = {f: sorted({r[f] for r in R}) for f in FEATS + ("dir",)}

    def X(rs):
        m = np.zeros((len(rs), sum(len(v) for v in cats.values()) + 2))
        for i, r in enumerate(rs):
            j = 0
            for f, vs in cats.items():
                m[i, j + vs.index(r[f])] = 1
                j += len(vs)
            m[i, j], m[i, j + 1] = r["p"], np.log(r["p"] / (1 - r["p"]))
        return m
    fit = [r for r in R if r["day"] <= SPLIT and r["res"] != "P"]
    chk = [r for r in R if r["day"] > SPLIT]
    y = np.array([1 if r["res"] == "W" else 0 for r in fit])
    out = []
    for name, mdl in (("logistic", LogisticRegression(C=0.5, max_iter=2000)),
                      ("boosted trees", HistGradientBoostingClassifier(max_depth=3, learning_rate=0.05, max_iter=200,
                                                                       min_samples_leaf=40, random_state=SEED))):
        mdl.fit(X(fit), y)
        ph = mdl.predict_proba(X(chk))[:, 1]
        for t in (0.03, 0.06):
            out.append((f"MODEL {name}, edge >= {int(t * 100)} pts", [r for r, q in zip(chk, ph) if q - r["p"] >= t]))
    return out


def main():
    R = rows()
    fit = [r for r in R if r["day"] <= SPLIT]
    chk = [r for r in R if r["day"] > SPLIT]
    print(f"ROI SCAN: {len(R)} bets after games-once ({len(fit)} search / {len(chk)} proof); "
          f"follow {sum(r['dir'] == 'follow' for r in R)}, fade {sum(r['dir'] == 'fade' for r in R)}")
    for d in ("follow", "fade"):
        for part, rs in (("search", fit), ("proof", chk)):
            x = [r for r in rs if r["dir"] == d]
            print(f"  baseline {d} {part}: n={len(x)} {sum(r['u'] for r in x):+.1f}u = {sum(r['u'] for r in x) / max(1, len(x)):+.3f}/play")
    C = []
    for d, fs, v, rs in cells(R):
        f_ = [r for r in rs if r["day"] <= SPLIT]
        if len(f_) >= N_FIT:
            C.append((sum(r["u"] for r in f_) / len(f_), d, fs, v, f_, [r for r in rs if r["day"] > SPLIT]))
    print(f"cells with search n >= {N_FIT}: {len(C)}")
    C.sort(key=lambda c: -c[0])
    cand = [(f"{d.upper()} " + " & ".join(f"{f}={x}" for f, x in zip(fs, v)), f_, c_, fm) for fm, d, fs, v, f_, c_ in C[:TOP]]
    mods = model_rows(R)
    res = []
    for name, f_, c_, fm in cand:
        res.append([name, len(f_), fm, c_])
    for name, c_ in mods:
        res.append([name, None, None, c_])
    for x in res:
        c_ = x[3]
        x.append(boot(c_) if len(c_) >= N_CHECK else None)
    ps = sorted([(x[4][3], i) for i, x in enumerate(res) if x[4]])
    m = len(res)
    holm = {}
    for rank, (p, i) in enumerate(ps):
        holm[i] = min(1.0, max([p * (m - k) for k, (pp, _) in enumerate(ps[:rank + 1])]))
    print(f"\nCANDIDATES -> PROOF (Holm across {m}):")
    for i, (name, nf, fm, c_, b) in enumerate(res):
        sf = f"search n={nf} {fm:+.3f}/play | " if nf else "trained on search | "
        if not b:
            print(f"  {name}: {sf}proof n={len(c_)} - too few")
            continue
        found = b[0] > 0 and holm[i] <= 0.05
        print(f"  {'FOUND ' if found else ''}{name}: {sf}proof n={len(c_)} {sum(r['u'] for r in c_):+.1f}u = "
              f"{b[0]:+.3f}/play [{b[1]:+.3f}, {b[2]:+.3f}] p={b[3]:.3f} holm={holm[i]:.3f}")


if __name__ == "__main__":
    main()
