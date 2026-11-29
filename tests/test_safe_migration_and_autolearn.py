"""No network/hardware: safe automatic v1.5.0 migration, identity, and motion evidence.

Run python3 tests/test_safe_migration_and_autolearn.py
"""
import importlib
import json
import os
from pathlib import Path
import sys
import tempfile

ROOT=Path(__file__).resolve().parents[1]
sys.path.insert(0,str(ROOT/'bin'))

with tempfile.TemporaryDirectory() as tmp:
    cfg=Path(tmp)/'config'; data=Path(tmp)/'data'; logs=Path(tmp)/'log'
    for path in (cfg,data,logs): path.mkdir()
    os.environ.update({'LBPCONFIGDIR':str(cfg),'LBPDATADIR':str(data),'LBPLOGDIR':str(logs)})
    from hap_mapping import (atomic_json,auto_map,cloud_actors,hap_targets,valid_mapping,
        pairing_fingerprint,observe_hap_movement,correlate_cloud_positions,load)
    (data/'hap_venv/bin').mkdir(parents=True)
    (data/'hap_venv/bin/python').write_text('test interpreter placeholder')
    migration=importlib.import_module('hap_migration_worker')
    creds={'Connection':'IP','AccessoryPairingID':'AA:BB:CC:DD:EE:FF',
           'iOSPairingId':'old-controller','iOSDeviceLTSK':'x'*128,
           'iOSDeviceLTPK':'y'*64,'AccessoryLTPK':'z'*64,'AccessoryIP':'192.0.2.5','AccessoryPort':5001}
    legacy={'velux_events':creds}
    (cfg/'homekit_pairing.json').write_text(json.dumps(legacy));(cfg/'homekit_pairing.json').chmod(0o600)
    actors=[{'name':'Treppenhaus','udp_key':'treppenhaus','id':'cloud-01','role':'Aktor',
             'home_id':'house1','room_name':'Gang'},
            {'name':'Bad','udp_key':'bad','id':'cloud-02','role':'Aktor',
             'home_id':'house1','room_name':'Bad'}]
    state={'devices':actors,'values':{'module.treppenhaus.position':0,'module.bad.position':0}}
    atomic_json(data/'state.json',state)
    oldmap={'2':{'device_key':'treppenhaus','position_key':'module.treppenhaus.position',
                 'method':'command_event_correlation'},
            '999':{'device_key':'bad','position_key':'module.bad.position','method':'command_event_correlation'}}
    atomic_json(data/'hap_device_mapping.json',oldmap)
    import aio_bridge
    from aio_bridge import command as actual_command
    def characteristics(aid,base):
        return [{'iid':base,'type':'0000006D-0000-1000-8000-0026BB765291','perms':['pr','ev'],'value':0},
                {'iid':base+1,'type':'0000007C-0000-1000-8000-0026BB765291','perms':['pr','pw','ev'],'value':0},
                {'iid':base+2,'type':'00000072-0000-1000-8000-0026BB765291','perms':['pr','ev'],'value':2}]
    raw=[{'aid':2,'services':[{'characteristics':characteristics(2,10)}]},
         {'aid':3,'services':[{'characteristics':characteristics(3,20)}]}]
    def failed_command(action,timeout=None):
        raise RuntimeError('Simulated gateway offline')
    migration.command=failed_command
    migration.run()
    assert not (cfg/'homekit_aio_pairing.json').exists()
    assert (cfg/'homekit_pairing.json').is_file()
    assert load(data/'hap_migration_status.json',{})['state']=='retry_pending'
    print('PASS failed gateway verification does not alter old HomeKit credentials')
    def success_command(action,timeout=None):
        if action=='migrate':
            (cfg/'homekit_aio_pairing.json').write_text(json.dumps(legacy))
            (cfg/'homekit_aio_pairing.json').chmod(0o600)
            return {'verified':True,'migrated':True,'accessories':len(raw)}
        if action=='accessories': return raw
        raise AssertionError(action)
    migration.command=success_command
    st=load(data/'hap_migration_status.json',{});st['last_attempt_at']=0
    atomic_json(data/'hap_migration_status.json',st)
    migration.run()
    result=load(data/'hap_migration_status.json',{})
    assert result['state']=='verified',result
    assert result['mapped']==1 and result['previous_mappings']==2,result
    newmap=load(data/'hap_device_mapping.json',{})
    assert newmap['2']['cloud_id']=='cloud-01'
    assert newmap['2']['pair_fingerprint']==pairing_fingerprint()
    assert '999' not in newmap
    assert load(data/'hap_device_mapping_before_migration.json',{})==oldmap
    assert load(data/'hap_device_mapping_unverified.json',{})['999']['device_key']=='bad'
    assert (cfg/'homekit_pairing.json').read_text()==json.dumps(legacy)
    migration.run()
    assert load(data/'hap_device_mapping.json',{})==newmap
    print('PASS authenticated old pairing retained, mapping re-bound only to verified AID, idempotent')
    # Existing independent new pairing with leftover legacy must not be replaced.
    (cfg/'homekit_aio_pairing.json').write_text(json.dumps({'velux_events':{**creds,'iOSPairingId':'different'}}))
    migration.run()
    assert 'different' in (cfg/'homekit_aio_pairing.json').read_text()
    print('PASS existing independent aiohomekit pairing protected from legacy')
    # 5-cover scenario: one unique semantic name and serial; generic labels remain unmapped.
    (cfg/'homekit_aio_pairing.json').write_text(json.dumps(legacy))
    from hap_mapping import normalized_name
    all_actors={f'blind{i}':{'device_key':f'blind{i}','cloud_id':f'cloud{i}',
            'position_key':f'module.blind{i}.position','home_id':'h1',
            'label':('Rollladen Treppenhaus' if i==1 else f'Raum {i}'),'room':f'Raum {i}'} for i in range(1,6)}
    targets={str(i):{'aid':i,'iid':i+10} for i in range(2,7)}
    names=[{'aid':2,'name':'name','value':'Rollladen Treppenhaus'},
           {'aid':3,'name':'name','value':'Window Covering'},
           {'aid':4,'name':'name','value':'Window Covering'},
           {'aid':5,'name':'name','value':'Window Covering'},
           {'aid':6,'name':'name','value':'Window Covering'}]
    mapped=auto_map({},all_actors,targets,names)
    assert list(mapped)==['2'],mapped
    print('PASS exact semantic name matched; four generic ambiguous rollers remain unmapped')
    # Auto-link after TWO distinct, UNIQUE correlated physical movements.
    state2={'devices':actors,'values':{'module.treppenhaus.position':0,'module.bad.position':0}}
    atomic_json(data/'hap_device_mapping.json',{})
    atomic_json(data/'event_characteristics.json',[
        {'aid':2,'iid':11,'id':'2.11','name':'position.target','permissions':'pw'},
        {'aid':3,'iid':21,'id':'3.21','name':'position.target','permissions':'pw'}])
    # simulate the previous Cloud snapshot baseline
    assert correlate_cloud_positions(data,state2,now=1000)==0
    observe_hap_movement(data,2,'position.state',1,now=1005)
    observe_hap_movement(data,2,'position.current',50,now=1015)
    state2['values']['module.treppenhaus.position']=50
    assert correlate_cloud_positions(data,state2,now=1030)==0
    assert not load(data/'hap_device_mapping.json',{})
    evidence=load(data/'hap_mapping_evidence.json',{})
    assert evidence['treppenhaus']['count']==1
    observe_hap_movement(data,2,'position.state',1,now=1060)
    observe_hap_movement(data,2,'position.current',90,now=1070)
    state2['values']['module.treppenhaus.position']=90
    assert correlate_cloud_positions(data,state2,now=1080)==1
    mapping=load(data/'hap_device_mapping.json',{})
    assert mapping['2']['device_key']=='treppenhaus'
    assert mapping['2']['method']=='two_confirmed_passive_movements'
    assert not correlate_cloud_positions(data,state2,now=1100)
    print('PASS two distinct unambiguous movements learned, never from first event or static equality')
    # A conflicting manual assignment always prevails against later auto motion.
    atomic_json(data/'hap_device_mapping.json',{'2':{**mapping['2'],'device_key':'bad',
        'cloud_id':'cloud-02','position_key':'module.bad.position','method':'manual'}})
    old=load(data/'hap_device_mapping.json',{})
    observe_hap_movement(data,2,'position.state',0,now=1150)
    observe_hap_movement(data,2,'position.current',20,now=1160)
    state2['values']['module.treppenhaus.position']=20
    assert correlate_cloud_positions(data,state2,now=1170)==0
    assert load(data/'hap_device_mapping.json',{})==old
    print('PASS manually mapped accessory never overwritten')
print('ALL SAFE MIGRATION AND AUTO-LEARN TESTS PASSED')
