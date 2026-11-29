#!/usr/bin/env python3
"""Safe, update-persistent HAP accessory -> VELUX Cloud actuator mapping.

Cloud identifiers/keys and HAP accessory IDs are never inferred from list order.
The same file is consumed by event_listener, Web UI and direct controller.
"""
import json
import hashlib
import os
import re
import unicodedata
import tempfile
import time
from pathlib import Path


def load(path, default):
    try:
        return json.loads(Path(path).read_text(encoding='utf-8'))
    except (OSError, ValueError):
        return default


def atomic_json(path, obj):
    path=Path(path)
    path.parent.mkdir(parents=True, exist_ok=True)
    fd,tmp=tempfile.mkstemp(prefix='.hap-map-',dir=path.parent)
    try:
        with os.fdopen(fd,'w',encoding='utf-8') as f:
            os.fchmod(f.fileno(),0o600)
            json.dump(obj,f,indent=2,ensure_ascii=False)
            f.flush(); os.fsync(f.fileno())
        os.replace(tmp,path)
    finally:
        if os.path.exists(tmp): os.unlink(tmp)


def pairing_fingerprint():
    """Non-secret pairing epoch ID; invalidates actuator maps after HAP reset.

    Derived from gateway public ID and controller pairing ID, never private keys.
    """
    cfg=Path(os.environ.get('LBPCONFIGDIR','/opt/loxberry/config/plugins/veluxactive'))
    data=load(cfg/'homekit_aio_pairing.json',{})
    entry=data.get('velux_events') if isinstance(data,dict) else None
    if not isinstance(entry,dict): return ''
    gateway=str(entry.get('AccessoryPairingID',''))
    controller=str(entry.get('iOSPairingId',''))
    if not gateway or not controller: return ''
    return hashlib.sha256((gateway+'\0'+controller).encode('utf-8')).hexdigest()[:24]


def cloud_actors(state):
    values=state.get('values',{}) if isinstance(state.get('values'),dict) else {}
    result={}
    for dev in state.get('devices',[]):
        if not isinstance(dev,dict) or dev.get('role') != 'Aktor': continue
        key=str(dev.get('udp_key',''))
        if not key or key in result: continue
        position_key=f'module.{key}.position'
        # No fuzzy substring matching: a value must match the stable UDP key.
        if position_key not in values: continue
        result[key]={'device_key':key,'cloud_id':str(dev.get('id','')),
                     'home_id':str(dev.get('home_id','')),
                     'label':str(dev.get('name') or key),
                     'room':str(dev.get('room_name') or ''),
                     'position_key':position_key}
    return result


def hap_targets(chars):
    result={}
    for c in chars if isinstance(chars,list) else []:
        if not isinstance(c,dict) or str(c.get('name','')).lower() != 'position.target': continue
        perms=c.get('permissions',[])
        if isinstance(perms,str): perms=perms.split(',')
        if 'pw' not in [str(x).strip().lower() for x in perms]: continue
        try:
            aid=int(c.get('aid',0)); iid=int(c.get('iid',0))
        except (ValueError,TypeError): continue
        if aid>0 and iid>0: result[str(aid)]={'aid':aid,'iid':iid}
    return result


def label_for_aid(aid, metadata):
    for e in metadata if isinstance(metadata,list) else []:
        if not isinstance(e,dict): continue
        if str(e.get('aid')) == str(aid) and e.get('name')=='name' and e.get('value'):
            return str(e['value'])
    return f'HAP Accessory {aid}'


