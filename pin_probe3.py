"""Dec 14: pin_backup on REAL OddsPapi data - main lines only (public odds), counts in the summary."""
import pin_backup as pb
for lg, h, a, s in (("NFL", "Jacksonville Jaguars", "Pittsburgh Steelers", "2026-12-15T01:15:00Z"),
                    ("NHL", "Ottawa Senators", "Buffalo Sabres", "2026-12-14T19:00:00Z"),
                    ("NBA", "Philadelphia 76ers", "Orlando Magic", "2026-12-15T00:00:00Z")):
    bk = pb.bookmaker(lg, h, a, s, fmt="american", alts=True)
    if not bk:
        print(lg, "NO BACKUP", pb.summary()); continue
    for m in bk["markets"]:
        if m["key"] == "alternate_totals":
            print(lg, "alt totals:", len(m["outcomes"]) // 2, "lines"); continue
        print(lg, m["key"], m["last_update"], [(o["name"].split()[-1], o.get("point"), o["price"]) for o in m["outcomes"]])
print("summary:", pb.summary())
