"""READ-ONLY. Why does a bot tracker row have no lane? (Peter, Dec 17: "Fix the Novig order ID and lane
attribution defect. Do not guess.")

For every tracker row with source == "bot" since live_ledger.START_UTC that live_ledger.account() did not
place in a play, print one line naming the reason, from these mutually exclusive buckets:

  ID_IN_LEDGER      a ledger order/fill/venue id equals one of the row's own ids (order_ref or the parts of
                    its row id) - a verifiable link the matcher failed to use
  PLAY_UNRESOLVED   the row sits in account()'s "unresolved" list (lane conflict, manual-same, etc.)
  PLAY_NO_FILL      a ledger order exists on the same game+market+side but the ledger saw no confirmed fill
  PLAY_AMBIGUOUS    ledger plays exist on the same game+market, but none on this row's side / more than one
  NO_LEDGER_ORDER   no ledger order on this game at all inside the window

Writes nothing. PUBLIC LOG = AGGREGATE COUNTS ONLY (Peter, Dec 17). The per-row detail (game, bet, ids, matched
ledger order) goes to a CSV emailed privately to EMAIL_TO under the subject prefix "ATTRIBUTION DIAG:" - never
"Bets", so no ledger reader can take it for a registry row. No stakes, prices or balances anywhere.
"""
import collections
import csv
import os
import sys

import live_ledger as ll


def ids_of_row(i, b):
    out = {ll.norm_ref(b.get("order_ref"))} if b.get("order_ref") else set()
    for part in str(i).split("|")[1:]:
        if len(part) >= 8:
            out.add(part)
    return {x for x in out if x}


