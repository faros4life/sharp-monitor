#!/usr/bin/env python3
"""VALUE LAB export: one CSV row per bot order leg, for Muse's execution and risk grades.

Peter, Nov 29 2026 (approved plan, blocks 5 and 6). Muse cannot read the private bot registry, so this
exports exactly what the two grades need and nothing else: no keys, no account information. Sent as an
email ATTACHMENT, never in the body - bodies truncate silently (CLAUDE.md, clv_report).

STAKES ARE OFF unless EXPORT_STAKES=on. Peter's standing rule is that exports carry no stakes; the
risk grade needs them, and that exception is his to grant. Until he does, the stake columns are blank.

Every tolerance is read from executor.py's own constants, so the grade measures the gate as built:
  LANE 1 / BOARD / R1 / NCS   PX_TOL_CENTS on TOL_BOOKS (ProphetX, Novig); 0 on every other venue
  DOGS                        DOGS_TOL_CENTS, at the alert line only
  12K                         0 - the alert's after-fee price or better, never worse
  spreads and totals          CAP_LINE (-130) reported for reference; it applies to the raw price, not graded here
slippage_cents and tolerance_cents are cents of IMPLIED PROBABILITY (the gate's basis), positive = worse; a leg is a DEFECT only when that
exceeds its lane's tolerance or breaks the cap. Permitted slippage is reported, never called a defect.

Log: counts only. Dollars never reach the public repo or an Actions log.
"""
import csv
import io
import os
import sys
from datetime import datetime, timedelta, timezone

LANES = {"rules": "LANE 1", "rule": "LANE 1", "board": "BOARD V4", "r1": "R1", "ncs": "NCS",
         "dogs": "DOGS", "12k": "12K"}
COLS = ["date_et", "lane", "venue", "leg", "game", "market", "side", "line", "start_utc",
        "alert_price_after_fee", "fill_price_after_fee", "venue_avg_price", "slippage_cents",
        "tolerance_cents", "cap_line", "grade", "status", "reservation_status", "order_ref",
        "asked_stake", "filled_stake"]


def _ex():
    import executor as ex
    return ex


def lane_of(row):
    k = str(row.get("key") or "")
    pre = k.split("|", 1)[0].lower() if "|" in k else ""
    return LANES.get(pre) or LANES.get(str(row.get("source") or "").lower()) or str(row.get("source") or "?")


def tolerance(lane, venue, ex):
    if lane == "12K":
        return 0.0
    if lane == "DOGS":
        return float(ex.DOGS_TOL_CENTS)
    return float(ex.PX_TOL_CENTS) if venue in ex.TOL_BOOKS else 0.0


def slippage(alert, fill, ex):
    """Cents WORSE than the alert, on executor's own cents scale (positive = paid more). None if unreadable."""
    try:
        a, f = float(alert), float(fill)
    except (TypeError, ValueError):
        return None
    if abs(a) < 100 or abs(f) < 100:
        return None          # not a valid American price (e.g. +99): ungraded, never a made-up number
    return round(ex.cents_scale(a) - ex.cents_scale(f), 2)


def prob_cents(alert, fill, lane, venue, ex):
    """(slippage, tolerance) in cents of implied probability - the gate's own basis at an unchanged line.
    The tolerance is the lane's American-cent allowance converted at the alert price, as evaluate() does."""
    s = slippage(alert, fill, ex)
    if s is None:
        return None, None
    a = int(float(alert))
    t_am = tolerance(lane, venue, ex)
    tol = round((ex.american_to_prob(ex.cents_worse(a, int(t_am))) - ex.american_to_prob(a)) * 100, 2)
    return round((ex.american_to_prob(float(fill)) - ex.american_to_prob(a)) * 100, 2), tol


def status_of(lo, is_rest):
    st = str(lo.get("status") or "").lower()
    if st != "placed":
        return st or "unknown"
    f = lo.get("filled_stake")
    if is_rest and not f:
        return "resting"
    if f is None:
        return "unconfirmed"
    a = lo.get("asked_stake")
    try:
        return "filled" if a is None or float(f) >= float(a) - 0.01 else ("partial" if float(f) > 0 else "unfilled")
    except (TypeError, ValueError):
        return "unconfirmed"


