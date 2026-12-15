"""Dec 15 (Peter: "Ok pause it"): HR1 BET NOW pushes are paused by default; HR1_PAUSED=0 restores them."""
src = open("sharp_monitor.py").read()
fails = 0
def ok(name, c):
    global fails
    print(("  PASS " if c else "  FAIL ") + name); fails += (not c)
i_flag, i_pause, i_verify = src.index("_ar.hr1_flag("), src.index('os.environ.get("HR1_PAUSED", "1") != "0"'), src.index("VERIFY THE QUOTE")
ok("pause is on by default (HR1_PAUSED defaults to 1)", 'os.environ.get("HR1_PAUSED", "1") != "0"' in src)
ok("pause sits after the HR1 flag and before the push chain", i_flag < i_pause < i_verify)
blk = src[i_pause:i_verify]
ok("pause clears hr1_ok, so no BET NOW push or Manual Alerts copy", "hr1_ok = False" in blk)
ok("the would-flag verdict is kept on the row", 'a["hr1_would_flag"] = True' in blk)
print(f"{4 - fails} passed, {fails} failed")
raise SystemExit(1 if fails else 0)
