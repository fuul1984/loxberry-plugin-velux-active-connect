#!/bin/bash
# Independent HAP environment; never installs into system Python.
set -euo pipefail
LBROOT="${5:-${LBHOMEDIR:-/opt/loxberry}}"
BASE="$LBROOT/data/plugins/veluxactive"
LOGDIR="$LBROOT/log/plugins/veluxactive"
VENV="$BASE/hap_venv"
mkdir -p "$BASE" "$LOGDIR"
exec >>"$LOGDIR/dependencies_aio.log" 2>&1
echo "===== $(date '+%F %T') aiohomekit isolated install ====="
as_loxberry() {
  if [ "$(id -u)" = 0 ] && command -v runuser >/dev/null 2>&1; then
    runuser -u loxberry -- "$@"
  else
    "$@"
  fi
}
chown -R loxberry:loxberry "$BASE" "$LOGDIR" 2>/dev/null || true
if [ ! -x "$VENV/bin/python" ]; then
  if ! as_loxberry python3 -m venv "$VENV"; then
    echo 'ERROR: python3-venv fehlt; Installation versuchen'
    echo 'ERROR: python3-venv fehlt. Systempaket muss durch den Administrator bereitgestellt werden.'
    exit 1
  fi
fi
# Reuse a checked, pinned environment on upgrades. Avoid silently changing
# transitive dependencies whenever a new test ZIP is installed.
if as_loxberry "$VENV/bin/python" -c 'from importlib.metadata import version, PackageNotFoundError
try:
    installed = version("aiohomekit")
except PackageNotFoundError:
    print("AIO_HAP_INSTALL_REQUIRED (aiohomekit fehlt)")
    raise SystemExit(1)
if installed != "4.0.1":
    print("AIO_HAP_INSTALL_REQUIRED (Version " + installed + ")")
    raise SystemExit(1)
import aiohomekit,zeroconf' \
    && as_loxberry "$VENV/bin/python" -m pip check; then
  echo 'AIO_HAP_ENV_REUSED (aiohomekit 4.0.1)'
else
  as_loxberry "$VENV/bin/python" -m pip install --disable-pip-version-check --no-input 'aiohomekit==4.0.1'
fi
as_loxberry "$VENV/bin/python" -m pip check
as_loxberry "$VENV/bin/python" -c 'from importlib.metadata import version; assert version("aiohomekit") == "4.0.1"' 
as_loxberry "$VENV/bin/python" -c 'import aiohomekit,zeroconf; from aiohomekit import Controller; print("AIO_HAP_IMPORT_OK",aiohomekit.__file__)'
echo 'AIO_HAP_READY'