def main():
    src = ll.load()
    if not src:
        print("tracker not readable - no TRACKER_PASSPHRASE")
        return 1
    L, B, C = src
    acct = ll.account(L, B, C, ll.feed_alerts())
    placed = ll.lane_of_rows(acct)
    unres = {i: u for u in acct.get("unresolved") or [] for i in u.get("rows") or []}

    cur = ll.latest(L)
    fills, vmap = ll.fill_index(cur)
    ledger_ids = set(fills) | set(vmap) | set(vmap.values())
    orders = []
    for (kind, rid), (first, o) in cur.items():
        if kind != "order":
            continue
        t = str(o.get("decided_utc") or first or "")
        key = ll.strip_key(o.get("key"))
        lg, game, mk, side = (key.split("|") + [None] * 4)[:4]
        oid_set = set()
        for _nm, lo in ll.legs(o):
            for f in ("order_id", "client_id"):
                if lo.get(f):
                    oid_set.add(ll.norm_ref(lo.get(f)))
        ledger_ids |= oid_set
        ok = any(ll.leg_fill(lo, fills, vmap)[0] for _nm, lo in ll.legs(o))
        orders.append({"t": t, "lg": lg, "game": game, "mk": mk, "side": side, "lane": ll.row_lane(o),
                       "ids": oid_set, "ok": ok, "voided": bool(o.get("voided"))})

    anyid = collections.defaultdict(set)     # every string value anywhere in a ledger event -> (kind, id)
    def _walk(x, tag):
        if isinstance(x, dict):
            for v in x.values():
                _walk(v, tag)
        elif isinstance(x, list):
            for v in x:
                _walk(v, tag)
        elif isinstance(x, str) and len(x) >= 8:
            anyid[ll.norm_ref(x)].add(tag)
    for (kind, rid), (_f, d) in cur.items():
        _walk(d, (kind, rid))
        anyid[str(rid)].add((kind, rid))
    order_by_rid = {rid: o for (kind, rid), (_f, o) in cur.items() if kind == "order"}

    rows = [(i, b) for i, b in B.items() if b.get("source") == "bot" and i not in placed
            and (str(b.get("first_seen") or "") >= ll.START_UTC or str(b.get("game_start") or "") >= ll.START_UTC)]
    rows.sort(key=lambda r: str(r[1].get("first_seen") or r[1].get("game_start") or ""))
    detail = []
    # Dec 17: map every ledger leg id (order_id and client_id) to its play key + lane, for the E2 diagnosis
    id_play = {}
    for (kind, rid), (first, o) in cur.items():
        if kind != "order":
            continue
        for _nm, lo in ll.legs(o):
            for f in ("order_id", "client_id"):
                if lo.get(f):
                    id_play[ll.norm_ref(lo[f])] = (ll.strip_key(o.get("key")), str(ll.row_lane(o)),
                                                   bool(o.get("voided")), str(o.get("decided_utc") or first or "") >= ll.START_UTC)
    nvx = ll.novig_fill_clients()
    e2c = collections.Counter()
    print(f"bot tracker rows since {ll.START_UTC}: "
          f"{sum(1 for b in B.values() if b.get('source') == 'bot')} total, {len(rows)} with no ledger lane")
    print(f"ledger: {len(orders)} orders, {len(fills)} fill records, {len(vmap)} venue-id maps")
    nvx = ll.novig_fill_clients()
    fill_cids = {c for v in nvx.values() for c in v if c}
    leg_cids = {str(lo.get("client_id")) for (k, _r), (_f, o) in cur.items() if k == "order" for _n, lo in ll.legs(o)
                if lo.get("client_id")}
    nv_legs = sum(1 for (k, _r), (_f, o) in cur.items() if k == "order" for _n, lo in ll.legs(o)
                  if "novig" in str(lo.get("book") or "").lower())
    nv_legs_cid = sum(1 for (k, _r), (_f, o) in cur.items() if k == "order" for _n, lo in ll.legs(o)
                      if "novig" in str(lo.get("book") or "").lower() and lo.get("client_id"))
    print(f"novig fill index: {len(nvx)} outcomes, {len(fill_cids)} clientIds; ledger legs with a client_id: "
          f"{len(leg_cids)}; Novig legs {nv_legs} (with client_id {nv_legs_cid}); clientIds in BOTH: {len(fill_cids & leg_cids)}")
    try:
        import registry as _rg
        _d, _w = _rg.read_json("snapshot/novig_fills.json")
        f_oids = {str(f.get("orderId")) for f in (_d or {}).get("fills") or [] if f.get("orderId")}
        f_cids = {str(f.get("clientId")) for f in (_d or {}).get("fills") or [] if f.get("clientId")}
    except Exception:
        f_oids, f_cids = set(), set()
    leg_oids = {ll.norm_ref(lo.get("order_id")) for (k, _r), (_f, o) in cur.items() if k == "order" for _n, lo in ll.legs(o)
                if lo.get("order_id")}
    vm_vals, vm_keys = set(vmap.values()), set(vmap)
    print(f"novig fill orderIds {len(f_oids)}: in leg order_id {len(f_oids & leg_oids)}, in venue-id map values "
          f"{len(f_oids & vm_vals)}, in venue-id map keys {len(f_oids & vm_keys)}; fill clientIds in venue-id map keys "
          f"{len(f_cids & vm_keys)}, in leg order_id {len(f_cids & leg_oids)}, in fill-record keys {len(f_cids & set(fills))}")
    print()
    cnt = collections.Counter()
    for i, b in rows:
        rid = ids_of_row(i, b)
        hit = [o for o in orders if o["ids"] & rid] or ([{"lane": "?", "ok": True}] if rid & ledger_ids else [])
        tags = set().union(*[anyid.get(x, set()) for x in rid]) if rid else set()
        ev_orders = sorted({t[1] for t in tags if t[0] == "order"})
        ev_kinds = sorted({t[0] for t in tags})
        same = [o for o in orders if ll.same_game(o["game"], b.get("game")) and ll.near(o["lg"], o["t"], b)]
        mk = ll.market_of_bet(b.get("bet"))
        same_mk = [o for o in same if o["mk"] == mk]
        side_ok = [o for o in same_mk if (mk == "total" and ll.side_word(b.get("bet")) == o["side"])
                   or (mk == "side" and ll.toks(o["side"]) & ll.toks(b.get("bet")))]
        if hit:
            k = "ID_IN_LEDGER"
            det = f"lanes {sorted({str(o['lane']) for o in hit})} filled={[o['ok'] for o in hit]}"
        elif i in unres:
            k = "PLAY_UNRESOLVED"
            det = unres[i].get("why")
        elif side_ok and not any(o["ok"] for o in side_ok):
            k = "PLAY_NO_FILL"
            det = f"lanes {sorted({str(o['lane']) for o in side_ok})} voided={[o['voided'] for o in side_ok]}"
        elif same_mk or same:
            k = "PLAY_AMBIGUOUS"
            det = (f"same game {len(same)}, same market {len(same_mk)}, same side {len(side_ok)}; "
                   f"lanes {sorted({str(o['lane']) for o in same})} filled={[o['ok'] for o in side_ok]}")
        else:
            k = "NO_LEDGER_ORDER"
            det = ""
        if k != "ID_IN_LEDGER" and tags:
            k = "ID_IN_LEDGER_EVENT"
            det = f"row id found in ledger event kinds {ev_kinds}"
        cnt[k] += 1
        cnt[("venue", str(i).split("|")[0], k)] += 1
        ev_lanes = sorted({str(ll.row_lane(order_by_rid[r])) for r in ev_orders if r in order_by_rid})
        oc = ll.novig_outcome(i)
        e2 = ""
        if oc:
            fc = {ll.norm_ref(c) for c in nvx.get(oc, set())}
            hit = {c: id_play.get(c) for c in fc}
            plays = {v[0] for v in hit.values() if v}
            lanes_ = {v[1] for v in hit.values() if v}
            kind_ = ("no fill record" if not fc else "app/no-clientId fill" if "" in fc else
                     "clientId not in ledger" if any(v is None for v in hit.values()) else
                     f"{len(plays)} plays" if len(plays) > 1 else "1 play")
            e2c[kind_ + (f" / {len(lanes_)} lane(s)" if plays else "")] += 1
            pk = next(iter(plays)) if len(plays) == 1 else None
            fate = ("in plays" if pk and any(p.get("key") == pk for p in acct.get("plays") or []) else
                    "excluded" if pk and any(x.get("key") == pk for x in acct.get("excluded") or []) else
                    "unresolved" if pk and any(x.get("key") == pk for x in acct.get("unresolved") or []) else "not in account")
            vflags = sorted({(v[2], v[3]) for v in hit.values() if v})
            e2 = f"{kind_}; plays {len(plays)}; lanes {sorted(lanes_)}; play {fate}; (voided, in-window) {vflags}"
            if pk:
                e2c["play " + fate + f" voided/in-window {vflags}"] += 1
        detail.append([str(b.get("first_seen") or b.get("game_start"))[:10], b.get("book"), b.get("game"), b.get("bet"), i,
                       b.get("order_ref") or "", k, det, ";".join(map(str, ev_orders)), ";".join(ev_lanes), ";".join(ev_kinds), e2])
    for k, n in sorted(cnt.items(), key=lambda kv: str(kv[0])):
        print(f"{n:4d} {' / '.join(k) if isinstance(k, tuple) else k}")
    for k, n in sorted(e2c.items()):
        print(f"{n:4d} novig rows: {k}")
    path = "attribution_diag_detail.csv"
    with open(path, "w", newline="") as f:
        w = csv.writer(f)
        w.writerow(["date", "book", "game", "bet", "tracker_row_id", "order_ref", "bucket", "detail",
                    "ledger_orders_with_same_id", "their_lanes", "ledger_event_kinds_with_same_id", "novig_fill_link"])
        w.writerows(detail)
    if os.environ.get("GMAIL_APP_PASSWORD"):
        email_csv(path, {k: v for k, v in cnt.items() if isinstance(k, str)})
    else:
        print("detail not emailed (no mail credentials) - detail stays on the runner only")
    return 0


def email_csv(path, counts):
    import smtplib
    from email import encoders
    from email.mime.base import MIMEBase
    from email.mime.multipart import MIMEMultipart
    from email.mime.text import MIMEText
    user, pw = os.environ["GMAIL_ADDRESS"], os.environ["GMAIL_APP_PASSWORD"]
    to = os.environ.get("EMAIL_TO") or user
    msg = MIMEMultipart()
    msg["Subject"] = "ATTRIBUTION DIAG: bot rows with no ledger lane (" + ", ".join(f"{k} {v}" for k, v in sorted(counts.items())) + ")"
    msg["From"], msg["To"] = user, to
    msg.attach(MIMEText("Per-row detail attached. No stakes, prices or balances. Counts in the subject.", "plain", "utf-8"))
    part = MIMEBase("text", "csv")
    part.set_payload(open(path, "rb").read())
    encoders.encode_base64(part)
    part.add_header("Content-Disposition", "attachment", filename=os.path.basename(path))
    msg.attach(part)
    with smtplib.SMTP_SSL("smtp.gmail.com", 465, timeout=30) as s:
        s.login(user, pw)
        s.sendmail(user, [to], msg.as_string())
    print("detail emailed privately")


if __name__ == "__main__":
    sys.exit(main())
