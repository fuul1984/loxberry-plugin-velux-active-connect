#!/usr/bin/env python3
"""Isolated aiohomekit IP HAP backend. No cloud/UDP code or system Python changes."""
import argparse
import asyncio
import json
import os
import re
import secrets
import stat
import sys
import tempfile
from pathlib import Path
from hap_pairing_store import inspect as inspect_pair, ALIAS as PAIR_ALIAS

CFG=Path(os.environ.get('LBPCONFIGDIR','/opt/loxberry/config/plugins/veluxactive'))
DATA=Path(os.environ.get('LBPDATADIR','/opt/loxberry/data/plugins/veluxactive'))
PAIR=CFG/'homekit_aio_pairing.json'
LEGACY_PAIR=CFG/'homekit_pairing.json'
ALIAS=PAIR_ALIAS

def save_secure(controller):
    """Durably store a verified HAP pairing without overwriting older keys.

    If the final name cannot be created after the gateway accepted the setup,
    keep a private recovery copy. Never discard valid keys in that situation.
    """
    CFG.mkdir(parents=True, exist_ok=True)
    fd, filename=tempfile.mkstemp(prefix='.aio-pair-',dir=CFG)
    os.close(fd)
    persisted=False
    try:
        os.chmod(filename,0o600)
        controller.save_data(filename)
        if inspect_pair(filename)['state'] != 'plausible':
            raise RuntimeError('HomeKit-Schlüssel wurden nicht vollständig registriert; Speicherung verweigert')
        with open(filename,'rb') as stream:
            os.fsync(stream.fileno())
        os.chmod(filename,0o600)
        # No implicit overwrite, even under concurrent CGI requests.
        os.link(filename, PAIR)
        persisted=True
    except Exception as error:
        if os.path.exists(filename) and inspect_pair(filename)['state']=='plausible':
            # Retain secrets in a private file if the gateway has already paired.
            emergency=CFG/('hap_uncommitted_pair_'+secrets.token_hex(12)+'.json')
            os.rename(filename,emergency)
            os.chmod(emergency,0o600)
            raise RuntimeError('Gateway-Pairing möglicherweise abgeschlossen, aber das Speichern der Hauptdatei scheiterte. '
                'Schlüssel in einer privaten Wiederherstellungsdatei gesichert. Keine erneute Kopplung oder Reset durchführen; HAP-Diagnose verwenden.') from error
        raise
    finally:
        if os.path.exists(filename): os.unlink(filename)
    return persisted

def normalize_code(code):
    digits=re.sub('[^0-9]','',code)
    if len(digits)!=8: raise ValueError('HomeKit-Code muss 8 Ziffern enthalten')
    return f'{digits[:3]}-{digits[3:5]}-{digits[5:]}'

