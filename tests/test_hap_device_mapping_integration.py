"""No hardware required: mapping, CGI, listener, local status, cloud fallback safety.

Run: python3 tests/test_hap_device_mapping_integration.py
"""
import json
import os
from pathlib import Path
import subprocess
import sys
import tempfile
import time
import urllib.parse

ROOT=Path(__file__).resolve().parents[1]
sys.path.insert(0,str(ROOT/'bin'))
from hap_mapping import (cloud_actors,hap_targets,auto_map,save_manual,
                         save_confirmed_candidate,valid_mapping,load)


def actor(name,key,cloud_id):
    return {'name':name,'udp_key':key,'id':cloud_id,'role':'Aktor','home_id':'h1',
            'room_name':'Test','current_position':0}


def char(aid,iid,name,perms):
    return {'aid':aid,'iid':iid,'id':f'{aid}.{iid}','name':name,'permissions':perms,'value':0}

state={'ok':True,'timestamp':int(time.time()),'devices':[
    actor('Treppenhaus','treppenhaus','cloud-1'),actor('Schlafzimmer','schlafzimmer','cloud-2')],
    'values':{'module.treppenhaus.position':0,'module.schlafzimmer.position':75},
    'value_meta':{'module.treppenhaus.position':{'label':'Treppenhaus – Position','source':'Cloud'},
                  'module.schlafzimmer.position':{'label':'Schlafzimmer – Position','source':'Cloud'}}}
chars=[char(2,11,'position.current','pr, ev'),char(2,12,'position.state','pr, ev'),
       char(2,13,'position.target','pw, ev'),
       char(3,21,'position.current','pr, ev'),char(3,22,'position.state','pr, ev'),
       char(3,23,'position.target','pw, ev'),
       char(4,24,'position.target','pr')]
actors=cloud_actors(state); targets=hap_targets(chars)
assert len(actors)==2 and len(targets)==2 and '4' not in targets
assert auto_map({},actors,targets,[])=={},'Multiple ambiguous HAP covers must not be guessed'

