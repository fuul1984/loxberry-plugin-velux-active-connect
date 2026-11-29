#!/bin/bash
set -e
PLUGIN_FOLDER="${3:-veluxactive}"
LBROOT="${5:-${LBHOMEDIR:-/opt/loxberry}}"
CFG="$LBROOT/config/plugins/$PLUGIN_FOLDER"
DATA="$LBROOT/data/plugins/$PLUGIN_FOLDER"
LOG="$LBROOT/log/plugins/$PLUGIN_FOLDER"
TEMPLATE="$LBROOT/templates/plugins/$PLUGIN_FOLDER/default.json"
# LoxBerry can invoke postinstall.sh during an upgrade before postupgrade.sh
# restores the persistent data/ directory. In that phase hap_venv is still
# absent and installing aiohomekit would waste time and alter the upgrade
# sequence. preupgrade.sh creates this exact private backup marker; the
# postupgrade hook restores the data and performs the dependency check once.
TMPID="${1:-}"
if [ -n "$TMPID" ] && [ -d "/tmp/${TMPID}_${PLUGIN_FOLDER}_upgrade" ]; then
    echo "VELUX Active Connect: Upgrade erkannt; postinstall-Abhaengigkeiten uebersprungen (postupgrade prueft nach Wiederherstellung)."
    exit 0
fi
mkdir -p "$CFG" "$DATA" "$LOG"

# Keep the package plugin.cfg as the central runtime version source.
# $6 is the full temporary plugin path supplied by the LoxBerry installer.
PTEMPPATH="${6:-}"
if [ -n "$PTEMPPATH" ] && [ -f "$PTEMPPATH/plugin.cfg" ]; then
    cp -f "$PTEMPPATH/plugin.cfg" "$CFG/plugin.cfg"
    chown loxberry:loxberry "$CFG/plugin.cfg" 2>/dev/null || true
    chmod 644 "$CFG/plugin.cfg" 2>/dev/null || true
fi
if [ ! -f "$CFG/config.json" ]; then
    if [ -f "$TEMPLATE" ]; then
        cp "$TEMPLATE" "$CFG/config.json"
    else
        echo "Default-Konfiguration fehlt: $TEMPLATE" >&2
        exit 1
    fi
fi
chmod 600 "$CFG/config.json" || true
chmod +x "$LBROOT/bin/plugins/$PLUGIN_FOLDER/worker.py" \
         "$LBROOT/bin/plugins/$PLUGIN_FOLDER/velux_api.py" \
         "$LBROOT/bin/plugins/$PLUGIN_FOLDER/webui.py" \
         "$LBROOT/bin/plugins/$PLUGIN_FOLDER/loxberry_bridge.pl" \
         "$LBROOT/bin/plugins/$PLUGIN_FOLDER/control_listener.py" \
         "$LBROOT/bin/plugins/$PLUGIN_FOLDER/control_watchdog.sh" \
         "$LBROOT/webfrontend/htmlauth/plugins/$PLUGIN_FOLDER/index.cgi" 2>/dev/null || true
# Plugin-Laufzeitverzeichnisse muessen fuer CGI/Cron schreibbar sein.
chown -R loxberry:loxberry "$CFG" "$DATA" "$LOG" 2>/dev/null || true
chmod 750 "$CFG" "$DATA" "$LOG" 2>/dev/null || true

# LoxBerry versions/UI views have used both the installation folder and the
# plugin NAME when resolving dashboard icons. The installer already puts the
# icons below the folder name; provide the NAME alias as well so the start
# page can always resolve them.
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

# Dependencies for signed VELUX gateway control. The package file mode is not
# assumed to survive ZIP extraction, so make the installer executable first.
chmod +x "$LBROOT/bin/plugins/$PLUGIN_FOLDER/install_dependencies.sh" 2>/dev/null || true
"$LBROOT/bin/plugins/$PLUGIN_FOLDER/install_dependencies.sh" "$@" || true
# Install local HAP dependencies into persistent plugin data, and log failures.
chmod +x "$LBROOT/bin/plugins/$PLUGIN_FOLDER/install_aio_hap.sh" 2>/dev/null || true
if ! "$LBROOT/bin/plugins/$PLUGIN_FOLDER/install_aio_hap.sh" "$@"; then
    echo "WARNUNG: HomeKit-Abhängigkeiten fehlen. Details: $LBROOT/log/plugins/$PLUGIN_FOLDER/dependencies_aio.log" >&2
fi
chmod +x "$LBROOT/bin/plugins/$PLUGIN_FOLDER/event_setup.py" "$LBROOT/bin/plugins/$PLUGIN_FOLDER/event_listener.py" "$LBROOT/bin/plugins/$PLUGIN_FOLDER/event_watchdog.sh" 2>/dev/null || true
chmod +x "$LBROOT/bin/plugins/$PLUGIN_FOLDER/control_cli.py" 2>/dev/null || true

# Frische Neuinstallation: Hauptlog leeren.
# Bei Updates wird postupgrade.sh verwendet, deshalb bleibt das Log dort erhalten.
: > "$LOG/veluxactive.log"
chown loxberry:loxberry "$LOG/veluxactive.log" 2>/dev/null || true
chmod 644 "$LOG/veluxactive.log" 2>/dev/null || true

# UDP-Control-Listener nach Neuinstallation starten, falls aktiviert.
rm -f "$DATA/control_listener.pid"
"$LBROOT/bin/plugins/$PLUGIN_FOLDER/control_watchdog.sh" >/dev/null 2>&1 || true
"$LBROOT/bin/plugins/$PLUGIN_FOLDER/event_watchdog.sh" >/dev/null 2>&1 || true

exit 0
