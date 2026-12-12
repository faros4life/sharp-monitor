#!/usr/bin/env python3
"""VALUE LAB export: one CSV row per bot order leg, for Muse's execution and risk grades.

Peter, Nov 29 2026 (approved plan, blocks 5 and 6). Muse cannot read the private bot registry, so this
exports exactly what the two grades need and nothing else: no keys, no account information. Sent as an
email ATTACHMENT, never in the body - bodies truncate silently (CLAUDE.md, clv_report).

STAKES ARE IN UNITS, never dollars (Peter, Nov 29: "units only"). asked_units / filled_units = the leg's
stake divided by its lane's unit (executor.unit_for: Lane 1 and DOGS 300, Board V4 / R1 / NCS / 12K 200);
lane_unit_basis names which unit. EXPORT_STAKES is retired - there is no dollar switch.

Every tolerance is read from executor.py's own constants, so the grade measures the gate as built:
  LANE 1 / BOARD / R1 / NCS   PX_TOL_CENTS on TOL_BOOKS (ProphetX, Novig); 0 on every other venue
  DOGS                        DOGS_TOL_CENTS, at the alert line only
  12K                         standard: PX_TOL_CENTS on ProphetX and Novig, 0 elsewhere (Nov 29)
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
        "asked_units", "filled_units", "lane_unit_basis"]


def _ex():
    import executor as ex
    return ex


_UNIT_KEY = {"LANE 1": "rules", "BOARD V4": "board", "R1": "r1", "NCS": "ncs", "DOGS": "dogs", "12K": "12k"}


def _units(stake, lane, ex):
    """A stake in its lane's units (executor.unit_for). Blank when unreadable - never a dollar figure."""
    if str(lane).startswith("12K v2"):   # Dec 12: the v2 unit is $100 (risk $100 at plus, to win $100 at minus)
        try:
            return round(float(stake) / 100.0, 4)
        except (TypeError, ValueError):
            return ""
    try:
        return round(float(stake) / ex.unit_for(_UNIT_KEY.get(lane)), 4)
    except (TypeError, ValueError, ZeroDivisionError):
        return ""


def lane_of(row):
    # Dec 12 (Peter: "Are you not telling muse fills?"): 12K v2 legs were labelled as the retired 12K and sized on
    # its $200 unit. They carry their own lane name (league, and the NFL tier) and the v2 $100 unit.
    if row.get("k12_v2"):
        k = str(row.get("key") or "")
        lg = "NHL" if "|nhl|" in f"|{k.lower()}|" else "NFL"
        return "12K v2 NHL" if lg == "NHL" else f"12K v2 NFL T{row.get('k12_tier') or '?'}"
    k = str(row.get("key") or "")
    pre = k.split("|", 1)[0].lower() if "|" in k else ""
    return LANES.get(pre) or LANES.get(str(row.get("source") or "").lower()) or str(row.get("source") or "?")


def tolerance(lane, venue, ex):
    # 12K takes use the standard tolerance (Peter, Nov 29: REGISTRY #33 amended to match the live gate).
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


# Venue fee models (CLV venue registry, verified): coefficient on p x (1 - p) per contract of $1 payout.
# The fee RECORDED on the order at execution time (executor.fee_meta -> fee_coef) wins when present: a bet
# taken at one schedule is not re-graded at another. None there means "use the venue model", never "no fee".
VENUE_FEE = {"kalshi": 0.07, "polymarket_us": 0.06, "novig": 0.0}
PM_MAKER_REBATE = -0.0125


def to_prob(v):
    """A venue price as a probability: 0.495 (Novig, probability), 49.5 (cents), or an American -102."""
    try:
        x = float(v)
    except (TypeError, ValueError):
        return None
    if 0 < x < 1:
        return x
    if 1 <= x < 100:
        return x / 100.0
    if abs(x) >= 100:
        return _ex().american_to_prob(x)
    return None


def fee_coef(lo, venue):
    c = lo.get("fee_coef")
    if c is not None:
        try:
            return float(c)
        except (TypeError, ValueError):
            pass
    if venue == "polymarket_us" and lo.get("fee_maker"):
        return PM_MAKER_REBATE
    return VENUE_FEE.get(venue)


def exec_cost(p, coef):
    """Effective cost of $1 of payout after the fee: the price plus coef x p x (1 - p)."""
    return p + coef * p * (1 - p)