with tempfile.TemporaryDirectory() as temp:
    base=Path(temp); cfg=base/'config';data=base/'data';log=base/'log'
    cfg.mkdir();data.mkdir();log.mkdir()
    mapping_file=data/'hap_device_mapping.json'
    current=save_manual(mapping_file,state,chars,{'treppenhaus':'3','schlafzimmer':'2'})
    assert current['3']['device_key']=='treppenhaus'
    assert current['3']['method']=='manual'
    before=mapping_file.read_bytes()
    try: save_manual(mapping_file,state,chars,{'treppenhaus':'2','schlafzimmer':'2'})
    except ValueError: pass
    else: raise AssertionError('Duplicate HAP AIDs must be rejected')
    assert mapping_file.read_bytes()==before,'Invalid form must preserve mapping'
    assert auto_map(current,actors,targets,[])==current,'Manual mapping must take precedence'
    stale=json.loads(json.dumps(state));stale['devices'][0]['id']='changed-id'
    assert '3' not in valid_mapping(current,cloud_actors(stale),targets), 'Stale cloud ID must be invalidated'
    wrong=save_confirmed_candidate(mapping_file,state,chars,'treppenhaus','2')
    assert list(wrong)==['2'] and wrong['2']['device_key']=='treppenhaus'
    save_manual(mapping_file,state,chars,{'treppenhaus':'3','schlafzimmer':'2'})

    (data/'state.json').write_text(json.dumps(state))
    (data/'event_characteristics.json').write_text(json.dumps(chars))
    (data/'event_accessory_metadata.json').write_text(json.dumps([
        char(2,3,'name','pr')|{'value':'Accessory 2'},
        char(3,3,'name','pr')|{'value':'Accessory 3'}]))
    (cfg/'config.json').write_text(json.dumps({'plugin_enabled':True,'udp_enabled':False,
        'eventstream':{'enabled':True}, 'control':{}}))
    env={**os.environ,'LBPCONFIGDIR':str(cfg),'LBPDATADIR':str(data),
         'LBPLOGDIR':str(log),'LBPBINDIR':str(ROOT/'bin'),
         'LBPTEMPLATEDIR':str(ROOT/'templates'),
         'REQUEST_METHOD':'GET','QUERY_STRING':'page=hap'}
    r=subprocess.run([sys.executable,str(ROOT/'bin/webui.py')],env=env,capture_output=True,text=True,timeout=20)
    assert r.returncode==0,r.stderr
    assert 'HomeKit-Gerätezuordnung' in r.stdout
    assert 'value="hap_mapping_save"' in r.stdout
    assert 'value="hap_mapping_learn"' in r.stdout
    csrf=(cfg/'hap_ui_csrf_token').read_text().strip()
    post={'page':'hap','action':'hap_mapping_save','ui_csrf':csrf,'hap_actor_count':'2',
          'hap_device_0':'treppenhaus','hap_target_0':'2',
          'hap_device_1':'schlafzimmer','hap_target_1':'3'}
    payload=urllib.parse.urlencode(post)
    post_env={**env,'REQUEST_METHOD':'POST','CONTENT_LENGTH':str(len(payload)),'QUERY_STRING':''}
    r=subprocess.run([sys.executable,str(ROOT/'bin/webui.py')],env=post_env,input=payload,
                     capture_output=True,text=True,timeout=20)
    assert r.returncode==0,r.stderr
    assert 'Gerätezuordnung gespeichert' in r.stdout
    assert load(mapping_file,{})['2']['device_key']=='treppenhaus'

    # Simulate a KIG current-position event, without cloud refresh.
    os.environ.update({'LBPCONFIGDIR':str(cfg),'LBPDATADIR':str(data),'LBPLOGDIR':str(log)})
    import importlib
    listener=importlib.import_module('event_listener')
    listener.send_position_udp_for_aid=lambda *a,**kw: False
    listener.send_generic_udp=lambda *a,**kw: False
    listener.handle_event('2.11','42')
    local=load(data/'local_values.json',{})
    assert local['values']['module.treppenhaus.position']['value']==42
    listener.handle_event('2.13','99')
    assert load(data/'local_values.json',{})['values']['module.treppenhaus.position']['value']==42, \
        'HAP target must never be written as measured position'
    get=subprocess.run([sys.executable,str(ROOT/'bin/webui.py')],env={**env,'QUERY_STRING':'page=status'},
                       capture_output=True,text=True,timeout=20)
    assert get.returncode==0,get.stderr
    assert '42' in get.stdout, 'UI must show local value without cloud fetch'

    # User-triggered movement learns a candidate, but never creates a mapping itself.
    post={'page':'hap','action':'hap_mapping_learn','ui_csrf':csrf,'hap_map_device':'schlafzimmer'}
    payload=urllib.parse.urlencode(post)
    p_env={**env,'REQUEST_METHOD':'POST','CONTENT_LENGTH':str(len(payload)),'QUERY_STRING':''}
    r=subprocess.run([sys.executable,str(ROOT/'bin/webui.py')],env=p_env,input=payload,capture_output=True,text=True,timeout=20)
    assert 'Lernmodus aktiviert' in r.stdout
    previous=mapping_file.read_bytes()
    listener.handle_event('3.22','2')
    assert mapping_file.read_bytes()==previous, 'Movement must not write mapping without confirmation'
    assert load(data/'hap_manual_learning.json',{})['candidate_aids']==['3']
    post={'page':'hap','action':'hap_mapping_confirm','ui_csrf':csrf,'hap_map_aid':'3'}
    payload=urllib.parse.urlencode(post)
    p_env={**env,'REQUEST_METHOD':'POST','CONTENT_LENGTH':str(len(payload)),'QUERY_STRING':''}
    r=subprocess.run([sys.executable,str(ROOT/'bin/webui.py')],env=p_env,input=payload,capture_output=True,text=True,timeout=20)
    assert 'Bewegung bestätigt' in r.stdout,r.stdout[-1500:]
    assert load(mapping_file,{})['3']['device_key']=='schlafzimmer'
    assert not (data/'hap_manual_learning.json').exists()
    # Direct control must use the user-selected HAP accessory, not the first
    # accessory or a guessed list position. STOP stays Cloud-only.
    from hap_control_test import find_target
    assert find_target(3)==(3,23)
    import control_listener as cl
    import hap_control_test as hap_control
    actual=[]
    previous_write=hap_control.write_position
    previous_cloud=cl._execute_cloud_unlocked
    hap_control.write_position=lambda pos,aid=None: (actual.append((pos,aid)) or {'characteristic':f'{aid}.23'})
    cl._execute_cloud_unlocked=lambda *a,**k: (_ for _ in ()).throw(AssertionError('unexpected Cloud fallback'))
    try:
        result,_=cl.execute({},'schlafzimmer','position',30)
        assert 'Direkt (HAP)' in result and actual==[(30,3)]
        cl._execute_cloud_unlocked=lambda *a,**k: ('cloud-stop',{})
        result,_=cl.execute({},'schlafzimmer','stop',1)
        assert 'Cloud:' in result and actual==[(30,3)]
    finally:
        hap_control.write_position=previous_write
        cl._execute_cloud_unlocked=previous_cloud

    # Pairing and secrets left untouched.
    assert not (cfg/'homekit_aio_pairing.json').exists()
    # Mapping must be bound to the particular HAP controller pairing epoch:
    # after a gateway reset/re-pair, old AIDs must never control different covers.
    (cfg/'homekit_aio_pairing.json').write_text(json.dumps({'velux_events':{
        'AccessoryPairingID':'AA:BB:CC:DD:EE:FF','iOSPairingId':'controller-old'}}))
    fresh=save_manual(mapping_file,state,chars,{'treppenhaus':'2','schlafzimmer':'3'})
    assert all(e.get('pair_fingerprint') for e in fresh.values())
    assert len(valid_mapping(fresh,actors,targets))==2
    (cfg/'homekit_aio_pairing.json').write_text(json.dumps({'velux_events':{
        'AccessoryPairingID':'AA:BB:CC:DD:EE:FF','iOSPairingId':'controller-NEW'}}))
    assert not valid_mapping(fresh,actors,targets), 'Old pairing maps must be invalid after HAP re-pair'
    (cfg/'homekit_aio_pairing.json').unlink()
    # Re-save without active keys for isolated CSRF test below.
    save_manual(mapping_file,state,chars,{'treppenhaus':'2','schlafzimmer':'3'})

    # forged action must not alter persisted mapping
    saved=mapping_file.read_bytes()
    bad=urllib.parse.urlencode({'page':'hap','action':'hap_mapping_save','hap_actor_count':'2',
        'hap_device_0':'treppenhaus','hap_target_0':'2','hap_device_1':'schlafzimmer','hap_target_1':'3'})
    r=subprocess.run([sys.executable,str(ROOT/'bin/webui.py')],env={**env,'REQUEST_METHOD':'POST','CONTENT_LENGTH':str(len(bad)), 'QUERY_STRING':''},
                     input=bad,capture_output=True,text=True,timeout=20)
    assert 'Sicherheitsprüfung fehlgeschlagen' in r.stdout
    assert mapping_file.read_bytes()==saved

print('PASS: automatic matching stays conservative and preserves manual mapping')
print('PASS: duplicate/stale mappings rejected and persisted files unaffected')
print('PASS: CGI manual mapping and user-confirmed passive movement learning')
print('PASS: HAP current value is visible without Cloud fetch; target never impersonates current')
print('PASS: local direct command uses selected AID; STOP remains Cloud-only')
print('PASS: HAP reset/re-pair invalidates old mapping epoch')
print('PASS: CSRF, no unsolicited pairing/reset/key changes')
