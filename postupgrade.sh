#!/bin/bash
set -e
TMPID="$1"
PLUGIN_FOLDER="$3"
LBROOT="$5"
BACKUP="/tmp/${TMPID}_${PLUGIN_FOLDER}_upgrade"
for area in config data log; do
    SRC="$BACKUP/$area/$PLUGIN_FOLDER"
    DEST="$LBROOT/$area/plugins/$PLUGIN_FOLDER"
    if [ -d "$SRC" ]; then
        mkdir -p "$LBROOT/$area/plugins"
        # Do NOT delete persistent data before copying it back. A power loss or
        # full filesystem must never turn a valid backup into a missing config.
        # Merge with the freshly installed directory and retain the snapshot
        # until the full restore and file checks have finished.
        mkdir -p "$DEST"
        cp -a "$SRC"/. "$DEST"/
    fi
done

# Keep a persistent private rollback snapshot of original stable credentials
# and actuator mapping. The temporary installer backup is removed at the end.
# This snapshot is never automatically restored over newer working credentials.
OLDPAIR="$LBROOT/config/plugins/$PLUGIN_FOLDER/homekit_pairing.json"
SNAP="$LBROOT/config/plugins/$PLUGIN_FOLDER/.migration_backup_stable_1_5_0"
if [ -f "$OLDPAIR" ] && [ ! -L "$OLDPAIR" ] && [ ! -e "$SNAP" ]; then
    ( umask 077
      mkdir -m 700 "$SNAP"
      cp -p "$OLDPAIR" "$SNAP/homekit_pairing.json"
      chmod 600 "$SNAP/homekit_pairing.json"
      for path in "$LBROOT/config/plugins/$PLUGIN_FOLDER/config.json" \
                  "$LBROOT/config/plugins/$PLUGIN_FOLDER/tokens.json" \
                  "$LBROOT/data/plugins/$PLUGIN_FOLDER/hap_device_mapping.json"; do
          if [ -f "$path" ] && [ ! -L "$path" ]; then
              cp -p "$path" "$SNAP/$(basename "$path")"
              chmod 600 "$SNAP/$(basename "$path")"
          fi
      done
    )
fi

# Refresh the central plugin metadata after restoring persistent configuration.
# This prevents an older backed-up plugin.cfg from surviving an update.
PTEMPPATH="${6:-}"
CFGDIR="$LBROOT/config/plugins/$PLUGIN_FOLDER"
if [ -n "$PTEMPPATH" ] && [ -f "$PTEMPPATH/plugin.cfg" ]; then
    mkdir -p "$CFGDIR"
    cp -f "$PTEMPPATH/plugin.cfg" "$CFGDIR/plugin.cfg"
    chown loxberry:loxberry "$CFGDIR/plugin.cfg" 2>/dev/null || true
    chmod 644 "$CFGDIR/plugin.cfg" 2>/dev/null || true
fi

# Fallback: restore the explicit config.json safety copy if the regular
# config-area restore did not produce a configuration file.
if [ ! -f "$LBROOT/config/plugins/$PLUGIN_FOLDER/config.json" ] && [ -f "$BACKUP/config.json" ]; then
    mkdir -p "$LBROOT/config/plugins/$PLUGIN_FOLDER"
    cp -a "$BACKUP/config.json" "$LBROOT/config/plugins/$PLUGIN_FOLDER/config.json"
fi

# Make sure new files remain executable after restoring persistent areas.
chmod +x "$LBROOT/webfrontend/htmlauth/plugins/$PLUGIN_FOLDER/index.cgi" \
         "$LBROOT/bin/plugins/$PLUGIN_FOLDER/worker.py" \
         "$LBROOT/bin/plugins/$PLUGIN_FOLDER/velux_api.py" \
         "$LBROOT/bin/plugins/$PLUGIN_FOLDER/webui.py" \
         "$LBROOT/bin/plugins/$PLUGIN_FOLDER/loxberry_bridge.pl" 2>/dev/null || true
echo "VELUX Active Connect: bestehende Konfiguration und Plugin-Daten wiederhergestellt."
chown -R loxberry:loxberry "$LBROOT/config/plugins/$PLUGIN_FOLDER" "$LBROOT/data/plugins/$PLUGIN_FOLDER" "$LBROOT/log/plugins/$PLUGIN_FOLDER" 2>/dev/null || true
chmod 750 "$LBROOT/config/plugins/$PLUGIN_FOLDER" "$LBROOT/data/plugins/$PLUGIN_FOLDER" "$LBROOT/log/plugins/$PLUGIN_FOLDER" 2>/dev/null || true
# Keep dashboard icon resolution compatible with both folder and plugin name.
ICON_BASE="$LBROOT/webfrontend/html/system/images/icons"
ICON_SRC="$ICON_BASE/$PLUGIN_FOLDER"
ICON_ALIAS="$ICON_BASE/velux_active_connect"
if [ -d "$ICON_SRC" ]; then
    mkdir -p "$ICON_ALIAS"
    cp -f "$ICON_SRC"/icon_*.png "$ICON_ALIAS"/ 2>/dev/null || true
    chown -R loxberry:loxberry "$ICON_SRC" "$ICON_ALIAS" 2>/dev/null || true
    chmod 755 "$ICON_SRC" "$ICON_ALIAS" 2>/dev/null || true
    chmod 644 "$ICON_SRC"/icon_*.png "$ICON_ALIAS"/icon_*.png 2>/dev/null || true
