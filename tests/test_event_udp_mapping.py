"""Regression for live HAP position -> configured Loxone UDP without hardware."""
import json
import os
from pathlib import Path
import subprocess
import sys
import tempfile
import time
from types import SimpleNamespace

ROOT=Path(__file__).resolve().parents[1]
sys.path.insert(0,str(ROOT/'bin'))
with tempfile.TemporaryDirectory() as temp:
    data=Path(temp)/'data';cfg=Path(temp)/'cfg';log=Path(temp)/'log'
    for d in (data,cfg,log):d.mkdir()
    os.environ.update({'LBPCONFIGDIR':str(cfg),'LBPDATADIR':str(data),'LBPLOGDIR':str(log)})
    import event_listener as ev
    state={'devices':[{'udp_key':'treppenhaus','role':'Aktor','id':'cloud-id','home_id':'h', 'name':'Treppenhaus'},
                       {'udp_key':'garten','role':'Aktor','id':'cloud-2','home_id':'h','name':'Garten'}],
           'values':{'module.treppenhaus.position':0,'module.garten.position':0}}
    (data/'state.json').write_text(json.dumps(state))
    chars=[{'id':'2.12','aid':2,'iid':12,'name':'position.current','permissions':'pr, ev'},
           {'id':'2.14','aid':2,'iid':14,'name':'position.target','permissions':'pw, ev'},
           {'id':'3.12','aid':3,'iid':12,'name':'position.current','permissions':'pr, ev'},
           {'id':'3.14','aid':3,'iid':14,'name':'position.target','permissions':'pw, ev'}]
    (data/'event_characteristics.json').write_text(json.dumps(chars))
    (data/'hap_device_mapping.json').write_text(json.dumps({'2':{'device_key':'treppenhaus',
         'position_key':'module.treppenhaus.position','cloud_id':'cloud-id','home_id':'h','method':'manual'},
         '3':{'device_key':'garten','position_key':'module.garten.position','cloud_id':'cloud-2','home_id':'h','method':'manual'}}))
    config={'udp_enabled':True,'miniserver_no':1,'udp_port':5009,'udp_prefix':'velux',
            'udp_send_mode':'changed','udp_auto_new':False,
            'udp_messages':{'module.treppenhaus.position':{'enabled':True,'name':'module.treppenhaus.position'},
                            'module.garten.position':{'enabled':False,'name':'module.garten.position'}}}
    (cfg/'config.json').write_text(json.dumps(config))
    calls=[]
    old_run=ev.subprocess.run
    def fake_run(args,**kwargs):
        calls.append((args,kwargs))
        return SimpleNamespace(returncode=0,stdout='1',stderr='')
    ev.subprocess.run=fake_run
    try:
        ev.handle_event('2.12','48')
        assert len(calls)==1, calls
        args,kw=calls[0]
        assert args[-3:]==['1','5009','velux']
        assert json.loads(kw['input'])=={'module.treppenhaus.position':48}
        assert ev.load_json(ev.LOCAL,{})['values']['module.treppenhaus.position']['value']==48
        ev.handle_event('2.12','48')
        assert len(calls)==1, 'changed-only mode should suppress duplicate HAP position'
        ev.handle_event('3.12','50')
        assert len(calls)==1, 'disabled value must not be sent'
        ev.handle_event('2.14','88')
        assert len(calls)==1, 'target position must not be sent as measured position'
        ev.handle_event('2.12','65')
        assert len(calls)==2 and json.loads(calls[-1][1]['input'])=={'module.treppenhaus.position':65}
    finally:
        ev.subprocess.run=old_run
print('PASS: HAP measured current-position -> configured UDP value and selected Miniserver port')
print('PASS: target is not measured current-position, changed-only and disabled values respected')