async def run(action, args):
    from aiohomekit import Controller
    from zeroconf.asyncio import AsyncZeroconf, AsyncServiceBrowser
    from aiohomekit.zeroconf import ZeroconfServiceListener
    zc=AsyncZeroconf()
    # aiohomekit 4.0.1 registers both IP (TCP) and CoAP (UDP) transports.
    # Its controller requires an active browser for *each* supported HAP type
    # during startup, even when this gateway only advertises HAP over TCP.
    # Match aiohomekit's own CLI setup; do not patch private library internals.
    browser=AsyncServiceBrowser(
        zc.zeroconf,
        ["_hap._tcp.local.", "_hap._udp.local."],
        listener=ZeroconfServiceListener(),
    )
    controller=Controller(async_zeroconf_instance=zc)
    try:
        async with controller:
            state = inspect_pair(PAIR)
            if state['state'] == 'plausible':
                controller.load_data(str(PAIR))
            if action=='migrate':
                # Legacy homekit_python 0.19 stores controller secrets under
                # config/homekit_pairing.json with the same HAP key material.
                # Never remove the legacy file, nor make an unverified copy
                # the new authoritative controller credentials.
                if state['state'] != 'missing':
                    raise RuntimeError('Migration gesperrt: Neue Kopplungsdatei existiert bereits. Keine Schlüssel überschreiben.')
                if LEGACY_PAIR.is_symlink() or not LEGACY_PAIR.is_file():
                    raise RuntimeError('Keine reguläre alte HomeKit-Kopplungsdatei vorhanden')
                # Stable v1.5.0 homekit_python saved its JSON using the process
                # umask (typically 0644). Restrict its mode BEFORE any key read.
                # Never follow links or change a file that this process does not own.
                stat_info=LEGACY_PAIR.lstat()
                if (not stat.S_ISREG(stat_info.st_mode) or stat_info.st_nlink != 1
                        or not 0 < stat_info.st_size <= 128*1024):
                    raise RuntimeError('Legacy-Kopplungsdatei ist kein einzelnes reguläres JSON oder hat unzulässige Grösse')
                if stat_info.st_mode & 0o077:
                    if stat_info.st_uid != os.geteuid():
                        raise RuntimeError('Legacy-Dateirechte können nicht sicher korrigiert werden: Besitzer abweichend')
                    os.chmod(LEGACY_PAIR,0o600,follow_symlinks=False)
                descriptor=os.open(LEGACY_PAIR,os.O_RDONLY | getattr(os,'O_NOFOLLOW',0))
                try:
                    active=os.fstat(descriptor)
                    if (not stat.S_ISREG(active.st_mode) or active.st_nlink!=1
                            or active.st_mode & 0o077 or active.st_size>128*1024
                            or (active.st_ino,active.st_dev)!=(stat_info.st_ino,stat_info.st_dev)):
                        raise RuntimeError('Legacy-Kopplungsdatei wurde während der Prüfung verändert')
                    with os.fdopen(descriptor,'r',encoding='utf-8') as secure_file:
                        descriptor=-1
                        old=json.load(secure_file)
                finally:
                    if descriptor!=-1: os.close(descriptor)
                try:
                    entry=old.get(ALIAS) if isinstance(old,dict) else None
                    required=('AccessoryPairingID','iOSPairingId','iOSDeviceLTSK','iOSDeviceLTPK','AccessoryLTPK')
                    if not isinstance(entry,dict) or not all(isinstance(entry.get(k),str) and entry[k] for k in required):
                        raise ValueError('Legacy-Kopplungsdaten unvollständig')
                    credentials=entry.copy()
                    credentials.setdefault('Connection','IP')
                    pairing=controller.load_pairing(ALIAS,credentials)
                    accessories=await asyncio.wait_for(pairing.list_accessories_and_characteristics(),timeout=35)
                    if not isinstance(accessories,list) or not accessories:
                        raise RuntimeError('Gateway liefert nach Legacy-Authentifizierung keine Geräte')
                except (OSError,ValueError,KeyError) as error:
                    raise RuntimeError('Alte HomeKit-Schlüssel konnten nicht gelesen oder authentifiziert werden: '+type(error).__name__) from error
                save_secure(controller)
                return {'migrated':True,'verified':True,'accessories':len(accessories)}
            if action=='recover':
                # A failed filesystem commit *after* Pair-Setup can leave an
                # authenticated controller in a 0600 emergency file. Recover
                # only after proving its keys against the real gateway.
                if state['state'] != 'missing':
                    raise RuntimeError('Wiederherstellung gesperrt: Hauptkopplungsdatei existiert. Keine Schlüssel überschreiben.')
                options=[candidate for candidate in CFG.glob('hap_uncommitted_pair_*.json')
                         if inspect_pair(candidate)['state']=='plausible']
                if len(options)!=1:
                    raise RuntimeError('Wiederherstellung erfordert genau eine vollständige private Notfall-Kopplungsdatei')
                controller.load_data(str(options[0]))
                if ALIAS not in controller.aliases:
                    raise RuntimeError('Notfall-Kopplung kann nicht geladen werden')
                stored=controller.aliases[ALIAS]
                # This call requires successful HomeKit Pair-Verify, not just
                # a structurally plausible credentials file.
                accessories=await asyncio.wait_for(stored.list_accessories_and_characteristics(),timeout=35)
                if not isinstance(accessories,list) or not accessories:
                    raise RuntimeError('HAP-Verifizierung der Notfallschlüssel lieferte keine Geräte')
                save_secure(controller)
                return {'recovered':True,'verified':True,'accessories':len(accessories)}
            if action=='pair':
                if state['state'] != 'missing':
                    raise RuntimeError('HomeKit-Kopplungsdatei bereits vorhanden (' + state['state'] + '). Nicht überschreiben; zuerst Kopplungsanalyse und HAP-Verifizierung ausführen')
                if not args.device_id:
                    raise RuntimeError('Eindeutige HAP-Geräte-ID fehlt. Gateway zuerst per mDNS ermitteln')
                discovery=await controller.async_find(args.device_id,timeout=12)
                desc=discovery.description
                # Fail closed: do not pair a different HomeKit accessory merely because it is visible.
                host=str(getattr(desc,'address',''))
                if args.host and args.host!=host and args.host not in [str(a) for a in (getattr(desc,'addresses',[]) or [])]:
                    raise RuntimeError('HAP-ID gefunden, aber Gateway-IP stimmt nicht überein: '+host)
                finish=await discovery.async_start_pairing(ALIAS)
                pairing=await finish(normalize_code(args.code))
                # Discovery registers on the transport controller only. Explicitly
                # register with the top-level controller, whose aliases are used
                # by save_data() and every subsequent command after restart.
                credentials = pairing.pairing_data
                if not isinstance(credentials, dict) or credentials.get('AccessoryPairingID','').lower() != args.device_id.lower():
                    raise RuntimeError('HomeKit-Gateway-ID nach Pairing unerwartet; Schlüssel werden nicht gespeichert')
                controller.load_pairing(ALIAS, credentials)
                if ALIAS not in controller.aliases:
                    raise RuntimeError('HomeKit-Kopplung wurde nicht in der Controller-Verwaltung registriert')
                save_secure(controller)
                return {'paired':True,'device_id':args.device_id,'host':host,'port':getattr(desc,'port',None),'mode':'aiohomekit'}
            if state['state'] != 'plausible':
                raise RuntimeError('aiohomekit-Kopplung fehlt oder ist unvollständig (' + state['state'] + '). Kopplungsanalyse verwenden; nicht erneut koppeln oder zurücksetzen')
            if ALIAS not in controller.aliases:
                raise RuntimeError('HAP-Kopplung nicht ladbar; keine automatische Migration oder Löschung')
            pairing=controller.aliases[ALIAS]
            if action=='accessories':
                raw=await pairing.list_accessories_and_characteristics()
                return raw
            if action=='write':
                if args.aid<1 or args.iid<1 or not 0<=args.value<=100:
                    raise ValueError('Ungültige HAP-Ziel-Characteristic oder Position')
                result=await pairing.put_characteristics([(args.aid,args.iid,args.value)])
                if result:
                    raise RuntimeError('HAP-Schreibfehler: '+str(result)[:300])
                return {'ok':True,'id':f'{args.aid}.{args.iid}','value':args.value}
            if action=='events':
                ids=[tuple(int(z) for z in cid.split('.')) for cid in args.ids]
                if not ids or any(aid <= 0 or iid <= 0 for aid,iid in ids):
                    raise RuntimeError('Keine gültigen HAP-Characteristics zum Abonnieren')
                # Some KIG gateways emit only PositionState=stopped after a
                # movement, without a separate CurrentPosition event. Read
                # measured position on that event; never report TargetPosition
                # as the actual position (reported in FHEM/HA community).
                current_by_aid={}; stopped_iids=set()
                try:
                    snapshot_for_types=await pairing.list_accessories_and_characteristics()
                    for acc in snapshot_for_types:
                        aid=int(acc.get('aid',0))
                        for svc in acc.get('services',[]):
                            for ch in svc.get('characteristics',[]):
                                uuid=str(ch.get('type','')).upper().split('-')[0].lstrip('0')
                                iid=int(ch.get('iid',0)); perms=ch.get('perms',[])
                                if uuid=='6D' and 'pr' in perms: current_by_aid[aid]=iid
                                if uuid=='72': stopped_iids.add((aid,iid))
                except Exception:
                    pass  # Existing event subscriptions still work without this optimisation.
                refresh_pending=set()
                refresh_tasks=set()
                async def refresh_after_stop(aid):
                    try:
                        await asyncio.sleep(0.4)
                        if aid not in current_by_aid: return
                        iid=current_by_aid[aid]
                        result=await pairing.get_characteristics([(aid,iid)])
                        item=result.get((aid,iid)) if isinstance(result,dict) else None
                        if isinstance(item,dict) and 'value' in item:
                            handler({(aid,iid):item})
                    except Exception as exc:
                        print(json.dumps({'warning':'Positionsabgleich nach Stopp fehlgeschlagen',
                                          'type':type(exc).__name__}),flush=True)
                    finally:
                        refresh_pending.discard(aid)
                def handler(events):
                    for (aid,iid), item in events.items():
                        value=item.get('value') if isinstance(item,dict) else item
                        payload={'id':f'{aid}.{iid}','value':value}
                        print(json.dumps(payload,ensure_ascii=False,default=str),flush=True)
                        if ((aid,iid) in stopped_iids and str(value) in ('2','2.0')
                                and aid in current_by_aid and aid not in refresh_pending):
                            refresh_pending.add(aid)
                            task=asyncio.create_task(refresh_after_stop(aid))
                            refresh_tasks.add(task)
                            task.add_done_callback(refresh_tasks.discard)
                pairing.dispatcher_connect(handler)
                # aiohomekit may return None (subscriptions not supported) or {}
                # when disconnected. Neither may be advertised as a live stream.
                failures=await pairing.subscribe(ids)
                if failures is None or not getattr(pairing, 'supports_subscribe', False) or not pairing.is_connected:
                    raise RuntimeError('HAP-Event-Abonnement nicht bestätigt: Gerät getrennt oder Push nicht unterstützt')
                rejected=[]
                if isinstance(failures, dict):
                    rejected=[key for key, result in failures.items()
                              if not isinstance(result, dict) or result.get('status', 0) != 0]
                if len(rejected) >= len(set(ids)):
                    raise RuntimeError('Alle HAP-Event-Abonnements wurden vom Gateway abgelehnt')
                if rejected:
                    print(json.dumps({'warning':'Einzelne HAP-Subscriptions fehlgeschlagen',
                                      'rejected':len(rejected),'requested':len(set(ids))}),flush=True)
                print(json.dumps({'status':'subscribed','count':len(set(ids))-len(rejected)}),flush=True)
                # Re-synchronize status after a reconnect; missed events must not
                # leave Loxone with stale positions until the next user action.
                try:
                    snapshot=await pairing.list_accessories_and_characteristics()
                    wanted=set(ids)
                    values={}
                    for accessory in snapshot:
                        aid=int(accessory.get('aid',0))
                        for service in accessory.get('services',[]):
                            for characteristic in service.get('characteristics',[]):
                                key=(aid,int(characteristic.get('iid',0)))
                                if key in wanted and 'value' in characteristic and 'pr' in characteristic.get('perms',[]):
                                    values[key]={'value':characteristic['value']}
                    if values: handler(values)
                except Exception as e:
                    print(json.dumps({'warning':'Initialer HAP-Statusabgleich nicht verfügbar','type':type(e).__name__}),flush=True)
                # A disconnected socket cannot deliver events. Force a fresh
                # authenticated session instead of reporting indefinite success.
                while True:
                    await asyncio.sleep(60)
                    if not pairing.is_connected:
                        raise RuntimeError('HAP-Verbindung unterbrochen; Event-Abonnement wird neu aufgebaut')
            raise RuntimeError('Unbekannte Aktion')
    finally:
        await browser.async_cancel()
        await zc.async_close()

