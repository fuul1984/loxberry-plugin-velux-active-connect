#!/usr/bin/env python3
import json,os,re,signal,subprocess,sys,time,tempfile
from pathlib import Path
from hap_pairing_store import inspect as inspect_hap_pair
from hap_mapping import cloud_actors, hap_targets, valid_mapping, auto_map, atomic_json, pairing_fingerprint, persist_auto_mapping, observe_hap_movement
CFG=Path(os.environ.get('LBPCONFIGDIR','/opt/loxberry/config/plugins/veluxactive')); DATA=Path(os.environ.get('LBPDATADIR','/opt/loxberry/data/plugins/veluxactive')); LOG=Path(os.environ.get('LBPLOGDIR','/opt/loxberry/log/plugins/veluxactive'))
PAIR=CFG/'homekit_aio_pairing.json'; CHARS=DATA/'event_characteristics.json'; STATUS=DATA/'event_status.json'; PID=DATA/'event_listener.pid'; CONFIG=CFG/'config.json'; STATE=DATA/'state.json'; UDP_LAST=DATA/'udp_last_sent.json'; ALIAS='velux_events'; MAPPING=DATA/'hap_device_mapping.json'; LEARN=DATA/'hap_mapping_pending.json'; MANUAL_LEARN=DATA/'hap_manual_learning.json'; LOCAL=DATA/'local_values.json'; LOCALMAP=DATA/'hap_local_mapping.json'
STOP=False; CHILD=None
EVENT_VALUES={}

def log(s):
    LOG.mkdir(parents=True,exist_ok=True)
    with open(LOG/'veluxactive.log','a',encoding='utf-8') as f: f.write(time.strftime('%Y-%m-%d %H:%M:%S')+' EVENT '+s+'\n')
def save(**kw):
    try: d=json.loads(STATUS.read_text(encoding='utf-8'))
    except: d={}
    d.update(kw); STATUS.parent.mkdir(parents=True,exist_ok=True); STATUS.write_text(json.dumps(d,indent=2,ensure_ascii=False),encoding='utf-8')
def stop(sig=None,frame=None):
    global STOP,CHILD
    STOP=True; log('LISTENER STOP angefordert')
    if CHILD and CHILD.poll() is None:
        try: CHILD.terminate()
        except: pass
signal.signal(signal.SIGTERM,stop); signal.signal(signal.SIGINT,stop)

def load_ids():
    if inspect_hap_pair(PAIR)['state']!='plausible':
        raise RuntimeError('Eventstream deaktiviert: HomeKit-Schlüssel fehlen oder sind unvollständig. Kopplungsanalyse verwenden, keine Schlüssel löschen.')
    try:
        chars=json.loads(CHARS.read_text(encoding='utf-8'))
        ids=[x['id'] for x in chars if isinstance(x,dict) and x.get('id') and 'ev' in str(x.get('permissions','')).lower()]
        if ids:
            return ids
    except Exception:
        pass

    # Productive self-initialisation: a valid HAP pairing is sufficient.
    # The former diagnostic button must not be required after install/reboot.
    if not PAIR.exists():
        raise RuntimeError('Eventstream ist nicht gekoppelt.')
    log('AUTO INIT -> Event-Characteristics fehlen; werden aus vorhandener HAP-Kopplung gelesen')
    setup=Path(__file__).resolve().parent/'event_setup.py'
    r=subprocess.run([sys.executable,str(setup),'accessories'],capture_output=True,text=True,timeout=60,
                     env={**os.environ,'LBPCONFIGDIR':str(CFG),'LBPDATADIR':str(DATA),'LBPLOGDIR':str(LOG)})
    if r.returncode != 0:
        raise RuntimeError('Automatische Eventstream-Initialisierung fehlgeschlagen: '+(r.stderr.strip() or r.stdout.strip() or 'unbekannter Fehler'))
    try:
        chars=json.loads(CHARS.read_text(encoding='utf-8'))
        ids=[x['id'] for x in chars if isinstance(x,dict) and x.get('id') and 'ev' in str(x.get('permissions','')).lower()]
    except Exception as e:
        raise RuntimeError('Automatische Eventstream-Initialisierung lieferte keine gültigen Characteristics: '+str(e))
    if not ids:
        raise RuntimeError('Automatische Eventstream-Initialisierung fand keine eventfähigen Characteristics.')
    log('AUTO INIT OK -> '+str(len(ids))+' Event-Characteristics eingerichtet')
    return ids


