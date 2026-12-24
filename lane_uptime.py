"""Weekly bot uptime per lane (Dec 7, Peter: "It's been down a lot").

For the last full week (Mon-Sun, ET) it reads the private registry's lane_outages (and any block still open) and
prints, per live lane, the share of BETTING HOURS (9 AM to midnight ET) in which the lane was able to bet, with every
outage listed. A block on ALL LANES (the Nov 28 BOT BLOCKED guard) counts against every lane. Rule limits (caps, daily
risk, prices) are not outages and never appear. Sends the summary to Peter on ntfy (only) when NTFY_TOPIC is set.
Counts and times only. Read-only on the registry.

Limit, stated on the message itself: a block is recorded from the first run that SAW it (a refused play, or the
check the bot runs every pass) to the first run that proved the lane healthy again."""
import os
import sys
import urllib.request
from datetime import datetime, timedelta, timezone
from zoneinfo import ZoneInfo

import registry

ET = ZoneInfo("America/New_York")
LABEL = {"rules": "Lane 1", "board": "Board", "dogs": "DOGS", "12k": "12K", "bm1": "BM1", "r1": "R1", "ncs": "NCS", "misprice": "MISPRICE"}
SWITCH = {"rules": "EXEC_RULES_LIVE", "board": "EXEC_BOARD_LIVE", "dogs": "EXEC_DOGS_LIVE", "12k": "EXEC_12K_LIVE",
          "bm1": "EXEC_BM1_LIVE", "r1": "EXEC_R1_LIVE", "ncs": "EXEC_NCS_LIVE", "misprice": "EXEC_MISPRICE_LIVE"}
OPEN_H, CLOSE_H = 9, 24


def _t(s):
    return datetime.fromisoformat(str(s).replace("Z", "+00:00"))


def live_lanes():
    if (os.environ.get("EXEC_LIVE") or "off").strip().lower() != "on":   # px_live.LIVE, exactly
        return []
    out = []
    for k, v in SWITCH.items():
        val = (os.environ.get(v) or ("1" if k == "rules" else "off")).strip().lower()
        if (val != "0") if k == "rules" else (val == "on"):
            out.append(k)
    return out


def betting_windows(week_start_et):
    return [(datetime(d.year, d.month, d.day, OPEN_H, tzinfo=ET),
             datetime(d.year, d.month, d.day, tzinfo=ET) + timedelta(hours=CLOSE_H))
            for d in (week_start_et + timedelta(days=i) for i in range(7))]


def week_report(outages, blocks, lanes, week_start_et, now):
    wins = betting_windows(week_start_et)
    total = sum((b - a for a, b in wins), timedelta(0))
    spans = [(o["lane"], _t(o["start"]), _t(o["end"]), o.get("why") or "") for o in outages if o.get("start") and o.get("end")]
    spans += [(k, _t(b["since"]), now, (b.get("why") or "") + " (still open)") for k, b in (blocks or {}).items() if b.get("since")]
    lines, detail = [], []
    for lane in lanes:
        mine = [sp for sp in spans if sp[0] in (lane, "all")]
        cuts = []                                   # each outage clipped to betting hours
        for who, a, b, why in mine:
            parts = [(max(a, w0), min(b, w1)) for w0, w1 in wins if min(b, w1) > max(a, w0)]
            if parts:
                cuts += parts
                mins = int(sum((y - x for x, y in parts), timedelta(0)).total_seconds() // 60)
                detail.append(f"  {LABEL.get(who, 'ALL LANES')}: {a.astimezone(ET):%a %b %-d %-I:%M %p} - "
                              f"{b.astimezone(ET):%a %b %-d %-I:%M %p} ET ({mins} min in betting hours): {why[:120]}")
        down, end = timedelta(0), None              # union, so overlapping outages are not counted twice
        for x, y in sorted(cuts):
            if end is None or x > end:
                down += y - x
                end = y
            elif y > end:
                down += y - end
                end = y
        down = min(down, total)
        pct = 100.0 * (1 - down / total)
        lines.append(f"{LABEL[lane]} {pct:.1f}%" + (f" ({int(down.total_seconds() // 60)} min down)" if down else ""))
    return lines, sorted(set(detail))


def main(now=None):
    now = now or datetime.now(timezone.utc)
    today = now.astimezone(ET).date()
    start = today - timedelta(days=today.weekday() + 7)          # last full Mon-Sun week
    week_start_et = datetime(start.year, start.month, start.day, tzinfo=ET)
    blocks, outages = registry.lane_blocks()
    if blocks is None:
        print("lane uptime: registry unreadable - no report")
        return 1
    lines, detail = week_report(outages, blocks, live_lanes(), week_start_et, now)
    head = f"Bot uptime, week of {start:%b %-d} (betting hours 9 AM - midnight ET)"
    body = " | ".join(lines) + ("\n" + "\n".join(detail) if detail else "\nNo outages recorded.") + \
        "\n(Recorded from the first run that saw each block to the first run that proved the lane healthy.)"
    print(head)
    print(body)
    topic = os.environ.get("NTFY_TOPIC", "")
    if topic:
        try:
            req = urllib.request.Request(f"https://ntfy.sh/{topic}", data=body.encode(), method="POST",
                                         headers={"Title": head.encode("ascii", "ignore").decode()})
            urllib.request.urlopen(req, timeout=15).read()
        except Exception as ex:
            print(f"ntfy send failed: {type(ex).__name__}")
            return 1
    return 0


if __name__ == "__main__":
    sys.exit(main())