fi

# Scheduler wird über die standardmässige LoxBerry-Datei cron/cron.01min installiert.

chmod +x "$LBROOT/bin/plugins/$PLUGIN_FOLDER/velux_scheduler.py" 2>/dev/null || true

# Dependencies for signed VELUX gateway control. Do not rely on ZIP file modes.
chmod +x "$LBROOT/bin/plugins/$PLUGIN_FOLDER/install_dependencies.sh" 2>/dev/null || true
"$LBROOT/bin/plugins/$PLUGIN_FOLDER/install_dependencies.sh" "$@" || true
# Install local HAP dependencies into persistent plugin data, and log failures.
chmod +x "$LBROOT/bin/plugins/$PLUGIN_FOLDER/install_aio_hap.sh" 2>/dev/null || true
if ! "$LBROOT/bin/plugins/$PLUGIN_FOLDER/install_aio_hap.sh" "$@"; then
    echo "WARNUNG: HomeKit-Abhängigkeiten fehlen. Details: $LBROOT/log/plugins/$PLUGIN_FOLDER/dependencies_aio.log" >&2
fi
chmod +x "$LBROOT/bin/plugins/$PLUGIN_FOLDER/event_setup.py" "$LBROOT/bin/plugins/$PLUGIN_FOLDER/event_listener.py" "$LBROOT/bin/plugins/$PLUGIN_FOLDER/event_watchdog.sh" 2>/dev/null || true
chmod +x "$LBROOT/bin/plugins/$PLUGIN_FOLDER/hap_migration_worker.py" 2>/dev/null || true

chmod +x "$LBROOT/bin/plugins/$PLUGIN_FOLDER/control_listener.py"          "$LBROOT/bin/plugins/$PLUGIN_FOLDER/control_watchdog.sh"          "$LBROOT/bin/plugins/$PLUGIN_FOLDER/control_cli.py" 2>/dev/null || true


# 1.0.1 migration: if UDP control was already enabled, initialize the allowed
# sender list from the Miniserver selected in the existing LoxBerry configuration.
# An empty explicit list remains fail-closed if no Miniserver can be resolved.
CFGFILE="$LBROOT/config/plugins/$PLUGIN_FOLDER/config.json"
BRIDGE="$LBROOT/bin/plugins/$PLUGIN_FOLDER/loxberry_bridge.pl"
if [ -f "$CFGFILE" ] && [ -x "$BRIDGE" ]; then
    MSJSON="$($BRIDGE list 2>/dev/null || true)"
    python3 - "$CFGFILE" "$MSJSON" <<'PYMIG' || true
import json,os,sys
p=sys.argv[1]
try:
    cfg=json.load(open(p,encoding="utf-8"))
    control=cfg.get("control") if isinstance(cfg.get("control"),dict) else {}
    if "allowed_senders" not in control:
        raw=json.loads(sys.argv[2] or "[]")
        if isinstance(raw,dict): raw=[raw]
        wanted=int(cfg.get("miniserver_no",1) or 1)
        ips=[]
        for i,ms in enumerate(raw if isinstance(raw,list) else [],1):
            if not isinstance(ms,dict): continue
            no=int(ms.get("_msno",i) or i)
            ip=str(ms.get("IPAddress") or ms.get("ipaddress") or ms.get("IP") or ms.get("ip") or "").strip()
            if no==wanted and ip: ips.append(ip)
        control["allowed_senders"]=sorted(set(ips))
        cfg["control"]=control
        tmp=p+".tmp"
        with open(tmp,"w",encoding="utf-8") as f: json.dump(cfg,f,indent=2,ensure_ascii=False)
        os.chmod(tmp,0o600); os.replace(tmp,p)
except Exception:
    pass
PYMIG
fi

# PID-Dateien aus dem Backup dürfen nie weiterverwendet werden:
# beide Daemons wurden vor dem Upgrade beendet und müssen mit dem neuen Code starten.
rm -f "$LBROOT/data/plugins/$PLUGIN_FOLDER/control_listener.pid" \
      "$LBROOT/data/plugins/$PLUGIN_FOLDER/event_listener.pid"

# Listener mit dem NEU installierten Code neu starten, falls aktiviert.
"$LBROOT/bin/plugins/$PLUGIN_FOLDER/control_watchdog.sh" >/dev/null 2>&1 || true
"$LBROOT/bin/plugins/$PLUGIN_FOLDER/event_watchdog.sh" >/dev/null 2>&1 || true

# Remove the sensitive temporary snapshot only when the restore completed.
# Until now any failure leaves it available for manual recovery.
rm -rf -- "$BACKUP"
exit 0
