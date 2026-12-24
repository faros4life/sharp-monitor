"""Dec 24: a changed alert feed wakes the alert job right after it is published, before the next pass; no change, no wake."""
import os, stat, subprocess, sys, tempfile
ROOT = os.path.abspath(os.path.join(os.path.dirname(os.path.abspath(__file__)), ".."))
def run(changes):
    with tempfile.TemporaryDirectory() as d:
        b = os.path.join(d, "bin"); os.mkdir(b); log = os.path.join(d, "log")
        def tool(n, s):
            p = os.path.join(b, n); open(p, "w").write("#!/bin/bash\n" + s); os.chmod(p, 0o755)
        tool("gh", f'echo "gh $*" >> {log}\n')
        tool("git", f'[ "$1" = push ] && echo push >> {log}\n[ "$1" = diff ] && exit 1\nexit 0\n')
        tool("sleep", "exit 0\n")
        tool("python", f'echo pass >> {log}\nn=$(grep -c pass {log})\n' + (f'echo "{{\\"alerts\\":[$n]}}" > alerts.json\n' if changes else ""))
        open(os.path.join(d, "alerts.json"), "w").write('{"alerts":[]}')
        subprocess.run(["bash", os.path.join(ROOT, "monitor_loop.sh")], cwd=d, check=True, capture_output=True,
                       env=dict(os.environ, PATH=b + ":" + os.environ["PATH"], RUNNER_TEMP=d, MONITOR_PASSES="2"))
        return open(log).read().split("\n")[:-1]
f = 0
def ok(n, c, x=""):
    global f
    f += not c; print(("ok   " if c else "FAIL ") + n, "" if c else x)
r = run(True); ok("new alert: publish, then wake, then the next pass", r == ["pass", "push", "gh workflow run exec-evidence.yml --ref main", "gh workflow run misprice-live.yml --ref main", "pass"], r)
r = run(False); ok("nothing changed: no wake", r == ["pass", "pass"], r)
sys.exit(1 if f else 0)
