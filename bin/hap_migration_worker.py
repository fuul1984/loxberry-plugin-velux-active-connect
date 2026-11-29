#!/usr/bin/env python3
"""Non-destructive, restart-safe migration of Stable 1.5.0 HomeKit credentials.

Launched only by the event watchdog, not by CGI. It never performs Pair-Setup,
resets a gateway, or prints secrets. It accepts failure and retries on cron.
"""
import fcntl
import json
import os
import time
from pathlib import Path

from aio_bridge import command, convert_accessories
from hap_mapping import atomic_json, cloud_actors, hap_targets, pairing_fingerprint, load
from hap_pairing_store import inspect as inspect_pair

ROOT=Path(os.environ.get('LBHOMEDIR','/opt/loxberry'))
CFG=Path(os.environ.get('LBPCONFIGDIR',str(ROOT/'config/plugins/veluxactive')))
DATA=Path(os.environ.get('LBPDATADIR',str(ROOT/'data/plugins/veluxactive')))
LOG=Path(os.environ.get('LBPLOGDIR',str(ROOT/'log/plugins/veluxactive')))
OLD=CFG/'homekit_pairing.json'; NEW=CFG/'homekit_aio_pairing.json'
STATUS=DATA/'hap_migration_status.json'; LOCK=DATA/'hap_migration.lock'
MAP=DATA/'hap_device_mapping.json'
COOLDOWN=600

def event_log(msg):
    LOG.mkdir(parents=True,exist_ok=True)
    with (LOG/'veluxactive.log').open('a',encoding='utf-8') as f:
        f.write(time.strftime('%Y-%m-%d %H:%M:%S')+' HAP MIGRATION '+msg+'\n')

def status(state, **details):
    previous=load(STATUS,{})
    previous.update({'state':state,'updated_at':int(time.time()),**details})
    atomic_json(STATUS,previous)
    return previous

def safe_identity(path):
    data=load(path,{})
    obj=data.get('velux_events') if isinstance(data,dict) else None
    if not isinstance(obj,dict): return None
    gateway=str(obj.get('AccessoryPairingID','')).strip().lower()
    controller=str(obj.get('iOSPairingId','')).strip()
    return (gateway,controller) if gateway and controller else None

def migrate_legacy_mapping(targets):
    """Re-bind only prior exact AIDs from same authenticated gateway pairing.

    No AID guessing, no filename/list-order dependence. Existing unbound maps
    remain backed up and invalid entries are retained as diagnostics only.
    """
    before=load(MAP,{})
    if not isinstance(before,dict) or not before: return (0,0)
    if safe_identity(OLD)!=safe_identity(NEW) or not safe_identity(NEW):
        raise RuntimeError('Gateway-/Controller-ID nach Migration stimmt nicht überein')
    actors=cloud_actors(load(DATA/'state.json',{}))
    if not actors: return (0,len(before))
    fp=pairing_fingerprint()
    if not fp: return (0,len(before))
    candidates={}; used=set()
    for aid,entry in before.items():
        aid=str(aid)
        if aid not in targets or not isinstance(entry,dict): continue
        key=str(entry.get('device_key',''))
        if not key or key in used or key not in actors: continue
        actor=actors[key]
        if entry.get('pair_fingerprint') and entry['pair_fingerprint']!=fp: continue
        if str(entry.get('position_key',''))!=actor['position_key']: continue
        if entry.get('cloud_id') and str(entry['cloud_id'])!=actor['cloud_id']: continue
        if not actor['cloud_id'] or not actor['home_id']: continue
        candidates[aid]={**entry,'device_key':key,'cloud_id':actor['cloud_id'],
                         'home_id':actor['home_id'],'position_key':actor['position_key'],
                         'method':entry.get('method','migration') if entry.get('pair_fingerprint') else 'verified_legacy_mapping',
                         'pair_fingerprint':fp,'migrated_at':int(time.time())}
        used.add(key)
    if candidates and candidates!=before:
        # Durable exact pre-migration snapshot. Never overwrite on a retry.
        snapshot=DATA/'hap_device_mapping_before_migration.json'
        if not snapshot.exists(): atomic_json(snapshot,before)
        # Retain unmatched entries separately for diagnosis; they do not get
        # automatically bound to possibly different physical actuators.
        rejected={aid:entry for aid,entry in before.items() if str(aid) not in candidates}
        if rejected: atomic_json(DATA/'hap_device_mapping_unverified.json',rejected)
        atomic_json(MAP,candidates)
    return len(candidates),len(before)