def load_json(path, default):
    try: return json.loads(path.read_text(encoding='utf-8'))
    except Exception: return default

def slug(s):
    text=str(s).strip().translate(str.maketrans({'ä':'ae','ö':'oe','ü':'ue','Ä':'Ae','Ö':'Oe','Ü':'Ue','ß':'ss'}))
    return re.sub(r'[^a-zA-Z0-9_]+','_',text).strip('_').lower() or 'unknown'

def udp_path(value):
    return '.'.join(slug(x) for x in str(value).split('.') if str(x).strip()) or 'value'

def position_key():
    state=load_json(STATE,{})
    values=state.get('values',{}) if isinstance(state,dict) else {}
    keys=[k for k in values if str(k).startswith('module.') and str(k).endswith('.position')]
    if len(keys)==1: return keys[0]
    if not keys: return None
    # Multiple windows need explicit HAP accessory-to-module mapping; never guess.
    log('UDP SKIP -> mehrere Positionswerte vorhanden, HAP-Zuordnung ist nicht eindeutig: '+', '.join(keys))
    return None

def send_position_udp(value, source):
    cfg=load_json(CONFIG,{})
    if not cfg.get('udp_enabled'): return False
    key=position_key()
    if not key:
        log('UDP SKIP -> kein eindeutiger bestehender Fenster-Positionswert gefunden')
        return False
    rules=cfg.get('udp_messages',{}) if isinstance(cfg.get('udp_messages',{}),dict) else {}
    rule=rules.get(key)
    enabled=bool(cfg.get('udp_auto_new',True)) if not isinstance(rule,dict) else bool(rule.get('enabled',True))
    if not enabled:
        log('UDP SKIP -> '+key+' ist in UDP-Messages deaktiviert')
        return False
    target=key if not isinstance(rule,dict) else (rule.get('name') or key)
    target=udp_path(target)
    try:
        if isinstance(value,str) and value.lower() in ('null','none',''): return False
        number=float(value)
        value=int(number) if number.is_integer() else number
    except (TypeError,ValueError):
        log('UDP SKIP -> ungültiger Positionswert '+repr(value))
        return False
    mode=str(cfg.get('udp_send_mode','always') or 'always').lower()
    cache=load_json(UDP_LAST,{}) if mode=='changed' else {}
    try: boot_id=Path('/proc/sys/kernel/random/boot_id').read_text().strip()
    except Exception: boot_id='unknown'
    last_sent=cache.get('values',{}) if isinstance(cache,dict) and cache.get('boot_id')==boot_id and isinstance(cache.get('values'),dict) else {}
    if mode=='changed' and last_sent.get(target)==value:
        log(f'UDP SKIP -> {target}={value} unverändert ({source})')
        return False
    msno=max(1,int(cfg.get('miniserver_no',1))); port=int(cfg.get('udp_port',7000)); prefix=slug(cfg.get('udp_prefix','velux'))
    helper=Path(__file__).resolve().parent/'loxberry_bridge.pl'
    payload={target:value}
    r=subprocess.run([str(helper),'send',str(msno),str(port),prefix],input=json.dumps(payload,ensure_ascii=False),capture_output=True,text=True,timeout=30)
    if r.returncode!=0: raise RuntimeError('LoxBerry UDP: '+(r.stderr.strip() or r.stdout.strip() or 'unbekannter Fehler'))
    if mode=='changed':
        last_sent[target]=value
        tmp=UDP_LAST.with_suffix('.json.tmp')
        tmp.write_text(json.dumps({'boot_id':boot_id,'values':last_sent},indent=2,ensure_ascii=False),encoding='utf-8'); os.chmod(tmp,0o600); tmp.replace(UDP_LAST)
    log(f'UDP TX -> MS#{msno}:{port} {prefix}.{target}={value} [Eventstream {source}]')
    return True


def normalize_local_value(name, raw):
    n=str(name).strip().lower()
    if str(raw).strip().lower() in ('true','false'):
        return 1 if str(raw).strip().lower()=='true' else 0
    try:
        x=float(raw)
        # HomeKit current-relative-humidity is already a percentage (0..100).
        # Converting 0.5 into 50 would silently corrupt low-humidity readings.
        return int(x) if x.is_integer() else round(x,3)
    except (TypeError,ValueError):
        return raw

