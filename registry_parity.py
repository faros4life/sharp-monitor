#!/usr/bin/env python3
"""REGISTRY PARITY - the private order store against the Gmail order registry, once a day, read-only.
(Peter, Dec 9: Gmail plan step 2 - "Go".)

WHY. The bot still falls back to Gmail for its order registry whenever the private store cannot prove it is complete,
and a Gmail failure blocks every live lane (Dec 9 12:26 AM ET). Before the store can become the only source (step 3,
Peter's OK required), it has to be shown to hold everything Gmail holds - every day for 7 days, zero differences.

WHAT IT DOES. Reads the last KEEP_DAYS of "Bets LIVE:" emails exactly as bot_orders() does (exact subject prefix,
LEDGER block, raw_decode), replays the store's own merge rule over those rows (registry.put_rows: one row per money
identity, a confirmed order is never demoted to its intent) to get what the store SHOULD hold, and compares that with
what the store DOES hold, for rows dated strictly inside the window (the edge day is skipped - pruning makes it noisy).

  MISSING     an order Gmail has and the store does not                -> the store would UNDERCOUNT exposure: FAIL
  STAKE LOWER the store's asked stake or filled stake is below Gmail's -> undercount: FAIL
  BOOK / ID   the venue or venue order id differs                      -> identity drift: FAIL
  EXTRA       the store has an order Gmail does not                    -> reported (e.g. an email that never sent)
  NEWER FILL  the store's filled stake is ABOVE Gmail's                -> reported, normal (fills land after the email)

Nothing is written to the bot's registry and no completeness marker is touched. The result (counts and order
identities, no prices, no dollars beyond the stakes the store already holds) goes to the PRIVATE repo at
ops/registry_parity.json; the public log prints counts only. A FAIL sends one Telegram/ntfy message; a clean day
sends nothing ("Don't send quiet").
"""
import base64
import email
import email.header
import json
import os
import sys
from datetime import datetime, timedelta, timezone

import registry

OUT_PATH = os.environ.get("PARITY_PATH", "") or "ops/registry_parity.json"
KEEP_RESULTS = 30
TOL = 0.005   # dollars: float noise only


def _f(v):
    try:
        return float(v)
    except (TypeError, ValueError):
        return None


def _legs(row):
    out = []
    for k in ("live_order", "live_rest"):
        lo = row.get(k) or {}
        if lo:
            out.append((k, lo))
    for i, x in enumerate(row.get("live_more") or []):
        if x:
            out.append((f"live_more[{i}]", x))
    return out


def _is_intent(row):
    return any(bool((lo or {}).get("intent")) for _k, lo in _legs(row))


def expected_store(gmail_rows):
    """Replay registry.put_rows()'s merge over rows in email order: one row per _rid, later rows replace earlier ones,
    except that a confirmed order is never replaced by its intent. Pure."""
    cur = {}
    for r in gmail_rows:
        rid = registry._rid(r)
        if not rid:
            continue
        if _is_intent(r) and rid in cur and not _is_intent(cur[rid]):
            continue
        cur[rid] = {**cur.get(rid, {}), **r}
    return cur


def compare(expected, actual_rows, cut_day):
    """{kind: [details]} for rows dated after cut_day. actual_rows: the store's 'orders' list. Pure."""
    actual = {}
    for r in actual_rows or []:
        rid = r.get("_rid") or registry._rid(r)
        if rid:
            actual[rid] = r
    inside = lambda r: registry._row_day(r) > cut_day
    res = {"MISSING": [], "STAKE_LOWER": [], "BOOK_OR_ID": [], "EXTRA": [], "NEWER_FILL": []}
    for rid, g in expected.items():
        if not inside(g):
            continue
        s = actual.get(rid)
        if s is None:
            res["MISSING"].append({"rid": rid, "key": g.get("key"), "day": registry._row_day(g)})
            continue
        gl, sl = dict(_legs(g)), dict(_legs(s))
        for name, glo in gl.items():
            slo = sl.get(name)
            if slo is None:
                res["MISSING"].append({"rid": rid, "key": g.get("key"), "leg": name})
                continue
            if (glo.get("book") != slo.get("book")) or (glo.get("order_id") and slo.get("order_id")
                                                         and str(glo["order_id"]) != str(slo["order_id"])):
                res["BOOK_OR_ID"].append({"rid": rid, "leg": name})
            ga, sa = _f(glo.get("asked_stake")), _f(slo.get("asked_stake"))
            gf, sf = _f(glo.get("filled_stake")), _f(slo.get("filled_stake"))
            if ga is not None and (sa is None or sa < ga - TOL):
                res["STAKE_LOWER"].append({"rid": rid, "leg": name, "field": "asked_stake"})
            if gf is not None and (sf is None or sf < gf - TOL):
                res["STAKE_LOWER"].append({"rid": rid, "leg": name, "field": "filled_stake"})
            elif gf is not None and sf is not None and sf > gf + TOL:
                res["NEWER_FILL"].append({"rid": rid, "leg": name})
    for rid, s in actual.items():
        if inside(s) and rid not in expected:
            res["EXTRA"].append({"rid": rid, "key": s.get("key"), "day": registry._row_day(s)})
    return res


