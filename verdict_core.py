"""Strategy verdicts - the approved Nov 29 specification, as PURE functions. No network, no I/O.

Peter approved "Strategy Grading - Final Specification and Implementation Plan" on Nov 29, 2026
(VALUE LAB email of that date). This module is sections 1-4 of it and nothing else:

  labels    PROVEN / KILL / UNPROVEN only (sec 1)
  sample    one observation per GAME per trigger; legs on the same game summed (sec 1, 3)
  interval  mean units/play, cluster-robust by ET day (CR1), normal critical value (sec 1, 3)
  PROVEN    effective n >= 50 over >= 10 distinct ET days (Peter, Nov 29), forward sample only, Bonferroni interval (1 - 0.05/m) lower bound > 0,
            and at n >= 100 both chronological halves profitable. ROI DECIDES (Peter, Dec 9: "roi is the killer nothing
            else" / "ok do it"): the CLV leg no longer gates PROVEN - every CLV figure is reported, none blocks.
  KILL      effective n >= 50 and the plain 95% interval upper bound < 0 (no Bonferroni: deliberately
            easier than PROVEN, erring toward protecting capital)
  CLV leg   precise at >= 50 certified games; representative by the four-way rule; post-stratified
            (raked) to the trigger's mix; BLOCK if the 95% upper bound < 0, CLEARED if the point >= 0,
            otherwise OPEN. Since Dec 9 the state is REPORTED ONLY: BLOCK raises the INVESTIGATE flag and nothing
            else; it neither keeps a trigger from PROVEN nor kills it.
  CLV, three ways (Peter, Dec 9): certified Pinnacle CLV (the leg above), the same against the VENUE BASELINE
            (the average certified CLV every trigger shows on that venue - mostly the venue's fee, so a trigger is
            read against what we normally see, not against zero; computed by the report across all triggers), and
            the EXCHANGE close (the alerting venue's own last pregame price - flatters liquidity triggers, whose
            money moves that close, so it is a cross-check, never a judge). Plays carry it as "xclv".
  windows   ALL (the only one that moves a label), L50, L20, H1, H2 - all on effective plays

Units only. Nothing here sees a stake, a balance or a dollar.

A play record (dict) needs: game, day_et ("YYYY-MM-DD"), ts (sortable, e.g. ISO UTC), units (float,
result in units after fees at the lane's flat unit). For the CLV leg, optionally: clv (certified
standardized CLV %, or None), league, venue, market, lead_min.
"""
import math
from statistics import NormalDist

MIN_N = 50
MIN_DAYS = 10               # Peter, Nov 29: PROVEN needs >= 10 distinct ET days (delays promotion; never blocks KILL)
HALVES_BINDING_N = 100
CLV_MIN_N = 50
MIN_DAYS = 10               # Peter, Nov 29: PROVEN needs >= 10 distinct ET days (delays promotion; never blocks KILL)
REP_GROUP_SHARE = 0.10      # a group "matters" when it holds >= 10% of the trigger's plays
REP_MIN_CERT = 5            # ... and then needs >= 5 certified plays
REP_MIN_SHARE_RATIO = 1 / 3  # ... and a certified share >= 1/3 of the trigger's overall certified share
DIMS = ("league", "venue", "market", "lead_band")


def lead_band(lead_min):
    try:
        m = float(lead_min)
    except (TypeError, ValueError):
        return "unknown"
    return "<3h" if m < 180 else ("3-12h" if m <= 720 else ">12h")


def collapse_games(plays):
    """One observation per game: units summed across its legs; timestamp, day AND strata from the
    EARLIEST leg (legs arrive in any order); CLV = mean over the game's certified legs (None if none).

    Only resulted, timestamped legs count. A leg with no units is UNGRADED, not a push, and a leg with
    no timestamp cannot be placed in time (forward filter, halves); both are excluded and counted, never
    coerced - one counter for two states is how a defect hides. Returns (games, excluded)."""
    by, excluded = {}, {"ungraded": 0, "no_timestamp": 0}
    for p in plays:
        if p.get("units") is None:
            excluded["ungraded"] += 1
            continue
        if not p.get("ts"):
            excluded["no_timestamp"] += 1
            continue
        g = str(p.get("game"))
        o = by.get(g)
        strata = {"league": p.get("league"), "venue": p.get("venue"), "market": p.get("market"),
                  "lead_band": lead_band(p.get("lead_min"))}
        if o is None:
            o = by[g] = dict({"game": g, "units": 0.0, "ts": p["ts"], "day_et": p.get("day_et"), "_clv": []}, **strata)
        elif str(p["ts"]) < str(o["ts"]):
            o.update(strata, ts=p["ts"], day_et=p.get("day_et"))
        o["units"] += float(p["units"])
        if p.get("clv") is not None:
            o["_clv"].append(float(p["clv"]))
        if p.get("xclv") is not None:
            o.setdefault("_xclv", []).append(float(p["xclv"]))
    out = []
    for o in by.values():
        c = o.pop("_clv")
        o["clv"] = (sum(c) / len(c)) if c else None
        x = o.pop("_xclv", None)
        o["xclv"] = (sum(x) / len(x)) if x else None
        out.append(o)
    out.sort(key=lambda o: str(o["ts"]))
    return out, excluded