def local_candidates(name):
    state=load_json(STATE,{})
    values=state.get('values',{}) if isinstance(state,dict) else {}
    n=str(name).strip().lower()
    # Strict semantic aliases only. We deliberately do not map unknown HAP names by
    # ordering/AID. This makes the mechanism reusable for windows, shutters and
    # sensors without risking a value being assigned to the wrong VELUX device.
    aliases={
        'temperature.current': ('temperature',),
        'relative-humidity.current': ('humidity',),
        'humidity.current': ('humidity',),
        'carbon-dioxide.level': ('co2',),
        'co2.current': ('co2',),
        'light-level.current': ('lux','light'),
        'current-ambient-light-level': ('lux','light'),
        'battery-level': ('battery','battery_level'),
        'status-low-battery': ('low_battery','battery_low'),
    }
    tails=aliases.get(n,())
    tests={n: (lambda k,tails=tails: any(str(k).lower().endswith('.'+tail) for tail in tails))} if tails else {}
    fn=tests.get(n)
    return [k for k in values if fn and fn(k)]

def resolved_local_key(cid, name, aid):
    mapping=load_json(LOCALMAP,{})
    if isinstance(mapping,dict):
        e=mapping.get(str(cid))
        if isinstance(e,dict) and e.get('key'):
            return e.get('key')
    candidates=local_candidates(name)
    if len(candidates)!=1:
        return None
    key=candidates[0]
    if not isinstance(mapping,dict): mapping={}
    mapping[str(cid)]={'key':key,'name':name,'aid':aid,'method':'unique_cloud_value','mapped_at':int(time.time())}
    LOCALMAP.parent.mkdir(parents=True,exist_ok=True)
    tmp=LOCALMAP.with_suffix('.json.tmp'); tmp.write_text(json.dumps(mapping,indent=2,ensure_ascii=False),encoding='utf-8'); os.chmod(tmp,0o600); tmp.replace(LOCALMAP)
    log(f'LOCAL MAP -> {cid} {name} = {key} (eindeutig automatisch)')
    return key

def prepare_local_mappings():
    # Resolve every safely identifiable event value at listener start. Previously a
    # mapping appeared only after the first event, which made quiet values such as
    # humidity look like Cloud values after an update/reboot.
    count=0
    for cid,meta in characteristic_index().items():
        name=str(meta.get('name','')).strip().lower()
        if not name or name.startswith('position.'):
            continue
        try: aid=int(meta.get('aid',str(cid).split('.')[0]))
        except Exception: continue
        if resolved_local_key(cid,name,aid): count+=1
    log(f'LOCAL MAP INIT -> {count} lokale Wertzuordnung(en) eindeutig vorbereitet')
    return count

def save_local_value(key, value, cid, name, aid):
    data=load_json(LOCAL,{})
    if not isinstance(data,dict): data={}
    vals=data.get('values',{}) if isinstance(data.get('values'),dict) else {}
    vals[key]={'value':value,'timestamp':int(time.time()),'characteristic':cid,'name':name,'aid':aid,'source':'EVENTSTREAM'}
    data={'updated_at':int(time.time()),'values':vals}
    LOCAL.parent.mkdir(parents=True,exist_ok=True)
    tmp=LOCAL.with_suffix('.json.tmp'); tmp.write_text(json.dumps(data,indent=2,ensure_ascii=False),encoding='utf-8'); os.chmod(tmp,0o600); tmp.replace(LOCAL)

