"""PAID DATA OFF switch (Peter, Dec 21 2026 8:01 AM: "Stop all paid data consumption immediately"). The committed file
PAID_DATA_OFF at the repo root means: paid feeds are switched off ON PURPOSE. Jobs that need a paid key skip cleanly and
the watchdogs do not report that planned silence as an outage. Delete the file (with Peter's approval) to restore."""
import os

ROOT = os.path.dirname(os.path.abspath(__file__))


def paid_off():
    return os.path.exists(os.environ.get("PAID_DATA_FLAG") or os.path.join(ROOT, "PAID_DATA_OFF"))


def telegram_off():
    """TELEGRAM OFF (Peter, Dec 21 8:18 AM: "turn all telegram off"): no Telegram message of any kind while the committed
    file TELEGRAM_OFF exists. Logged instead. Delete the file (with Peter's approval) to restore."""
    return os.path.exists(os.environ.get("TELEGRAM_OFF_FLAG") or os.path.join(ROOT, "TELEGRAM_OFF"))