def _z(level):
    return NormalDist().inv_cdf(1 - (1 - level) / 2)


def clustered_mean_ci(values, days, level=0.95, weights=None):
    """(mean, lo, hi) - weighted mean with a CR1 cluster-robust interval, clusters = ET days.

    var = G/(G-1) * sum_g( sum_{i in g} w_i (x_i - m) )^2 / (sum w)^2. One cluster cannot carry an
    interval (variance undefined), so lo/hi are None there and nothing can be PROVEN or KILLED from it."""
    n = len(values)
    if n == 0:
        return None, None, None
    w = [1.0] * n if weights is None else [float(x) for x in weights]
    sw = sum(w)
    if sw <= 0:
        return None, None, None
    m = sum(wi * xi for wi, xi in zip(w, values)) / sw
    cl = {}
    for wi, xi, d in zip(w, values, days):
        cl[d] = cl.get(d, 0.0) + wi * (xi - m)
    G = len(cl)
    if G < 2:
        return m, None, None
    var = (G / (G - 1)) * sum(s * s for s in cl.values()) / (sw * sw)
    h = _z(level) * math.sqrt(var)
    return m, m - h, m + h


def stats(obs, level=0.95):
    u = [o["units"] for o in obs]
    m, lo, hi = clustered_mean_ci(u, [o["day_et"] for o in obs], level)
    w = sum(1 for x in u if x > 0)
    l_ = sum(1 for x in u if x < 0)
    return {"n": len(obs), "w": w, "l": l_, "p": len(obs) - w - l_, "units": round(sum(u), 4),
            "units_per_play": m, "lo": lo, "hi": hi}


def windows(obs):
    """ALL, L50, L20, H1, H2 on effective (game) observations in chronological order."""
    n = len(obs)
    mid = n // 2
    return {"ALL": obs, "L50": obs[-50:], "L20": obs[-20:], "H1": obs[:mid], "H2": obs[mid:]}


def halves(obs):
    """(state, h1_mean, h2_mean). Below 100 a negative half is a FLAG; at 100+ both must be > 0."""
    mid = len(obs) // 2
    h1 = [o["units"] for o in obs[:mid]]
    h2 = [o["units"] for o in obs[mid:]]
    m1 = sum(h1) / len(h1) if h1 else None
    m2 = sum(h2) / len(h2) if h2 else None
    neg = (m1 is not None and m1 <= 0) or (m2 is not None and m2 <= 0)
    if len(obs) >= HALVES_BINDING_N:
        return ("PASS" if not neg else "FAIL"), m1, m2
    return ("FLAG" if neg else "OK"), m1, m2


def representative(obs):
    """(bool, reasons). Four cuts; every group holding >= 10% of plays needs >= 5 certified and a
    certified share >= 1/3 of the trigger's overall certified share."""
    n = len(obs)
    cert = [o for o in obs if o.get("clv") is not None]
    if n == 0 or not cert:
        return False, ["no certified plays"]
    overall = len(cert) / n
    why = []
    for d in DIMS:
        groups = {}
        for o in obs:
            k = o.get(d) if o.get(d) is not None else "unknown"
            g = groups.setdefault(k, [0, 0])
            g[0] += 1
            g[1] += o.get("clv") is not None
        for k, (tot, c) in groups.items():
            if tot / n >= REP_GROUP_SHARE:
                if c < REP_MIN_CERT:
                    why.append(f"{d}={k}: {c} certified (< {REP_MIN_CERT})")
                elif (c / tot) < overall * REP_MIN_SHARE_RATIO - 1e-12:
                    why.append(f"{d}={k}: certified share {c / tot:.0%} < 1/3 of overall {overall:.0%}")
    return (not why), why