def send_generic_udp(key, value, cid, name):
    cfg=load_json(CONFIG,{})
    if not cfg.get('udp_enabled'): return False
    rules=cfg.get('udp_messages',{}) if isinstance(cfg.get('udp_messages',{}),dict) else {}
    rule=rules.get(key)
    enabled=bool(cfg.get('udp_auto_new',True)) if not isinstance(rule,dict) else bool(rule.get('enabled',True))
    if not enabled: return False
    target=udp_path(key if not isinstance(rule,dict) else (rule.get('name') or key))
    mode=str(cfg.get('udp_send_mode','always') or 'always').lower()
    cache=load_json(UDP_LAST,{}) if mode=='changed' else {}
    try: boot_id=Path('/proc/sys/kernel/random/boot_id').read_text().strip()
    except Exception: boot_id='unknown'
    last_sent=cache.get('values',{}) if isinstance(cache,dict) and cache.get('boot_id')==boot_id and isinstance(cache.get('values'),dict) else {}
    if mode=='changed' and last_sent.get(target)==value:
        log(f'UDP SKIP -> {target}={value} unverändert [Eventstream {cid} {name}]'); return False
    msno=max(1,int(cfg.get('miniserver_no',1))); port=int(cfg.get('udp_port',7000)); prefix=slug(cfg.get('udp_prefix','velux'))
    helper=Path(__file__).resolve().parent/'loxberry_bridge.pl'
    r=subprocess.run([str(helper),'send',str(msno),str(port),prefix],input=json.dumps({target:value},ensure_ascii=False),capture_output=True,text=True,timeout=30)
    if r.returncode!=0: raise RuntimeError('LoxBerry UDP: '+(r.stderr.strip() or r.stdout.strip() or 'unbekannter Fehler'))
    if mode=='changed':
        last_sent[target]=value
        tmp=UDP_LAST.with_suffix('.json.tmp'); tmp.write_text(json.dumps({'boot_id':boot_id,'values':last_sent},indent=2,ensure_ascii=False),encoding='utf-8'); os.chmod(tmp,0o600); tmp.replace(UDP_LAST)
    log(f'UDP TX -> MS#{msno}:{port} {prefix}.{target}={value} [Eventstream {cid} {name}]')
    return True

def characteristic_index():
    chars=load_json(CHARS,[])
    return {str(c.get('id')):c for c in chars if isinstance(c,dict) and c.get('id')} if isinstance(chars,list) else {}

def initialize_actor_mapping():
    """Auto-map only unique names or a single Cloud actor to a single HAP cover."""
    state=load_json(STATE,{})
    chars=load_json(CHARS,[])
    actors=cloud_actors(state)
    targets=hap_targets(chars)
    if not actors or not targets: return 0
    saved=load_json(MAPPING,{})
    # Existing manual mapping wins; never guess AIDs from index/order.
    mapped=auto_map(saved,actors,targets,load_json(DATA/'event_accessory_metadata.json',[]))
    if mapped != saved:
        persist_auto_mapping(MAPPING,saved,mapped)
    log(f'HAP ACTOR MAP INIT -> {len(mapped)}/{len(actors)} Cloud-Aktor(en), {len(targets)} beschreibbare HAP-Accessory(s)')
    return len(mapped)


def observe_manual_learning(aid,cid,name,value):
    """Observe movement only; user must explicitly confirm a proposed assignment."""
    if name not in ('position.current','position.target','position.state'): return
    probe=load_json(MANUAL_LEARN,{})
    if not isinstance(probe,dict) or not probe: return
    now=time.time()
    if now>float(probe.get('expires_at',0)):
        MANUAL_LEARN.unlink(missing_ok=True)
        return
    aid=str(aid)
    target_set=hap_targets(load_json(CHARS,[]))
    if aid not in target_set: return
    observed=probe.get('observed_aids',{})
    if not isinstance(observed,dict): observed={}
    entry=observed.get(aid,{})
    # This is a proposal only: a single event inside the short user-armed
    # observation window is enough to offer manual confirmation. AID is never
    # assigned automatically. A full resync may also emit values; warn users
    # to move only the requested device and confirm the accessory.
    if now >= float(probe.get('started_at',0)):
        entry['changed']=True
    entry['last_value']=str(value)
    entry['last_at']=int(now)
    observed[aid]=entry
    probe['observed_aids']=observed
    probe['candidate_aids']=[a for a,e in observed.items() if e.get('changed')]
    atomic_json(MANUAL_LEARN,probe)