def grade(slip, tol):
    """The -130 cap is NOT graded here: executor applies it to the RAW qualification price, and this
    row carries the after-fee price, so a legitimate raw -128 would read as a -131 breach. cap_line is
    reported for reference only."""
    if slip is None:
        return "ungraded"
    if slip <= 0:
        return "at or better"
    return "permitted" if slip <= tol + 0.01 else "DEFECT"


def _pick_rows(rows):
    """One record per order: the same order is stored under the lane-prefixed key AND the bare key, and
    only one of them carries the alert line and price. Prefer the one that does."""
    best = {}
    for row in rows or []:
        legs_ = [row.get("live_order") or {}, row.get("live_rest") or {}] + [x or {} for x in (row.get("live_more") or [])]
        score = (row.get("alert_line") is not None) + (row.get("alert_price_after_fee") is not None)
        for lo in legs_:
            oid = str(lo.get("order_id") or "")
            if oid and (oid not in best or score > best[oid][0]):
                best[oid] = (score, row)
    keep, seen = [], set()
    for row in rows or []:
        if any(best.get(str((lo or {}).get("order_id") or ""), (0, None))[1] is row
               for lo in [row.get("live_order"), row.get("live_rest")] + list(row.get("live_more") or [])) and id(row) not in seen:
            seen.add(id(row)); keep.append(row)
    return keep


def executed(row, lo, venue, ex):
    """(line, after-fee price) the venue actually filled at, or (line, None) when it cannot be stated.
    ProphetX only: its 2% fee on winnings is executor's WIN_FEE and book_check.after_fee is the gate's own
    conversion. Other venues price in their own formats and fee models, so they are not converted here."""
    import book_check as bc
    line = row.get("live_px_line") if venue == "prophetx" and row.get("live_px_line") is not None else row.get("fill_line")
    avg = lo.get("avg_price")
    if venue != "prophetx" or avg is None:
        return line, None
    try:
        a = float(avg)
    except (TypeError, ValueError):
        return line, None
    if abs(a) < 100:
        return line, None
    return line, bc.after_fee(int(round(a)), ex.WIN_FEE.get(venue, 0))


def build(rows, legs, days=2, now=None, stakes=False):
    ex = _ex()
    now = now or datetime.now(ex.lm.ET)
    keep = {(now - timedelta(days=d)).date().isoformat() for d in range(days)}
    res = {}
    for L in legs or []:
        res.setdefault(str(L.get("key") or "").lower(), set()).add(str(L.get("status") or "?"))
    out, seen = [], set()
    for row in _pick_rows(rows):
        day = ""
        for f in ("decided_utc", "run_start_utc", "alert_utc"):
            try:
                day = datetime.fromisoformat(str(row.get(f)).replace("Z", "+00:00")).astimezone(ex.lm.ET).date().isoformat()
                break
            except Exception:
                continue
        if day not in keep:
            continue
        lane = lane_of(row)
        parts = str(row.get("key") or "").split("|")
        if parts and parts[0].lower() in LANES:
            parts = parts[1:]
        game, market, side = (parts + ["", "", ""])[1:4] if len(parts) >= 4 else ("", "", "")
        legs_ = [("take", row.get("live_order") or {}, False), ("rest", row.get("live_rest") or {}, True)]
        legs_ += [("remainder", x or {}, False) for x in (row.get("live_more") or [])]
        for name, lo, is_rest in legs_:
            if not lo or str(lo.get("status") or "").lower() in ("", "none"):
                continue
            oid = str(lo.get("order_id") or "")
            if oid and oid in seen:
                continue
            seen.add(oid)
            venue = str(lo.get("book") or row.get("live_book") or "")
            st = status_of(lo, is_rest)
            alert, aline = row.get("alert_price_after_fee"), row.get("alert_line")
            eline, eaf = executed(row, lo, venue, ex)
            basis = (row.get("grade_basis") or {}).get(f"{venue}|{eline}")
            if st not in ("filled", "partial"):
                g, slip, tol = "no fill", None, None
            elif venue != "prophetx":
                g, slip, tol = f"ungraded ({venue} fee model not applied)", None, None
            elif eaf is None or alert is None:
                g, slip, tol = "ungraded (price missing)", None, None
            elif basis:
                # Exactly the gate's comparison, on the price that actually filled instead of the frozen one.
                slip = round((ex.american_to_prob(eaf) - basis["credit"] - basis["alert_cost"]) * 100, 2)
                tol = round(basis["tol"] * 100, 2)
                g = "at or better" if slip <= 1e-6 else ("permitted" if slip <= tol + 1e-6 else "DEFECT")
            elif aline is not None and eline is not None and float(aline) != float(eline):
                g, slip, tol = "line differs (not graded: row predates the stored gate basis)", None, None
            else:
                slip, tol = prob_cents(alert, eaf, lane, venue, ex)
                g = grade(slip, tol)
            cap = ex.CAP_LINE if (market == "total" or (market == "side" and aline is not None)) else None
            out.append({
                "date_et": day, "lane": lane, "venue": venue, "leg": name, "game": game, "market": market,
                "side": side, "line": eline if eline is not None else aline, "start_utc": row.get("start_utc"),
                "alert_price_after_fee": alert, "fill_price_after_fee": eaf, "venue_avg_price": lo.get("avg_price"),
                "slippage_cents": slip, "tolerance_cents": tol, "cap_line": cap, "grade": g, "status": st,
                "reservation_status": ";".join(sorted(res.get(str(row.get("key") or "").lower(), set())
                                                      | res.get("|".join(parts).lower(), set()))),
                "order_ref": oid[-12:],
                "asked_stake": lo.get("asked_stake") if stakes else "",
                "filled_stake": lo.get("filled_stake") if stakes else "",
            })
    return out


