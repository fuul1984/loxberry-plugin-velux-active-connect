#!/bin/bash
# Restart-safe HAP event listener and non-destructive migration of legacy keys.
PLUGIN=veluxactive
LBROOT="${LBHOMEDIR:-/opt/loxberry}"
CFGDIR="$LBROOT/config/plugins/$PLUGIN"
CFG="$CFGDIR/config.json"
DATA="$LBROOT/data/plugins/$PLUGIN"
BIN="$LBROOT/bin/plugins/$PLUGIN"
LOG="$LBROOT/log/plugins/$PLUGIN"
mkdir -p "$DATA" "$LOG"
read -r enabled plugin_active < <(python3 - "$CFG" <<'PYCONFIG'
import json,sys
try:
 d=json.load(open(sys.argv[1])); active=bool(d.get('plugin_enabled',True))
 event=d.get('eventstream') if isinstance(d.get('eventstream'),dict) else {}
 print(int(active and bool(event.get('enabled',False))),int(active))
except Exception: print('0 0')
PYCONFIG
)
pidfile="$DATA/event_listener.pid"

# During post-upgrade the watchdog runs as root; the HAP process must still
# run as loxberry to own the 0600 credentials that cron will later read.
spawn() {
  local script="$1" logfile="$2"
  # The post-upgrade hook runs as root. Its shell (not runuser) opens the
  # redirection target; make sure a file created there remains writable by
  # the loxberry cron user on the next boot/restart.
  if [ "$(id -u)" = 0 ]; then
    if ! command -v runuser >/dev/null 2>&1; then
      echo "VELUX HAP: runuser fehlt; kein Start mit Root-Rechten" >&2
      return 1
    fi
    touch "$LOG/$logfile" || return 1
    chown loxberry:loxberry "$LOG/$logfile" || return 1
    LBPCONFIGDIR="$CFGDIR" LBPDATADIR="$DATA" LBPLOGDIR="$LOG" \
      nohup runuser -u loxberry -- python3 "$BIN/$script" </dev/null >>"$LOG/$logfile" 2>&1 &
  else
    LBPCONFIGDIR="$CFGDIR" LBPDATADIR="$DATA" LBPLOGDIR="$LOG" \
      nohup python3 "$BIN/$script" </dev/null >>"$LOG/$logfile" 2>&1 &
  fi
}

# Migrate old HomeKit keys even if the eventstream was disabled previously:
# direct HAP steering may still be active. Never migrate an inactive plugin.
# A valid new pairing with an obsolete old file and no migration status stays
# untouched; this is how becksking's successful newer pairing is protected.
migration_pending=0
if [ "$plugin_active" = "1" ] && [ -f "$CFGDIR/homekit_pairing.json" ]; then
  if [ ! -e "$CFGDIR/homekit_aio_pairing.json" ]; then
    migration_pending=1
  elif [ -f "$CFGDIR/homekit_aio_pairing.json" ]; then
    state=$(python3 - "$DATA/hap_migration_status.json" <<'PYSTATE'
import json,sys
try: print(json.load(open(sys.argv[1])).get('state',''))
except Exception: print('')
PYSTATE
)
    case "$state" in checking|credentials_verified|retry_pending) migration_pending=1;; esac
  fi
fi
if [ "$migration_pending" = "1" ]; then
  spawn hap_migration_worker.py hap_migration.stderr.log
fi
if [ "$enabled" != "1" ] || [ "$migration_pending" = "1" ]; then
  if [ -f "$pidfile" ]; then
    pid=$(cat "$pidfile" 2>/dev/null)
    [ -n "$pid" ] && kill "$pid" 2>/dev/null || true
    rm -f "$pidfile"
  fi
  exit 0
fi
if [ -f "$pidfile" ]; then
  pid=$(cat "$pidfile" 2>/dev/null)
  if [ -n "$pid" ] && kill -0 "$pid" 2>/dev/null; then exit 0; fi
  rm -f "$pidfile"
fi
spawn event_listener.py event_listener.stderr.log