def valid_mapping(mapping,actors,targets):
    """Filter invalid/stale mappings without mutating persistent source."""
    result={}; used=set()
    current_pair=pairing_fingerprint()
    for aid,e in mapping.items() if isinstance(mapping,dict) else []:
        if str(aid) not in targets or not isinstance(e,dict): continue
        saved_pair=str(e.get('pair_fingerprint',''))
        # A reset or re-pair can reuse AIDs for other window coverings.
        # Fail closed for old unbound maps when current pairing is available.
        if current_pair and saved_pair!=current_pair: continue
        if saved_pair and not current_pair: continue
        key=str(e.get('device_key',''))
        if key not in actors or key in used: continue
        actor=actors[key]
        # Legacy mappings may have no cloud_id; when present it must still match.
        if e.get('cloud_id') and str(e.get('cloud_id'))!=actor['cloud_id']: continue
        if str(e.get('position_key','')) != actor['position_key']: continue
        result[str(aid)]=dict(e); used.add(key)
    return result


def normalized_name(value):
    normalized=unicodedata.normalize('NFKD',str(value).casefold())
    return re.sub(r'[^a-z0-9]+','', ''.join(x for x in normalized if not unicodedata.combining(x)))


def _accessory_identifiers(aid,metadata):
    """HomeKit accessory identity is collected from all service characteristics.

    Different HAP bridges attach the friendly name to the accessory-information
    service or to a window-covering service. Do not use the first name blindly.
    """
    names=set();serials=set()
    for entry in metadata if isinstance(metadata,list) else []:
        if not isinstance(entry,dict) or str(entry.get('aid'))!=str(aid): continue
        value=normalized_name(entry.get('value',''))
        if not value: continue
        if str(entry.get('name','')).lower()=='name': names.add(value)
        elif str(entry.get('name','')).lower()=='serial-number': serials.add(value)
    return names,serials


def auto_map(mapping,actors,targets,metadata=None):
    """Conservative name/serial mapping with unique cross-device identities.

    A match is accepted only if a uniquely named accessory matches precisely
    one Cloud device; generic names, duplicated names, and order are ignored.
    """
    existing=valid_mapping(mapping,actors,targets)
    used={e['device_key'] for e in existing.values()}
    remaining={k:v for k,v in actors.items() if k not in used}
    free={aid:t for aid,t in targets.items() if aid not in existing}
    signatures={aid:_accessory_identifiers(aid,metadata) for aid in free}
    generic={'velux','window','windowcovering','rollladen','rollo','shutter',
             'cover','shade','homekit','accessory','fenster','dachfenster',
             'kig300','kix300','nxg','nxo','motor','blind'}
    proposals={}
    for key,actor in remaining.items():
        name=normalized_name(actor['label'])
        room=normalized_name(actor.get('room',''))
        cloud_id=normalized_name(actor.get('cloud_id',''))
        aliases={name,name+room,room+name} - {''}
        # Avoid mapping generic window types or very short identifiers.
        aliases={x for x in aliases if len(x)>=5 and x not in generic}
        matching=[]
        for aid,(names,serials) in signatures.items():
            exact_serial=bool(cloud_id and len(cloud_id)>=8 and cloud_id in serials)
            exact_name=bool(aliases & names)
            if exact_serial or exact_name: matching.append((aid,'exact_serial' if exact_serial else 'unique_name'))
        if len(matching)!=1: continue
        aid,method=matching[0]
        # One-to-one matching across BOTH Cloud and HAP side.
        rivals=[]
        for other_key,other_actor in remaining.items():
            if other_key==key: continue
            other_name=normalized_name(other_actor['label']); other_room=normalized_name(other_actor.get('room',''))
            other_aliases={other_name,other_name+other_room,other_room+other_name}
            if other_aliases & signatures[aid][0] or (
                len(normalized_name(other_actor.get('cloud_id','')))>=8 and
                normalized_name(other_actor.get('cloud_id','')) in signatures[aid][1]):
                rivals.append(other_key)
        if not rivals: proposals[aid]=(key,method)
    if len({v[0] for v in proposals.values()})!=len(proposals): proposals={}
    for aid,(key,method) in proposals.items():
        actor=actors[key]
        existing[aid]={**{k:actor[k] for k in ('device_key','position_key','cloud_id','home_id')},
                       'method':method,'learned_at':int(time.time()),'pair_fingerprint':pairing_fingerprint()}
        remaining.pop(key,None);free.pop(aid,None)
    if len(remaining)==1 and len(free)==1:
        aid=next(iter(free));key=next(iter(remaining));actor=actors[key]
        existing[aid]={**{k:actor[k] for k in ('device_key','position_key','cloud_id','home_id')},
                       'method':'unique_single_actuator','learned_at':int(time.time()),'pair_fingerprint':pairing_fingerprint()}
    return existing