def to_csv(rows):
    buf = io.StringIO()
    w = csv.DictWriter(buf, fieldnames=COLS, extrasaction="ignore")
    w.writeheader()
    for r in rows:
        w.writerow(r)
    return buf.getvalue()


def send(rows, slot):
    import smtplib
    from email import encoders
    from email.mime.base import MIMEBase
    from email.mime.multipart import MIMEMultipart
    from email.mime.text import MIMEText
    ex = _ex()
    user, pw, to = ex.gmail()
    day = datetime.now(ex.lm.ET).date().isoformat()
    n_def = sum(1 for r in rows if str(r["grade"]).startswith("DEFECT"))
    body = (f"VALUE LAB EXPORT - bot order legs, {day} {slot}\n\n"
            f"legs: {len(rows)} | execution DEFECTS: {n_def} | stakes included: "
            f"{'yes' if (os.environ.get('EXPORT_STAKES') or '').lower() == 'on' else 'NO (exception not granted)'}\n"
            f"Tolerances are executor.py's own constants; positive slippage = worse than the alert.\n")
    m = MIMEMultipart()
    m["Subject"], m["From"], m["To"] = f"VALUE LAB EXPORT {day} {slot}", user, to
    m.attach(MIMEText(body, "plain", "utf-8"))
    part = MIMEBase("text", "csv")
    part.set_payload(to_csv(rows).encode("utf-8"))
    encoders.encode_base64(part)
    part.add_header("Content-Disposition", "attachment", filename=f"value_lab_export_{day}_{slot}.csv")
    m.attach(part)
    with smtplib.SMTP_SSL("smtp.gmail.com", 465, timeout=120) as sv:
        sv.login(user, pw)
        sv.sendmail(user, [to], m.as_string())
    return n_def


def main():
    import registry
    data = registry.load()
    if data is None:
        print("value lab export: registry unreadable - nothing sent")
        return 1
    stakes = (os.environ.get("EXPORT_STAKES") or "").lower() == "on"
    rows = build(data.get("orders") or [], (data.get("unit_reservations") or {}).get("legs") or [], stakes=stakes)
    slot = os.environ.get("EXPORT_SLOT") or "manual"
    n_def = send(rows, slot)
    print(f"value lab export: {len(rows)} legs, {n_def} defect(s), stakes {'on' if stakes else 'off'} - emailed")
    return 0


if __name__ == "__main__":
    sys.exit(main())
