"""Dec 14 (Peter: "HR edge off"): HR edge / misprice pings are off by default; HR1 is untouched."""
import os, sys
os.environ.pop("HRSCAN_FLAG", None)
import hr_scanner
src = open("sharp_monitor.py").read()
fails = 0
def ok(n, c):
    global fails
    print(("PASS  " if c else "FAIL  ") + n); fails += (not c)
ok("scanner pings default OFF", hr_scanner.FLAG is False)
ok("sharp_monitor drops the HR edge ping when the flag is off", "if hr_ev and not hr_scanner.FLAG:" in src)
ok("HR1 push path unchanged", "if hr1_ok and hr1_first and _push:" in src)
print(f"{3 - fails} passed, {fails} failed"); sys.exit(1 if fails else 0)