def learn_mapping(aid, raw):
    """Correlate a pending cloud command with the matching HAP target event.

    Mappings are learned only while a short-lived pending cloud-fallback command exists.
    A matching target event may correct an older conflicting mapping; no AID-order guess is used.
    """
    pending=load_json(LEARN,{})
    if not isinstance(pending,dict) or not pending:
        return False
    now=time.time()
    if now>float(pending.get('expires_at',0) or 0):
        try: LEARN.unlink()
        except Exception: pass
        return False
    try:
        target=int(float(raw)); expected=int(float(pending.get('target')))
    except Exception: return False
    if target!=expected: return False
    device_key=str(pending.get('device_key','')).strip(); position_key=str(pending.get('position_key','')).strip()
    if not device_key or not position_key: return False
    mapping=load_json(MAPPING,{})
    if not isinstance(mapping,dict): mapping={}
    # One HAP AID must map to exactly one cloud actuator and vice versa.
    # A fresh cloud-fallback -> matching HAP target correlation is stronger evidence
    # than an older learned mapping. This lets the plugin repair a wrong mapping
    # without guessing from AID order. The displaced device becomes deliberately
    # unmapped and will be learned again on its next cloud-fallback command.
    existing=mapping.get(str(aid))
    # A user's explicit choice always wins over a later cloud-correlation guess.
    if isinstance(existing,dict) and existing.get('method') in ('manual','movement_confirmed') and existing.get('device_key')!=device_key:
        log(f'HAP MAP LEARN SKIP -> AID {aid} ist manuell {existing.get("device_key")} zugeordnet')
        return False
    if any(isinstance(e,dict) and e.get('device_key')==device_key and e.get('method') in ('manual','movement_confirmed') and str(a)!=str(aid) for a,e in mapping.items()):
        log(f'HAP MAP LEARN SKIP -> {device_key} besitzt bereits eine manuelle Zuordnung')
        return False
    displaced=None
    if isinstance(existing,dict) and existing.get('device_key') not in (None,'',device_key):
        displaced=str(existing.get('device_key'))
        log(f'HAP MAP CORRECT -> AID {aid}: {displaced} wird durch {device_key} ersetzt (bestätigtes Cloud/Event-Target={target})')

    removed=[]
    for other_aid,entry in list(mapping.items()):
        if str(other_aid)!=str(aid) and isinstance(entry,dict) and entry.get('device_key')==device_key:
            removed.append(str(other_aid))
            del mapping[other_aid]
    if removed:
        log(f'HAP MAP CORRECT -> {device_key}: alte AID-Zuordnung(en) {", ".join(removed)} entfernt')

    mapping[str(aid)]={'device_key':device_key,'position_key':position_key,'learned_at':int(now),'method':'command_event_correlation_corrected' if displaced or removed else 'command_event_correlation', 'pair_fingerprint':pairing_fingerprint()}
    MAPPING.parent.mkdir(parents=True,exist_ok=True)
    tmp=MAPPING.with_suffix('.json.tmp')
    tmp.write_text(json.dumps(mapping,indent=2,ensure_ascii=False),encoding='utf-8')
    os.chmod(tmp,0o600); tmp.replace(MAPPING)
    try: LEARN.unlink()
    except Exception: pass
    log(f'HAP MAP LEARNED -> {device_key} = AID {aid} (target={target})')
    return True

def mapped_position_key(aid):
    state=load_json(STATE,{})
    actors=cloud_actors(state)
    targets=hap_targets(load_json(CHARS,[]))
    aid=str(aid)
    if aid not in targets: return None
    mapping=valid_mapping(load_json(MAPPING,{}),actors,targets)
    if aid in mapping: return mapping[aid]['position_key']
    # One-to-one fallback is only safe with one actual HAP cover, never if
    # there are multiple HAP accessories but only one Cloud actuator.
    if len(actors)==1 and len(targets)==1: return next(iter(actors.values()))['position_key']
    return None

