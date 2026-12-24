#!/usr/bin/env bash
# Dec 6, 2026 (Peter: "But we are doing it now"): odds every MINUTE during the monitor's active hours.
#
# cron-job.org still starts sharp-monitor every 5 minutes. Each run now makes up to MONITOR_PASSES passes of
# sharp_monitor.py one minute apart (state.json stays on disk between passes and is cached once at the end, as before).
# MIN_INTERVAL_MIN=1 in the workflow makes every sport due on every pass; the credit budget in poll_interval_min() still
# governs (5M plan; ~47 credits a pass).
#
# Between passes alerts.json is published ONLY when the alert lists changed (a new or updated alert), and the executor
# is woken at once if a pass sent one. A pass that changed nothing commits nothing: feed_health alone is published by
# the run's own end-of-run step, exactly as before - so commits to main and executor catch-up passes do not multiply
# five-fold (Nov 13 / Nov 11 lessons in the workflow comments). Exit status = the LAST pass's, as the step had.
set -o pipefail
if [ -f PAID_DATA_OFF ]; then echo "PAID DATA OFF (Peter, Dec 21): sharp feed skipped - no Odds API call"; exit 0; fi
PASSES="${MONITOR_PASSES:-5}"
BUDGET_S="${MONITOR_LOOP_S:-300}"   # 5 passes: the last starts at +240 s
GAP_S="${MONITOR_GAP_S:-60}"
FILES="alerts.json splits.json SPLITS.md hrscan.json odds_screen.json hr1_pushes.jsonl"
t0=$(date +%s)

sig() {   # fingerprint of the alert lists only (feed_health and the note change every pass)
  python3 -c "import json,hashlib;d=json.load(open('alerts.json'));print(hashlib.sha1(json.dumps([d.get('alerts'),d.get('all_alerts')],sort_keys=True).encode()).hexdigest())" 2>/dev/null || echo none
}

publish() {   # the workflow's proven fetch / reset / lay-back / commit / push / retry pattern
  git config user.name "sharp-monitor"
  git config user.email "sharp-monitor@users.noreply.github.com"
  rm -rf "$RUNNER_TEMP/mid" && mkdir -p "$RUNNER_TEMP/mid"
  for f in $FILES; do [ -f "$f" ] && cp "$f" "$RUNNER_TEMP/mid/" || true; done
  for i in 1 2 3 4; do
    git fetch -q origin main && git reset -q --hard origin/main
    for f in $FILES; do [ -f "$RUNNER_TEMP/mid/$f" ] && cp "$RUNNER_TEMP/mid/$f" "$f" || true; done
    git add $FILES 2>/dev/null || git add alerts.json
    if git diff --cached --quiet; then echo "mid-run publish: already current"; return 0; fi
    git commit -q -m "Update alerts.json"
    if git push -q origin HEAD:main; then echo "mid-run publish: pushed (attempt $i)"; return 0; fi
    sleep $((i * 2))
  done
  echo "mid-run publish: lost the race 4 times - the end-of-run publish will carry it"
  return 0
}

last=$(sig)
rc=0
for pass in $(seq 1 "$PASSES"); do
  tp=$(date +%s)
  echo "PASS $pass $(date -u +%H:%M:%SZ)"
  python sharp_monitor.py
  rc=$?
  now=$(date +%s)
  if [ "$pass" -ge "$PASSES" ] || [ $((now - t0 + GAP_S)) -gt "$BUDGET_S" ]; then
    break                                # the run's own end-of-run steps publish and wake as before
  fi
  cur=$(sig)
  if [ "$cur" != "$last" ]; then
    publish
    last=$cur
    # Dec 24 (Peter: "make them more efficient so we are not late"): the MISPRICE / LATE UNDER alert job starts now, not when
    # this 5-minute run ends (up to ~5 min later). It still runs after every run as the backstop, and never sends twice.
    gh workflow run exec-evidence.yml --ref main && echo "alert job woken mid-run" || echo "alert job wake failed (runs at end of run)"
    # Dec 24: and the MISPRICE bot, at the same moment as the alert. Switched off it reads its switches and exits.
    gh workflow run misprice-live.yml --ref main && echo "misprice bot woken mid-run" || echo "misprice bot wake failed (runs at end of run)"
    if [ -f wake_executor ]; then
      gh workflow run executor-dry-run.yml --ref main && echo "executor woken mid-run" || echo "executor wake failed"
      rm -f wake_executor
    fi
  fi
  w=$(( GAP_S - ($(date +%s) - tp) )); [ "$w" -lt 1 ] && w=1
  sleep "$w"
done
echo "passes done: $pass in $(( $(date +%s) - t0 ))s"
exit $rc