def main():
    ap=argparse.ArgumentParser()
    ap.add_argument('action',choices=['discover','pair','migrate','recover','accessories','events','write'])
    ap.add_argument('--host',default='')
    ap.add_argument('--device-id',default='')
    ap.add_argument('--code-stdin',action='store_true')
    ap.add_argument('--code',default='')
    ap.add_argument('--ids',nargs='*',default=[])
    ap.add_argument('--aid',type=int,default=0)
    ap.add_argument('--iid',type=int,default=0)
    ap.add_argument('--value',type=int,default=-1)
    args=ap.parse_args()
    if args.code_stdin: args.code=sys.stdin.readline().strip()
    try:
        if args.action=='discover':
            from event_setup import _discover_zeroconf
            found, err=_discover_zeroconf(args.host)
            if not found: raise RuntimeError('Kein HAP-Dienst per mDNS gefunden: '+str(err))
            result=found
        else:
            result=asyncio.run(run(args.action,args))
        print(json.dumps(result,ensure_ascii=False,default=str))
    except Exception as exc:
        # The supplied setup PIN must never be logged.
        safe=str(exc).replace(args.code,'[redacted]') if args.code else str(exc)
        print(json.dumps({'error':type(exc).__name__+': '+safe},ensure_ascii=False))
        sys.exit(1)
if __name__=='__main__': main()