def send_position_udp_for_aid(aid,value,source):
    key=mapped_position_key(aid)
    if not key:
        log(f'UDP SKIP -> HAP AID {aid} noch keinem VELUX-Aktor sicher zugeordnet ({source})')
        return False
    # Reuse existing sender without changing KIX behavior by temporarily using the resolved key.
    state=load_json(STATE,{})
    values=state.get('values',{}) if isinstance(state,dict) else {}
    allkeys=[k for k in values if str(k).startswith('module.') and str(k).endswith('.position')]
    if len(allkeys)==1:
        return send_position_udp(value,source)
    cfg=load_json(CONFIG,{})
    if not cfg.get('udp_enabled'): return False
    rules=cfg.get('udp_messages',{}) if isinstance(cfg.get('udp_messages',{}),dict) else {}
    rule=rules.get(key); enabled=bool(cfg.get('udp_auto_new',True)) if not isinstance(rule,dict) else bool(rule.get('enabled',True))
    if not enabled: return False
    target=udp_path(key if not isinstance(rule,dict) else (rule.get('name') or key))
    try:
        number=float(value); value=int(number) if number.is_integer() else number
    except (TypeError,ValueError): return False
    mode=str(cfg.get('udp_send_mode','always') or 'always').lower()
    cache=load_json(UDP_LAST,{}) if mode=='changed' else {}
    try: boot_id=Path('/proc/sys/kernel/random/boot_id').read_text().strip()
    except Exception: boot_id='unknown'
    last_sent=cache.get('values',{}) if isinstance(cache,dict) and cache.get('boot_id')==boot_id and isinstance(cache.get('values'),dict) else {}
    if mode=='changed' and last_sent.get(target)==value:
        log(f'UDP SKIP -> {target}={value} unverändert [Eventstream AID {aid} {source}]')
        return False
    msno=max(1,int(cfg.get('miniserver_no',1))); port=int(cfg.get('udp_port',7000)); prefix=slug(cfg.get('udp_prefix','velux'))
    helper=Path(__file__).resolve().parent/'loxberry_bridge.pl'
    r=subprocess.run([str(helper),'send',str(msno),str(port),prefix],input=json.dumps({target:value},ensure_ascii=False),capture_output=True,text=True,timeout=30)
    if r.returncode!=0: raise RuntimeError('LoxBerry UDP: '+(r.stderr.strip() or r.stdout.strip() or 'unbekannter Fehler'))
    if mode=='changed':
        last_sent[target]=value
        tmp=UDP_LAST.with_suffix('.json.tmp'); tmp.write_text(json.dumps({'boot_id':boot_id,'values':last_sent},indent=2,ensure_ascii=False),encoding='utf-8'); os.chmod(tmp,0o600); tmp.replace(UDP_LAST)
    log(f'UDP TX -> MS#{msno}:{port} {prefix}.{target}={value} [Eventstream AID {aid} {source}]')
    return True

def handle_event(cid, raw):
    EVENT_VALUES[cid]=raw
    meta=characteristic_index().get(str(cid),{})
    name=str(meta.get('name','')).strip().lower()
    try: aid=int(meta.get('aid',str(cid).split('.')[0]))
    except Exception: return
    if name in ('position.current','position.target','position.state'):
        observe_manual_learning(aid,cid,name,raw)
    if name in ('position.current','position.state'):
        observe_hap_movement(DATA,aid,name,raw)
    if not name.startswith('position.'):
        key=resolved_local_key(cid,name,aid)
        if key:
            value=normalize_local_value(name,raw)
            save_local_value(key,value,cid,name,aid)
            send_generic_udp(key,value,cid,name)
        return
    if name=='position.target':
        # Target position is the requested destination, never the measured
        # position; KIG may report this well before/after movement.
        if str(raw).lower() not in ('null','none',''):
            learn_mapping(aid,raw)
        return
    if name=='position.current':
        current=normalize_local_value(name,raw)
    elif name=='position.state':
        # A state event alone has no numerical position. Re-use a previously
        # observed measured position, not the requested target.
        if str(raw) not in ('2','2.0'): return
        byname={str(c.get('name','')).lower():c.get('id') for c in characteristic_index().values()
                if str(c.get('aid',''))==str(aid)}
        current_id=byname.get('position.current')
        if not current_id or current_id not in EVENT_VALUES: return
        current=normalize_local_value('position.current',EVENT_VALUES[current_id])
    else: return
    try:
        number=float(current)
        if not 0 <= number <= 100: return
    except (ValueError,TypeError): return
    key=mapped_position_key(aid)
    if not key:
        log(f'POSITION UNMAPPED -> AID {aid} current={current}')
        return
    save_local_value(key,current,cid,'position.current',aid)
    send_position_udp_for_aid(aid,current,'current' if name=='position.current' else 'current-final')