def executed(row, lo, venue, ex, runner=None):
    """(line, after-fee COST as implied probability, filled?) for the leg as it actually filled.

    ProphetX: 2% of winnings (executor WIN_FEE) through book_check.after_fee, the gate's own conversion.
    Novig: the fill is not on the bot's row; it is in the home runner's order journal, joined on the
    client id (novig_place returns it as the order id). Its ledger_leg carries the line.
    Kalshi / Polymarket US: the coefficient model above; the stored price format is unconfirmed until the
    first live fill, so to_prob accepts probability, cents or American and anything else is ungraded."""
    import book_check as bc
    line = row.get("live_px_line") if venue == "prophetx" and row.get("live_px_line") is not None else row.get("fill_line")
    if venue == "prophetx":
        try:
            a = float(lo.get("avg_price"))
        except (TypeError, ValueError):
            return line, None, None
        if abs(a) < 100:
            return line, None, None
        return line, ex.american_to_prob(bc.after_fee(int(round(a)), ex.WIN_FEE.get(venue, 0))), None
    if venue == "novig":
        rec = (runner or {}).get(str(lo.get("order_id") or lo.get("client_id") or ""))
        if not rec:
            return line, None, None
        parts = str(rec.get("ledger_leg") or "").split("|")
        try:
            line = float(parts[-2]) if len(parts) >= 3 else line
        except ValueError:
            pass
        p = to_prob(rec.get("avg_price"))
        filled = str(rec.get("status") or "").upper() in ("FILLED", "PARTIAL") or bool(rec.get("filled_qty"))
        if p is None:
            return line, None, filled
        return line, exec_cost(p, fee_coef(lo, venue) or 0.0), filled
    coef = fee_coef(lo, venue)
    p = to_prob(lo.get("avg_price"))
    if p is None or coef is None:
        return line, None, None
    return line, exec_cost(p, coef), None


def build(rows, legs, days=2, now=None, runner=None):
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
            eline, ecost, nfill = executed(row, lo, venue, ex, runner)
            if nfill is not None and st in ("unconfirmed", "unfilled"):
                st = "filled" if nfill else st          # Novig: the runner's journal is the fill record
            basis = (row.get("grade_basis") or {}).get(f"{venue}|{eline}")
            slip = tol = None
            if venue == "novig" and nfill is None and st == "unconfirmed":
                g = "ungraded (novig: not in the runner journal)"   # unread is not unfilled
            elif st not in ("filled", "partial"):
                g = "no fill"
            elif ecost is None or alert is None:
                g = f"ungraded ({venue}: fill price not recorded)" if venue != "prophetx" else "ungraded (price missing)"
            elif basis:
                # Exactly the gate's comparison, on the cost that actually filled.
                slip = round((ecost - basis["credit"] - basis["alert_cost"]) * 100, 2)
                tol = round(basis["tol"] * 100, 2)
                if str(lane).startswith("12K v2") and is_rest and "NFL" in lane:
                    tol = max(tol, float(ex.K12_V2_NFL_BID_CENTS))   # Dec 12: NFL v2 bids rest 1c under fair
                g = "at or better" if slip <= 1e-6 else ("permitted" if slip <= tol + 1e-6 else "DEFECT")
            elif aline is not None and eline is not None and float(aline) != float(eline):
                g = "line differs (not graded: row predates the stored gate basis)"
            else:
                a_cost = ex.american_to_prob(float(alert))
                slip = round((ecost - a_cost) * 100, 2)
                t_am = int(tolerance(lane, venue, ex))
                tol = round((ex.american_to_prob(ex.cents_worse(int(float(alert)), t_am)) - a_cost) * 100, 2)
                if str(lane).startswith("12K v2"):
                    # Dec 12: v2 takes at Pinnacle fair or better (0); NFL resting bids 1c under fair (Peter, 10:29 AM)
                    tol = float(ex.K12_V2_NFL_BID_CENTS) if (is_rest and "NFL" in lane) else 0.0
                g = "at or better" if slip <= 1e-6 else ("permitted" if slip <= tol + 1e-6 else "DEFECT")
            eaf = ex.lm.american(min(max(ecost, 0.01), 0.99)) if ecost is not None else None
            cap = ex.CAP_LINE if (market == "total" or (market == "side" and aline is not None)) else None
            out.append({
                "date_et": day, "lane": lane, "venue": venue, "leg": name, "game": game, "market": market,
                "side": side, "line": eline if eline is not None else aline, "start_utc": row.get("start_utc"),
                "alert_price_after_fee": alert, "fill_price_after_fee": eaf, "venue_avg_price": lo.get("avg_price"),
                "slippage_cents": slip, "tolerance_cents": tol, "cap_line": cap, "grade": g, "status": st,
                "reservation_status": ";".join(sorted(res.get(str(row.get("key") or "").lower(), set())
                                                      | res.get("|".join(parts).lower(), set()))),
                "order_ref": oid[-12:],
                "asked_units": _units(lo.get("asked_stake"), lane, ex),
                "filled_units": _units(lo.get("filled_stake"), lane, ex),
                "lane_unit_basis": ("12k_v2 ($100)" if str(lane).startswith("12K v2") else _UNIT_KEY.get(lane, "rules")),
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
            f"legs: {len(rows)} | execution DEFECTS: {n_def} | stakes in UNITS (stake / lane unit), never dollars\n"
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
    runner = {}
    try:
        import book_live
        for rec in book_live.novig_results() or []:
            for k in (rec.get("client_id"), rec.get("order_id")):
                if k:
                    runner[str(k)] = rec
    except Exception as e:                       # unreadable journal: Novig legs stay ungraded, never guessed
        print(f"value lab export: Novig journal unreadable ({type(e).__name__}) - Novig fills ungraded")
    rows = build(data.get("orders") or [], (data.get("unit_reservations") or {}).get("legs") or [],
                 runner=runner)
    slot = os.environ.get("EXPORT_SLOT") or "manual"
    n_def = send(rows, slot)
    print(f"value lab export: {len(rows)} legs, {n_def} defect(s) - emailed")
    return 0


if __name__ == "__main__":
    sys.exit(main())