def finalize():
    if safe_identity(OLD)!=safe_identity(NEW) or not safe_identity(NEW):
        raise RuntimeError('Kopplungsidentität kann nicht eindeutig bestätigt werden')
    raw=command('accessories',timeout=75)
    chars,metadata,rawlines=convert_accessories(raw)
    if not hap_targets(chars):
        raise RuntimeError('Authentifizierter Gateway-Zugriff, aber keine beschreibbaren HAP-Aktoren erkannt')
    # Rebuild after real Pair-Verify: old characteristic IDs may be stale.
    atomic_json(DATA/'event_characteristics.json',chars)
    atomic_json(DATA/'event_accessory_metadata.json',metadata)
    targets=hap_targets(chars)
    migrated,total=migrate_legacy_mapping(targets)
    status('verified',verified=True,accessories=len(raw),mapped=migrated,
           previous_mappings=total,error='',checked_at=int(time.time()))
    event_log(f'ERFOLG: authentifizierte Kopplung, {len(raw)} HAP-Accessories, {migrated}/{total} alte Zuordnungen übernommen')

def run():
    DATA.mkdir(parents=True,exist_ok=True)
    with LOCK.open('a+') as fd:
        try: fcntl.flock(fd.fileno(),fcntl.LOCK_EX|fcntl.LOCK_NB)
        except BlockingIOError: return
        if not OLD.is_file() or OLD.is_symlink(): return
        newstate=inspect_pair(NEW)
        if newstate['state'] not in ('missing','plausible'):
            status('blocked',error='Vorhandene neue Kopplungsdatei ist ungültig; keine Überschreibung')
            return
        previous=load(STATUS,{})
        if newstate['state']=='plausible' and previous.get('state')=='verified': return
        # An already working aiohomekit pairing can coexist with an old
        # homekit_python file after a deliberate new pairing. It must not
        # trigger an accidental legacy migration or block its eventstream.
        if (newstate['state']=='plausible' and safe_identity(OLD)!=safe_identity(NEW)):
            if previous.get('state') in ('checking','credentials_verified','retry_pending'):
                status('existing_new_pairing',error='Bestehende aiohomekit-Kopplung hat Vorrang; Legacy-Migration übersprungen')
            return
        now=time.time()
        if now-int(previous.get('last_attempt_at',0) or 0)<COOLDOWN: return
        if not (DATA/'hap_venv/bin/python').is_file():
            status('waiting_dependency',error='aiohomekit-Umgebung fehlt')
            return
        status('checking',last_attempt_at=int(now),error='')
        try:
            if newstate['state']=='missing':
                result=command('migrate',timeout=75)
                if not isinstance(result,dict) or not result.get('verified') or not result.get('migrated'):
                    raise RuntimeError('Gateway-Authentifizierung der alten Schlüssel fehlgeschlagen')
                status('credentials_verified',verified=True)
            finalize()
        except Exception as exc:
            # Never store exception details that might include credentials or
            # responses; only a safe type and a generic user-facing diagnosis.
            kind=type(exc).__name__
            status('retry_pending',error='Gatewayprüfung oder Zuordnungsabgleich nicht abgeschlossen',
                   error_type=kind,verified=inspect_pair(NEW)['state']=='plausible')
            event_log(f'WARNUNG: Prüfung nicht abgeschlossen ({kind}); nächste Wiederholung frühestens nach 10 Minuten')

if __name__=='__main__':
    run()