FAIL_KINDS = ("MISSING", "STAKE_LOWER", "BOOK_OR_ID")


def verdict(res):
    return "FAIL" if any(res.get(k) for k in FAIL_KINDS) else "PASS"


def gmail_rows(M, days):
    """Ledger rows from the executor's own 'Bets LIVE:' emails in the last `days` days, oldest email first. None if any
    email that claims to be a live run email cannot be read (exactly bot_orders()'s rule: unreadable is not empty)."""
    import executor as ex
    since = (datetime.now(timezone.utc) - timedelta(days=days)).strftime("%d-%b-%Y")
    typ, data = M.uid("SEARCH", None, "SUBJECT", '"Bets LIVE:"', "SINCE", since)
    if typ != "OK":
        return None, 0
    rows, n = [], 0
    for uid in (data[0].split() if data and data[0] else []):
        typ, d = M.uid("FETCH", uid, "(RFC822)")
        if typ != "OK" or not d or not d[0]:
            return None, n
        raw = d[0][1]
        msg = email.message_from_bytes(raw)
        subj = str(email.header.make_header(email.header.decode_header(msg.get("Subject") or "")))
        if not subj.startswith("Bets LIVE:"):
            continue
        txt = ex.body_text(raw)
        i = txt.rfind("LEDGER (machine-readable")
        if i < 0:
            return None, n
        rr, _ = json.JSONDecoder().raw_decode(txt[txt.index("[", i):])
        rows.extend(rr)
        n += 1
    return rows, n


def put_private(path, doc):
    """Write one JSON file to the private registry repo (never the registry file itself). True on success."""
    if path == registry.PATH:
        raise ValueError("the parity check never writes the bot's registry")
    st, cur = registry._call("GET", f"{registry.API}/repos/{registry.REPO}/contents/{path}")
    sha = cur.get("sha") if st == 200 and isinstance(cur, dict) else None
    body = {"message": "registry parity (read-only check)", "content": base64.b64encode(
        json.dumps(doc, indent=1, sort_keys=True).encode()).decode()}
    if sha:
        body["sha"] = sha
    st, _ = registry._call("PUT", f"{registry.API}/repos/{registry.REPO}/contents/{path}", body)
    return st in (200, 201)


def main():
    import executor as ex
    now = datetime.now(timezone.utc)
    days = registry.KEEP_DAYS
    cut_day = (now - timedelta(days=days)).strftime("%Y-%m-%d")
    store = registry.load()
    if store is None:
        print("registry parity: UNANSWERED - private store unreadable")
        ex.tg_push("REGISTRY PARITY: UNANSWERED", "The daily store-vs-Gmail check could not read the private store.")
        return 1
    M = ex.imap_open()
    try:
        rows, n_mail = gmail_rows(M, days)
    finally:
        try:
            M.logout()
        except Exception:
            pass
    if rows is None:
        print(f"registry parity: UNANSWERED - a live run email could not be read ({n_mail} read before it)")
        ex.tg_push("REGISTRY PARITY: UNANSWERED", "The daily store-vs-Gmail check could not read every live run email.")
        return 1
    exp = expected_store(rows)
    res = compare(exp, store.get("orders") or [], cut_day)
    v = verdict(res)
    counts = {k: len(x) for k, x in res.items()}
    inside = sum(1 for r in exp.values() if registry._row_day(r) > cut_day)
    print(f"registry parity {now:%Y-%m-%d}: {v} | emails {n_mail}, orders compared {inside} | "
          + ", ".join(f"{k} {c}" for k, c in counts.items()))
    try:
        st, cur = registry._call("GET", f"{registry.API}/repos/{registry.REPO}/contents/{OUT_PATH}")
        hist = json.loads(base64.b64decode(cur["content"]).decode()).get("results", []) if st == 200 else []
    except Exception:
        hist = []
    hist = [h for h in hist if h.get("day") != now.strftime("%Y-%m-%d")] + [
        {"day": now.strftime("%Y-%m-%d"), "checked_utc": now.strftime("%Y-%m-%dT%H:%M:%SZ"), "verdict": v,
         "emails": n_mail, "orders_compared": inside, "counts": counts, "details": res}]
    hist = hist[-KEEP_RESULTS:]
    streak = 0
    for h in reversed(hist):
        if h.get("verdict") != "PASS":
            break
        streak += 1
    ok = put_private(OUT_PATH, {"results": hist, "clean_days_in_a_row": streak})
    print(f"  clean days in a row: {streak} of 7 needed | result {'stored' if ok else 'NOT stored'} in the private repo")
    if v == "FAIL":
        ex.tg_push("REGISTRY PARITY: FAIL",
                   "The private order store does not match the Gmail order registry: "
                   + ", ".join(f"{k} {counts[k]}" for k in FAIL_KINDS if counts[k])
                   + ". The bot still falls back to Gmail, so nothing is unprotected - but the switch-off-Gmail clock "
                     "restarts. Details in the private repo (ops/registry_parity.json).")
    return 0


if __name__ == "__main__":
    sys.exit(main())
