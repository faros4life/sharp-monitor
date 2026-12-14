"""Dec 14: structure of OddsPapi /historical-odds (pinnacle+30) - keys and shapes only, plus the newest tick per market."""
import json, os, urllib.parse, urllib.request
KEY = os.environ["ODDSPAPI_KEY"].strip()
q = urllib.parse.urlencode({"fixtureId": "id1400003171516140", "bookmakers": "pinnacle+30", "apiKey": KEY})
d = json.loads(urllib.request.urlopen(urllib.request.Request(f"https://api.oddspapi.io/v4/historical-odds?{q}",
    headers={"Accept": "application/json", "User-Agent": "sharp-monitor-clv"}), timeout=40).read().decode())
def skel(o, depth=0, maxd=7):
    pad = "  " * depth
    if depth > maxd: return
    if isinstance(o, dict):
        ks = list(o)
        print(pad + f"dict {len(ks)} keys: {ks[:6]}")
        for k in ks[:3]:
            print(pad + f" [{k}]"); skel(o[k], depth + 1)
    elif isinstance(o, list):
        print(pad + f"list {len(o)}"); 
        if o: skel(o[-1], depth + 1)
    else:
        print(pad + repr(o)[:60])
skel(d)