def observe_hap_movement(data_dir,aid,characteristic,value,now=None):
    """Record only measured motion; initial subscription snapshots are not movement."""
    now=float(now if now is not None else time.time())
    path=Path(data_dir)/'hap_motion_observations.json'
    observations=load(path,{})
    if not isinstance(observations,dict): observations={}
    entry=observations.get(str(aid),{})
    if not isinstance(entry,dict): entry={}
    if characteristic=='position.state':
        if str(value) in ('0','1','0.0','1.0'):
            entry['moving_at']=now
    elif characteristic=='position.current':
        try:
            measured=float(value)
            if not 0<=measured<=100: return
        except (ValueError,TypeError): return
        previous=entry.get('current')
        changed=previous is not None and abs(measured-float(previous))>=3
        recently_moving=0<=now-float(entry.get('moving_at',0))<=180
        entry['current']=measured
        if changed or recently_moving:
            entry['moved_at']=now
            entry['moved_to']=measured
    else: return
    observations[str(aid)]=entry
    atomic_json(path,observations)


def correlate_cloud_positions(data_dir,cloud_state,now=None):
    """Passive, zero-command auto-learning from TWO unique observed motions.

    Compare only successive raw Cloud snapshots against measured HAP movements.
    Neither a lone matching static value nor a single event is sufficient.
    Existing valid/manual mappings are never overwritten.
    """
    now=float(now if now is not None else time.time())
    data_dir=Path(data_dir)
    snapshot=data_dir/'hap_last_cloud_positions.json'
    last=load(snapshot,{})
    actors=cloud_actors(cloud_state)
    raw_positions={key:cloud_state.get('values',{}).get(actor['position_key']) for key,actor in actors.items()}
    fresh={}
    for key,raw_value in raw_positions.items():
        if isinstance(raw_value,bool): continue
        try:
            position=float(raw_value)
            if 0<=position<=100: fresh[key]=position
        except (TypeError,ValueError): continue
    atomic_json(snapshot,{'at':now,'values':fresh})
    if not isinstance(last,dict) or not isinstance(last.get('values'),dict): return 0
    changed=[]
    for key,val in fresh.items():
        try:
            prev=float(last['values'][key])
            if abs(val-prev)>=5: changed.append((key,val))
        except (ValueError,TypeError,KeyError): continue
    # Ambiguous/multiple cloud changes never create automatic assignments.
    if len(changed)!=1: return 0
    key,target=changed[0]
    motion=load(data_dir/'hap_motion_observations.json',{})
    candidates=[]
    for aid,entry in motion.items() if isinstance(motion,dict) else []:
        if not isinstance(entry,dict): continue
        try:
            moved_at=float(entry.get('moved_at',0))
            if (0<=now-moved_at<=240 and moved_at>=float(last.get('at',0))
                    and abs(float(entry['moved_to'])-target)<=1):
                candidates.append((str(aid),moved_at))
        except (ValueError,TypeError,KeyError): pass
    if len(candidates)!=1: return 0
    aid,moved_at=candidates[0]
    targets=hap_targets(load(data_dir/'event_characteristics.json',[]))
    if aid not in targets or key not in actors: return 0
    mapping_path=data_dir/'hap_device_mapping.json'
    current=valid_mapping(load(mapping_path,{}),actors,targets)
    if aid in current or key in {v['device_key'] for v in current.values()}: return 0
    evidence_path=data_dir/'hap_mapping_evidence.json'
    evidence=load(evidence_path,{})
    if not isinstance(evidence,dict): evidence={}
    previous=evidence.get(key,{})
    if (not isinstance(previous,dict) or previous.get('aid')!=aid
            or previous.get('pair_fingerprint')!=pairing_fingerprint()
            or float(previous.get('last_event',0))>=moved_at):
        previous={'aid':aid,'count':0,'last_event':0,'last_position':None,
                  'pair_fingerprint':pairing_fingerprint()}
    if previous.get('last_position') is not None and abs(float(previous['last_position'])-target)<5:
        return 0
    previous['count']+=1
    previous['last_event']=moved_at
    previous['last_position']=target
    evidence[key]=previous
    atomic_json(evidence_path,evidence)
    if previous['count']<2: return 0
    # Re-read immediately before atomic commit; never replace a manual selection.
    persisted=load(mapping_path,{})
    checked=valid_mapping(persisted,actors,targets)
    if aid in checked or key in {v['device_key'] for v in checked.values()}: return 0
    actor=actors[key]
    if not actor['cloud_id'] or not actor['home_id'] or not pairing_fingerprint(): return 0
    checked[aid]={**{k:actor[k] for k in ('device_key','position_key','cloud_id','home_id')},
                  'method':'two_confirmed_passive_movements','learned_at':int(now),
                  'pair_fingerprint':pairing_fingerprint()}
    persist_auto_mapping(mapping_path,persisted,checked)
    return 1

