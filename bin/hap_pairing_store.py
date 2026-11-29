#!/usr/bin/env python3
"""Validate local HAP credentials without displaying or logging secret values.

No imports from aiohomekit: this works in both LoxBerry's system Python and
our isolated HAP virtual environment. Do not conflate Cloud pairing_pending.json
with the local HAP controller pairing.
"""
import json
import os
import secrets
from pathlib import Path

ALIAS = 'velux_events'
REQUIRED = ('AccessoryPairingID', 'iOSPairingId', 'iOSDeviceLTSK',
            'iOSDeviceLTPK', 'AccessoryLTPK')
MAX_SIZE = 128 * 1024


def inspect(path):
    path = Path(path)
    if path.is_symlink():
        return {'state': 'unsafe', 'reason': 'Kopplungsdatei ist ein symbolischer Link'}
    if not path.exists():
        return {'state': 'missing', 'reason': 'Keine HomeKit-Kopplungsdatei vorhanden'}
    try:
        if not path.is_file() or not 0 < path.stat().st_size <= MAX_SIZE:
            return {'state': 'invalid', 'reason': 'Leere oder zu grosse Kopplungsdatei'}
        if path.stat().st_mode & 0o077:
            return {'state': 'unsafe', 'reason': 'HomeKit-Schlüsseldatei ist für weitere Benutzer oder Gruppen lesbar; Dateirechte müssen 0600 sein'}
        data = json.loads(path.read_text(encoding='utf-8'))
    except (OSError, UnicodeError, ValueError):
        return {'state': 'invalid', 'reason': 'Kopplungsdatei ist nicht als JSON lesbar'}
    if data == {}:
        return {'state': 'empty', 'reason': 'Leere aiohomekit-Datei ({}) ohne Zugangsschlüssel'}
    if not isinstance(data, dict) or ALIAS not in data:
        return {'state': 'invalid', 'reason': 'Kopplungsdatei hat kein bekanntes HomeKit-Alias'}
    entry = data[ALIAS]
    if not isinstance(entry, dict):
        return {'state': 'invalid', 'reason': 'HomeKit-Kopplungsdatensatz ist kein Objekt'}
    if not all(isinstance(entry.get(k), str) and entry[k] for k in REQUIRED):
        return {'state': 'invalid', 'reason': 'HomeKit-Kopplung enthält nicht alle benötigten Schlüssel'}
    if entry.get('Connection', 'IP') != 'IP':
        return {'state': 'invalid', 'reason': 'HomeKit-Kopplung ist kein IP-Transport'}
    return {'state': 'plausible', 'reason': 'HomeKit-Schlüsselstruktur vollständig, Authentifizierung noch unbestätigt'}


def archive_empty(path):
    """Opt-in, no secret data loss: ONLY archive the exact empty JSON object.

    Never archive malformed or partial credential data automatically. An archive
    merely clears a *local* unusable stub; it does not change the gateway state.
    """
    path = Path(path)
    if path.is_symlink() or not path.is_file():
        raise ValueError('Keine geeignete Kopplungsdatei vorhanden')
    if path.stat().st_size > 128:
        raise ValueError('Datei wird nicht verändert: nicht eindeutig leer')
    if json.loads(path.read_text(encoding='utf-8')) != {}:
        raise ValueError('Datei wird nicht verändert: kein nachweislich leeres JSON')
    archive_dir = path.parent / 'hap_quarantine'
    archive_dir.mkdir(mode=0o700, parents=True, exist_ok=True)
    os.chmod(archive_dir, 0o700)
    archived = archive_dir / ('empty-pairing-' + secrets.token_hex(10) + '.json')
    # Atomically move on the same filesystem; destination has an unpredictable name.
    os.rename(path, archived)
    os.chmod(archived, 0o600)
    return {'archived': True, 'note': 'Leere lokale Datei archiviert; Gateway-Kopplung unverändert'}