def run_once(ids):
    """Receive JSON lines produced by the pinned aiohomekit backend.

    The child can run for days. Never put its stderr on an unread PIPE:
    a full OS pipe would deadlock the child and silently stop events.
    """
    global CHILD
    venv_python=DATA/'hap_venv/bin/python'
    if not venv_python.exists():
        raise RuntimeError('aiohomekit-Umgebung fehlt; dependencies_aio.log prüfen')
    cmd=[str(venv_python),'-u',str(Path(__file__).resolve().parent/'aio_hap.py'),'events','--ids']+ids
    log('SUBSCRIBE -> '+', '.join(ids))
    save(running=True,state='subscribing',characteristics=len(ids),error='')
    subscribed=False
    with tempfile.TemporaryFile(mode='w+t',encoding='utf-8') as stderr_file:
        CHILD=subprocess.Popen(cmd,stdout=subprocess.PIPE,stderr=stderr_file,text=True,bufsize=1)
        try:
            assert CHILD.stdout is not None
            for line in CHILD.stdout:
                if STOP: break
                line=line.strip()
                if not line: continue
                try: msg=json.loads(line)
                except json.JSONDecodeError:
                    log('HAP non-JSON response')
                    continue
                if 'id' in msg and 'value' in msg:
                    cid=msg['id']; value=msg['value']
                    raw=json.dumps(value,ensure_ascii=False) if isinstance(value,(list,dict)) else str(value)
                    log('RECEIVE '+cid+' = '+raw)
                    save(running=True,state='connected' if subscribed else 'subscribing',last_event_at=int(time.time()),last_characteristic=cid,last_value=raw)
                    try: handle_event(cid,raw)
                    except Exception as exc: log('UDP FEHLER -> '+str(exc))
                elif msg.get('status')=='subscribed':
                    if int(msg.get('count',0)) <= 0:
                        raise RuntimeError('HAP meldet kein bestätigtes Event-Abonnement')
                    subscribed=True
                    save(running=True,state='connected',last_connected_at=int(time.time()))
                elif msg.get('error'):
                    raise RuntimeError('HAP: '+str(msg['error'])[:500])
                else:
                    log('HAP INFO -> '+str(msg)[:300])
            if STOP and CHILD.poll() is None:
                try: CHILD.terminate(); CHILD.wait(timeout=5)
                except Exception:
                    try: CHILD.kill()
                    except Exception: pass
            rc=CHILD.wait()
            if rc!=0:
                stderr_file.flush()
                stderr_file.seek(0)
                err=stderr_file.read()[-750:]
                if err: log('HAP BACKEND FEHLER -> '+err.replace('\n',' '))
            return rc
        finally:
            if CHILD is not None:
                if CHILD.poll() is None:
                    try: CHILD.terminate(); CHILD.wait(timeout=5)
                    except Exception:
                        try: CHILD.kill(); CHILD.wait(timeout=5)
                        except Exception: pass
                CHILD=None


def main():
    PID.parent.mkdir(parents=True,exist_ok=True); PID.write_text(str(os.getpid()))
    try:
        ids=load_ids()
        if not ids: raise RuntimeError('Keine eventfähigen Characteristics gefunden. Zuerst Event-Characteristics lesen.')
        prepare_local_mappings()
        initialize_actor_mapping()
        log('LISTENER START -> '+str(len(ids))+' Characteristics werden abonniert'); save(running=True,started_at=int(time.time()),characteristics=len(ids),mode='local-first',state='starting',error='')
        attempt=0
        while not STOP:
            attempt+=1
            try:
                rc=run_once(ids)
                if STOP: break
                msg='HomeKit Eventprozess beendet, Code '+str(rc)
            except Exception as e: msg=str(e)
            backoff=min(300,5*(2**min(attempt-1,6)))
            log('RECONNECT -> '+msg+'; neuer Versuch in '+str(backoff)+' s'); save(running=True,state='reconnecting',error=msg,error_at=int(time.time()),reconnect_attempt=attempt)
            for _ in range(backoff):
                if STOP: break
                time.sleep(1)
        save(running=False,state='stopped',stopped_at=int(time.time()))
        log('LISTENER STOP')
    except Exception as e:
        log('FEHLER: '+str(e)); save(running=False,state='error',error=str(e),error_at=int(time.time()))
    finally:
        try: PID.unlink()
        except: pass
if __name__=='__main__': main()
