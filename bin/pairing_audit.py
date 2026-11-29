#!/usr/bin/env python3
"""Read-only inventory of HAP credential candidates; never expose keys or PINs."""
import fnmatch
import json
import os
import stat
import time
from pathlib import Path
from hap_pairing_store import inspect as inspect_hap_pair

CFG=Path(os.environ.get('LBPCONFIGDIR','/opt/loxberry/config/plugins/veluxactive'))
DATA=Path(os.environ.get('LBPDATADIR','/opt/loxberry/data/plugins/veluxactive'))
REPORT=DATA/'event_pairing_audit.json'
PATTERNS=('homekit*pair*.json','*hap*pair*.json','homekit*.json','*pairing*.json','*.pairing','pairing.json')
EXCLUDED={'pairing_pending.json','event_hap_diagnostic.json','event_pairing_audit.json'}
SKIP_DIRS={'hap_venv','hap_python','__pycache__','.git','node_modules','venv','.venv'}


def _known_format(data):
    if not isinstance(data,dict):
        return False
    for record in data.values():
        if isinstance(record,dict) and all(record.get(k) for k in ('AccessoryPairingID','iOSPairingId','iOSDeviceLTSK')):
            return True
    return all(data.get(k) for k in ('AccessoryPairingID','iOSPairingId','iOSDeviceLTSK'))


def audit():
    matches=[]
    for base in (CFG, DATA):
        if not base.is_dir():
            continue
        for root, dirs, files in os.walk(base,followlinks=False):
            level=len(Path(root).relative_to(base).parts)
            dirs[:]=sorted(d for d in dirs if d not in SKIP_DIRS and not (Path(root)/d).is_symlink() and level < 3)
            for basename in sorted(files):
                if basename in EXCLUDED or not any(fnmatch.fnmatch(basename.lower(),pat) for pat in PATTERNS):
                    continue
                file=Path(root)/basename
                if file.is_symlink() or not file.is_file():
                    continue
                try:
                    info=file.stat()
                    # Never read giant or potentially manipulated paths.
                    valid=False; compatible=False
                    if 0 < info.st_size <= 512*1024:
                        try:
                            parsed=json.loads(file.read_text(encoding='utf-8'))
                            valid=isinstance(parsed,(dict,list))
                            compatible=_known_format(parsed)
                        except (ValueError,UnicodeError,OSError):
                            pass
                    matches.append({'area':'config' if base==CFG else 'data',
                        'name':str(file.relative_to(base)), 'bytes':info.st_size,
                        'json_valid':valid,'looks_like_hap':compatible,
                        'private':not bool(info.st_mode & 0o077)})
                except OSError:
                    continue
    current=next((x for x in matches if x['area']=='config' and x['name']=='homekit_aio_pairing.json'),None)
    try:
        diag=json.loads((DATA/'event_hap_diagnostic.json').read_text(encoding='utf-8'))
    except (OSError,ValueError):
        diag={}
    sf=diag.get('pairing',{}).get('state','unknown') if isinstance(diag.get('pairing'),dict) else 'unknown'
    local_state=inspect_hap_pair(CFG/'homekit_aio_pairing.json')
    if local_state['state']=='empty':
        msg='Leere aiohomekit-Datei ohne Schlüssel gefunden. Archivierung nur ausdrücklich über HomeKit-Seite; bei sf=0 ist damit keine Neu-Kopplung möglich.'
    elif current and current['looks_like_hap']:
        msg='aiohomekit-Datei mit plausibler Struktur gefunden. Gültigkeit durch authentifizierte Verbindung prüfen.'
    elif current:
        msg='aiohomekit-Datei gefunden, Struktur unvollständig/unbekannt. Keine automatische Löschung.'
    elif matches:
        msg='Mögliche ältere HomeKit-Kopplungsdateien gefunden. Migration nur nach Prüfung und Backup.'
    elif sf=='paired':
        msg='Gateway meldet gekoppelt (sf=0), aber keine bekannten lokalen HAP-Schlüssel gefunden. Vor einem Reset externe Backups prüfen.'
    else:
        msg='Keine bekannten lokalen HomeKit-Kopplungsdateien gefunden.'
    output={'checked_at':int(time.time()),'gateway_pairing_state':sf,
        'aio_credentials_file_present':bool(current),'credential_state':local_state['state'],'files':matches,
        'assessment':msg,'credentials_verified':False,
        'note':'pairing_pending.json ist ein Cloud-Gateway-Kopplungszustand, kein HomeKit-Backup.'}
    DATA.mkdir(parents=True,exist_ok=True)
    fd=os.open(str(REPORT.with_suffix('.tmp')),os.O_CREAT|os.O_WRONLY|os.O_TRUNC,0o600)
    try:
        with os.fdopen(fd,'w',encoding='utf-8') as f:
            json.dump(output,f,ensure_ascii=False,indent=2)
        os.replace(REPORT.with_suffix('.tmp'),REPORT)
    finally:
        try: REPORT.with_suffix('.tmp').unlink(missing_ok=True)
        except OSError: pass
    return output

if __name__=='__main__':
    print(json.dumps(audit(),ensure_ascii=False))