def persist_auto_mapping(path, previous, updated):
    """Never discard a previous mapping silently during automatic reconciliation."""
    path=Path(path)
    if previous==updated: return False
    if isinstance(previous,dict) and previous:
        backup=path.with_name('hap_device_mapping_previous.json')
        if not backup.exists():
            atomic_json(backup,previous)
    atomic_json(path,updated)
    return True


def save_manual(mapping_path, state, chars, assignments):
    """Full per-cloud-device selection; blank means deliberately unassigned.

    Preserve any other valid mapping, but never silently overwrite a conflict.
    """
    actors=cloud_actors(state); targets=hap_targets(chars)
    if set(assignments) != set(actors):
        raise ValueError('Geräteliste hat sich geändert. Seite aktualisieren und erneut zuordnen.')
    used=set(); new={}
    for key,aid in assignments.items():
        aid=str(aid).strip()
        if not aid: continue
        if aid not in targets:
            raise ValueError(f'HAP-Ziel für {key} nicht beschreibbar oder nicht vorhanden')
        if aid in used: raise ValueError('Ein HAP-Accessory darf nur einem VELUX-Gerät zugeordnet sein')
        used.add(aid)
        actor=actors[key]
        new[aid]={**{k:actor[k] for k in ('device_key','position_key','cloud_id','home_id')},
                  'method':'manual','learned_at':int(time.time()),'pair_fingerprint':pairing_fingerprint()}
    atomic_json(mapping_path,new)
    return new


def save_confirmed_candidate(mapping_path,state,chars,device_key,aid):
    actors=cloud_actors(state); targets=hap_targets(chars)
    if device_key not in actors or str(aid) not in targets:
        raise ValueError('Gerät oder HAP-Ziel existiert nicht mehr')
    current=valid_mapping(load(mapping_path,{}),actors,targets)
    # Explicit confirmation changes one cloud-device mapping; keep others.
    current={a:e for a,e in current.items() if a!=str(aid) and e.get('device_key')!=device_key}
    actor=actors[device_key]
    current[str(aid)]={**{k:actor[k] for k in ('device_key','position_key','cloud_id','home_id')},
                       'method':'movement_confirmed','learned_at':int(time.time()),'pair_fingerprint':pairing_fingerprint()}
    atomic_json(mapping_path,current)
    return current
