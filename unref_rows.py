"""The ledger rows that carry NO order reference (Dec 5) - the pile Muse offered to match against its own 54
Lane 1 rows by game and line. Identity fields only: game, league, line, side, book, lane, dates, verdict.
No stakes, no balances, no prices that could be read as money. Read-only."""
import os
import executor as ex

DAYS = int(os.environ.get("UR_DAYS", "") or "45")


def main():
    M = ex.imap_open()
    try:
        ex.bot_orders(M, days=DAYS)
        rows = list(ex.LEDGER_ROWS)
    finally:
        try:
            ex.imap_close(M)
        except Exception:
            pass
    print(f"ledger rows in the last {DAYS} days: {len(rows)}")
    live = [r for r in rows if isinstance(r, dict) and r.get("live")]
    unref = [r for r in live if not (r.get("order_ref") or r.get("order_id") or r.get("oid"))]
    print(f"live rows: {len(live)} | with an order reference: {len(live) - len(unref)} | WITHOUT: {len(unref)}")
    print("\ngame | league | market/line | side | book | lane | alert_utc | start_utc | verdict")
    for r in sorted(unref, key=lambda x: str(x.get("start_utc") or "")):
        print(" | ".join(str(x) for x in (
            r.get("game") or (r.get("key") or "")[:60], r.get("sport") or r.get("league") or "",
            f"{r.get('fill_line') if r.get('fill_line') is not None else r.get('alert_line')}",
            r.get("side") or "", r.get("fill_book") or r.get("live_book") or "",
            r.get("lane") or "", str(r.get("alert_utc") or "")[:16], str(r.get("start_utc") or "")[:16],
            r.get("verdict") or "")))


if __name__ == "__main__":
    main()
