#!/usr/bin/env python3
"""Encrypted, locally authenticated backup of this plugin's aiohomekit pairing.

Only a fresh encrypted export is printed. Pairing keys are never exposed in
logs, command line arguments, URL parameters or the unencrypted UI.
"""
import base64
import hashlib
import json
import os
import stat
import sys
import tempfile
from pathlib import Path

from cryptography.exceptions import InvalidTag
from cryptography.hazmat.primitives.ciphers.aead import AESGCM

CFG = Path(os.environ.get('LBPCONFIGDIR', '/opt/loxberry/config/plugins/veluxactive'))
PAIR = CFG / 'homekit_aio_pairing.json'
ALIAS = 'velux_events'
MAX_SIZE = 128 * 1024
ITERATIONS = 600000


def _encode(data):
    return base64.urlsafe_b64encode(data).decode('ascii').rstrip('=')


def _decode(data):
    if not isinstance(data, str) or len(data) > MAX_SIZE * 2:
        raise ValueError('Ungültige Sicherungsdaten')
    return base64.urlsafe_b64decode(data + '=' * (-len(data) % 4))


def _check_pairing(raw):
    if len(raw) > MAX_SIZE or len(raw) < 20:
        raise ValueError('Ungültige Kopplungsdateigrösse')
    data = json.loads(raw)
    if not isinstance(data, dict) or ALIAS not in data or not isinstance(data[ALIAS], dict):
        raise ValueError('Kein gültiges aiohomekit-Kopplungsformat dieses Plugins')
    keys = data[ALIAS]
    # The secret material is kept opaque; validate structural necessities only.
    required = ('AccessoryPairingID', 'iOSPairingId', 'iOSDeviceLTSK', 'iOSDeviceLTPK', 'AccessoryLTPK')
    if not all(isinstance(keys.get(key), str) and keys[key] for key in required):
        raise ValueError('Kopplungsdatei unvollständig; Export nicht möglich')
    return keys.get('AccessoryPairingID', '')


def _read_pairing():
    if PAIR.is_symlink() or not PAIR.is_file():
        raise ValueError('Keine abgeschlossene aiohomekit-Kopplung vorhanden')
    if PAIR.stat().st_mode & 0o077:
        raise ValueError('Unsichere Dateirechte: Kopplungsdatei muss 0600 besitzen')
    raw = PAIR.read_bytes()
    device_id = _check_pairing(raw)
    return raw, device_id


def _derive(password, salt, iterations):
    return hashlib.pbkdf2_hmac('sha256', password.encode('utf-8'), salt, iterations, 32)


def _password_ok(password):
    return isinstance(password, str) and 14 <= len(password) <= 256


def export_backup(password):
    if not _password_ok(password):
        raise ValueError('Backup-Passwort: mindestens 14 Zeichen erforderlich')
    raw, device_id = _read_pairing()
    salt, nonce = os.urandom(16), os.urandom(12)
    header = {'format': 'veluxactive-aiohomekit-backup', 'version': 1,
              'kdf': 'pbkdf2-sha256', 'rounds': ITERATIONS, 'salt': _encode(salt),
              'nonce': _encode(nonce)}
    aad = json.dumps(header, sort_keys=True, separators=(',', ':')).encode('ascii')
    ct = AESGCM(_derive(password, salt, ITERATIONS)).encrypt(nonce, raw, aad)
    payload = {**header, 'ciphertext': _encode(ct)}
    return {'backup': _encode(json.dumps(payload, separators=(',', ':')).encode('ascii')),
            'device_id': device_id, 'bytes': len(raw)}


def import_backup(password, backup):
    if not _password_ok(password):
        raise ValueError('Backup-Passwort fehlt oder zu kurz')
    if PAIR.exists() or PAIR.is_symlink():
        raise ValueError('Bereits vorhandene Kopplungsdatei wird niemals überschrieben')
    try:
        payload = json.loads(_decode(backup))
        header = {k: payload[k] for k in ('format', 'version', 'kdf', 'rounds', 'salt', 'nonce')}
        if header['format'] != 'veluxactive-aiohomekit-backup' or header['version'] != 1 or header['kdf'] != 'pbkdf2-sha256' or header['rounds'] != ITERATIONS:
            raise ValueError('Nicht unterstütztes Backup-Format')
        salt, nonce = _decode(header['salt']), _decode(header['nonce'])
        if len(salt) != 16 or len(nonce) != 12:
            raise ValueError('Beschädigte Sicherung')
        aad = json.dumps(header, sort_keys=True, separators=(',', ':')).encode('ascii')
        raw = AESGCM(_derive(password, salt, ITERATIONS)).decrypt(nonce, _decode(payload['ciphertext']), aad)
        device_id = _check_pairing(raw)
    except (InvalidTag, KeyError, TypeError, ValueError, UnicodeError) as error:
        # Never echo uploaded data or the password in error messages.
        raise ValueError('Backup konnte nicht entschlüsselt oder geprüft werden') from error
    CFG.mkdir(parents=True, exist_ok=True)
    # O_EXCL prevents overwriting existing credentials; no destructive import.
    fd = os.open(str(PAIR), os.O_WRONLY | os.O_CREAT | os.O_EXCL, 0o600)
    try:
        with os.fdopen(fd, 'wb') as out:
            out.write(raw)
            out.flush()
            os.fsync(out.fileno())
    except BaseException:
        PAIR.unlink(missing_ok=True)
        raise
    return {'imported': True, 'device_id': device_id,
            'note': 'Datei importiert, Gateway-Zugriff muss separat verifiziert werden'}


def main():
    if len(sys.argv) != 2 or sys.argv[1] not in ('export', 'import'):
        raise SystemExit(2)
    # Accept secrets exclusively over stdin, never argv/env or logs.
    request = json.loads(sys.stdin.read(MAX_SIZE * 2 + 512))
    if not isinstance(request, dict):
        raise ValueError('Ungültige Anfrage')
    if sys.argv[1] == 'export':
        result = export_backup(request.get('password'))
    else:
        result = import_backup(request.get('password'), request.get('backup'))
    print(json.dumps(result, ensure_ascii=False))


if __name__ == '__main__':
    try:
        main()
    except Exception as error:
        # Only the exception type and predefined safe description are emitted.
        if isinstance(error, ValueError):
            print(json.dumps({'error': str(error)}, ensure_ascii=False))
        else:
            print(json.dumps({'error': 'Sicherungsaktion fehlgeschlagen: ' + type(error).__name__}))
        sys.exit(1)
