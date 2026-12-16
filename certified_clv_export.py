#!/usr/bin/env python3
"""CERTIFIED CLV PER TRACKER ROW (Dec 16; Peter directed certified and indicative CLV be kept as separate columns,
and Muse asked for the certified figure on every tracker row so the official tracker's certified column can be
populated and reconciled).

READ-ONLY. Reads the tracker and clv_ledger's stored state; computes nothing new and fetches nothing. A row is
CERTIFIED exactly when clv_ledger's own headline would count it:
  - it has a stored CLV and is not a stale/orphan key (clv_stale.stale_map),
  - it carries no sticky fixture_doubt marker and its fixture is not unvalidatable (clv_ledger.fixture_check),
  - its close is a verified same-line Pinnacle close (clv_std.close_verified: "own line" or "moneyline").
Every other row is listed with certified=N and the reason, never dropped and never given a substitute number.

One CSV row per tracker row. No stakes, payouts, balances or account data: identity, prices, the Pinnacle close used
and percentages only. The public log prints counts only; the CSV goes to the private address."""
import tracker_store  # noqa: E402  (every tracker read takes the newest copy)
import csv
import io
import json
import os
import smtplib
import sys
from collections import Counter
from datetime import datetime, timezone
from email import encoders
from email.mime.base import MIMEBase
from email.mime.multipart import MIMEMultipart
from email.mime.text import MIMEText

import clv_ledger as cl
import clv_stale as cstale
import clv_std as cs
import tracker_build as tb

COLS = ["tracker_key", "placed", "game_start", "league", "book", "source", "game", "bet", "price",
        "entry_am_after_fee", "pinnacle_close_fair_am", "pinnacle_close_p", "close_how", "close_tick_min_pre_start",
        "certified", "certified_clv_pct", "not_certified_reason"]


def rows(tracker, st):
    bets = st.get("bets") or {}
    stale = cstale.stale_map(bets, tracker)
    out = []
    for k, b in sorted(tracker.items(), key=lambda kv: str(kv[1].get("placed") or "")):
        rec = bets.get(k) or {}
        s = rec.get("snap") or {}
        r = {"tracker_key": k, "placed": b.get("placed") or s.get("placed"),
             "game_start": b.get("game_start") or s.get("game_start"), "league": b.get("league") or s.get("league"),
             "book": b.get("book"), "source": b.get("source"), "game": b.get("game") or s.get("game"),
             "bet": b.get("bet"), "price": b.get("price"),
             "entry_am_after_fee": rec.get("eff_am"), "pinnacle_close_fair_am": rec.get("close_am"),
             "pinnacle_close_p": rec.get("close_p"), "close_how": rec.get("how"),
             "close_tick_min_pre_start": rec.get("age_min"), "certified": "N", "certified_clv_pct": "",
             "not_certified_reason": ""}
        if not rec:
            why = "not in the CLV ledger"
        elif rec.get("clv") is None:
            why = rec.get("why") or ("not scored yet" if not rec.get("done") else "not scored")
        elif k in stale:
            why = "stale ledger key (superseded tracker row)"
        elif rec.get("fixture_doubt"):
            why = "fixture doubt (game identity not established)"
        elif cl.fixture_check(st, rec)[0] == "unvalidatable" and not (
                (rec.get("fixture_ok") or {}).get("fixture") and rec["fixture_ok"]["fixture"] == rec.get("fixture")):
            why = "fixture unvalidatable: " + cl.fixture_check(st, rec)[1]
        elif not cs.close_verified(rec.get("how")):
            why = f"close not same-line verified ({rec.get('how')})"
        else:
            why = ""
            r["certified"], r["certified_clv_pct"] = "Y", round(100 * rec["clv"], 3)
        r["not_certified_reason"] = why
        out.append(r)
    return out


def main():
    if not tb.PASS:
        print("certified CLV export: TRACKER_PASSPHRASE not set; skipped")
        return 1
    tracker = tracker_store.load().get("bets") or {}
    st = tb.dec(json.load(open(cl.STATE)))
    out = rows(tracker, st)
    n_cert = sum(1 for r in out if r["certified"] == "Y")
    why = Counter(r["not_certified_reason"] for r in out if r["certified"] != "Y")
    print(f"tracker rows {len(out)} | certified {n_cert} | not certified {len(out) - n_cert}")
    for w, n in why.most_common(12):
        print(f"  {n} x {w[:70]}")
    today = datetime.now(timezone.utc).strftime("%Y-%m-%d")
    body = (f"VALUE LAB CERTIFIED CLV RECORDS {today} - one row per tracker row (attached certified_clv.csv).\n"
            f"Tracker rows {len(out)}; certified {n_cert}; not certified {len(out) - n_cert}.\n"
            "certified=Y only where clv_ledger's headline counts the row: stored CLV, not stale, fixture established, "
            "and a verified same-line Pinnacle no-vig close ('own line' or 'moneyline'). certified_clv_pct = "
            "(close p x entry decimal after fees - 1) x 100. Every other row has certified=N and its reason; no "
            "substitute number is given. No stakes or dollar figures.\n\nNot certified, by reason:\n"
            + "\n".join(f"  {n} x {w}" for w, n in why.most_common()))
    buf = io.StringIO()
    w = csv.DictWriter(buf, fieldnames=COLS, extrasaction="ignore")
    w.writeheader()
    w.writerows(out)
    import executor as ex
    user, pw, to = ex.gmail()
    m = MIMEMultipart()
    m["Subject"], m["From"], m["To"] = f"VALUE LAB CERTIFIED CLV RECORDS {today}", user, to
    m.attach(MIMEText(body, "plain", "utf-8"))
    part = MIMEBase("text", "csv")
    part.set_payload(buf.getvalue().encode("utf-8"))
    encoders.encode_base64(part)
    part.add_header("Content-Disposition", "attachment", filename="certified_clv.csv")
    m.attach(part)
    with smtplib.SMTP_SSL("smtp.gmail.com", 465, timeout=120) as sv:
        sv.login(user, pw)
        sv.sendmail(user, [to], m.as_string())
    print("sent privately (counts above)")
    return 0


if __name__ == "__main__":
    sys.exit(main())
