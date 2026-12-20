#!/bin/bash
# Manage the daily 10:30 (local time) launchd job for daily_shorts.py.
#   ./schedule.sh install    install and enable the daily job
#   ./schedule.sh uninstall  remove it
#   ./schedule.sh status     show whether it is loaded and its last exit code
#   ./schedule.sh run-now    trigger the scheduled job now (builds only if today's Short is not done yet)
#   ./schedule.sh test       one-off launchd run of the --check preflight (about 15 s)
set -euo pipefail

HERE="$(cd "$(dirname "$0")" && pwd)"
REPO="$(cd "$HERE/../.." && pwd)"
LABEL="com.${USER//./}.dailyshorts"
PLIST="$HOME/Library/LaunchAgents/$LABEL.plist"
LOG_DIR="$HERE/out/logs"
HOUR="${HOUR:-10}"
MINUTE="${MINUTE:-30}"
PATH_VALUE="$HOME/.local/bin:/opt/homebrew/bin:/usr/local/bin:/usr/bin:/bin:/usr/sbin:/sbin"
DOMAIN="gui/$(id -u)"

write_plist() { # $1 = plist path, $2 = label, $3 = extra python arg (optional), $4 = schedule (yes/no)
  # Scheduled mode wakes every 30 min (and at login/wake) and runs --if-due, which only does real work once a
  # day after HH:MM. This catches up when the Mac was asleep at the scheduled time.
  local extra="" schedule=""
  [ -n "${3:-}" ] && extra="<string>$3</string>"
  if [ "${4:-yes}" = "yes" ]; then
    extra="<string>--if-due</string><string>$(printf %02d:%02d "$HOUR" "$MINUTE")</string>"
    schedule="<key>StartInterval</key><integer>1800</integer>
  <key>RunAtLoad</key><true/>"
  fi
  cat > "$1" <<EOF
<?xml version="1.0" encoding="UTF-8"?>
<!DOCTYPE plist PUBLIC "-//Apple//DTD PLIST 1.0//EN" "http://www.apple.com/DTDs/PropertyList-1.0.dtd">
<plist version="1.0">
<dict>
  <key>Label</key><string>$2</string>
  <key>ProgramArguments</key>
  <array>
    <string>/usr/bin/caffeinate</string><string>-i</string>
    <string>$REPO/.venv/bin/python</string><string>-u</string>
    <string>$HERE/daily_shorts.py</string>$extra
  </array>
  <key>WorkingDirectory</key><string>$REPO</string>
  <key>EnvironmentVariables</key>
  <dict><key>PATH</key><string>$PATH_VALUE</string><key>HOME</key><string>$HOME</string></dict>
  $schedule
  <key>StandardOutPath</key><string>$LOG_DIR/${2##*.}.log</string>
  <key>StandardErrorPath</key><string>$LOG_DIR/${2##*.}.log</string>
  <key>ProcessType</key><string>Interactive</string>
</dict>
</plist>
EOF
}

case "${1:-}" in
  install)
    mkdir -p "$LOG_DIR" "$(dirname "$PLIST")"
    launchctl bootout "$DOMAIN/$LABEL" 2>/dev/null || true
    write_plist "$PLIST" "$LABEL"
    launchctl bootstrap "$DOMAIN" "$PLIST"
    echo "installed $LABEL: runs daily at $(printf %02d:%02d "$HOUR" "$MINUTE") local time"
    echo "log: $LOG_DIR/dailyshorts.log"
    ;;
  uninstall)
    launchctl bootout "$DOMAIN/$LABEL" 2>/dev/null || true
    rm -f "$PLIST"
    echo "removed $LABEL"
    ;;
  status)
    launchctl print "$DOMAIN/$LABEL" 2>/dev/null | grep -E "state|last exit code|runs|path" || echo "$LABEL not loaded"
    ;;
  run-now)
    launchctl kickstart "$DOMAIN/$LABEL"
    echo "started; follow with: tail -f $LOG_DIR/dailyshorts.log"
    ;;
  test)
    mkdir -p "$LOG_DIR"
    TEST_LABEL="$LABEL.check"
    TEST_PLIST="$(mktemp -d)/$TEST_LABEL.plist"
    write_plist "$TEST_PLIST" "$TEST_LABEL" "--check" no
    : > "$LOG_DIR/check.log"
    launchctl bootout "$DOMAIN/$TEST_LABEL" 2>/dev/null || true
    launchctl bootstrap "$DOMAIN" "$TEST_PLIST"
    launchctl kickstart "$DOMAIN/$TEST_LABEL"
    for _ in $(seq 1 120); do
      grep -qE "CHECK (PASSED|FAILED)" "$LOG_DIR/check.log" 2>/dev/null && break
      sleep 2
    done
    cat "$LOG_DIR/check.log"
    launchctl bootout "$DOMAIN/$TEST_LABEL" 2>/dev/null || true
    rm -f "$TEST_PLIST"
    grep -q "CHECK PASSED" "$LOG_DIR/check.log"
    ;;
  *)
    sed -n '2,8p' "$0"
    exit 1
    ;;
esac