def rake(obs, iters=100, tol=1e-9):
    """Weights for the certified observations so their margin on each cut matches the trigger's full
    mix (iterative proportional fitting). Groups too small to matter (< 10%) and groups with no
    certified play are dropped from the targets and the targets renormalized."""
    cert = [o for o in obs if o.get("clv") is not None]
    if not cert:
        return []
    n = len(obs)
    w = [1.0] * len(cert)
    targets = {}
    for d in DIMS:
        full = {}
        for o in obs:
            k = o.get(d) if o.get(d) is not None else "unknown"
            full[k] = full.get(k, 0) + 1
        present = {(o.get(d) if o.get(d) is not None else "unknown") for o in cert}
        # Every group that HAS certified plays is matched to its full-sample share - no size exemption,
        # since an unmatched group keeps its plays in the total and the fit never converges (review,
        # Nov 29). A group with no certified play cannot be matched; if it is >= 10% the representative
        # check has already failed, and if smaller the targets are renormalized without it.
        keep = {k: v for k, v in full.items() if k in present}
        s = sum(keep.values())
        if s:
            targets[d] = {k: v / s for k, v in keep.items()}
    for _ in range(iters):
        delta = 0.0
        for d, tgt in targets.items():
            tot = sum(w)
            cur = {}
            for wi, o in zip(w, cert):
                k = o.get(d) if o.get(d) is not None else "unknown"
                cur[k] = cur.get(k, 0.0) + wi
            for i, o in enumerate(cert):
                k = o.get(d) if o.get(d) is not None else "unknown"
                if k in tgt and cur.get(k):
                    f = (tgt[k] * tot) / cur[k]
                    delta = max(delta, abs(f - 1))
                    w[i] *= f
        if delta < tol:
            break
    return w


def clv_leg(obs):
    """{state: CLEARED | BLOCK | OPEN, n_cert, precise, representative, why, mean, lo, hi}."""
    cert = [o for o in obs if o.get("clv") is not None]
    out = {"n_cert": len(cert), "precise": len(cert) >= CLV_MIN_N, "mean": None, "lo": None, "hi": None}
    rep, why = representative(obs)
    out["representative"], out["why"] = rep, why
    if cert:
        w = rake(obs)
        out["mean"], out["lo"], out["hi"] = clustered_mean_ci([o["clv"] for o in cert],
                                                              [o["day_et"] for o in cert], 0.95, w)
    if out["precise"] and rep and out["hi"] is not None and out["hi"] < 0:
        out["state"] = "BLOCK"
    elif out["precise"] and rep and out["mean"] is not None and out["mean"] >= 0:
        out["state"] = "CLEARED"
    else:
        out["state"] = "OPEN"
    return out


def verdict(plays, m=1, forward_start=None):
    """The label for ONE trigger on ONE basis. plays: raw play records (legs); m: Bonferroni family size
    from REGISTRY.md (min 1); forward_start: plays before this ts are in-sample and never count.

    Returns {label, flags, n, all, bonf, clv, halves, windows}."""
    m = max(1, int(m or 1))
    games, excluded = collapse_games(plays)
    # A game is forward only if its EARLIEST leg is at or after the start: a game that began in-sample
    # is in-sample whole, never counted on its later legs alone (review, Nov 29).
    obs = [o for o in games if forward_start is None or str(o["ts"]) >= str(forward_start)]
    n = len(obs)
    all95 = stats(obs, 0.95)
    bonf = stats(obs, 1 - 0.05 / m)
    hv = halves(obs)
    clv = clv_leg(obs)
    flags = []
    if clv["state"] == "BLOCK":
        flags.append("INVESTIGATE")
    if hv[0] == "FLAG":
        flags.append("HALVES")
    label = "UNPROVEN"
    if n >= MIN_N and all95["hi"] is not None and all95["hi"] < 0:
        label = "KILL"
    elif (n >= MIN_N and len({o["day_et"] for o in obs}) >= MIN_DAYS and bonf["lo"] is not None and bonf["lo"] > 0
          and hv[0] in ("OK", "FLAG", "PASS") and not (n >= HALVES_BINDING_N and hv[0] != "PASS")):
        label = "PROVEN"
    xs = [o for o in obs if o.get("xclv") is not None]
    xm, xlo, xhi = clustered_mean_ci([o["xclv"] for o in xs], [o["day_et"] for o in xs]) if xs else (None, None, None)
    return {"label": label, "flags": flags, "n": n, "excluded": excluded, "all": all95, "bonf": bonf, "m": m,
            "clv": clv, "xclv": {"n": len(xs), "mean": xm, "lo": xlo, "hi": xhi},
            "cert": [(o.get("venue"), o["clv"]) for o in obs if o.get("clv") is not None], "halves": {"state": hv[0], "h1": hv[1], "h2": hv[2]},
            "windows": {k: stats(v) for k, v in windows(obs).items()}}
