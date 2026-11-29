"""Replay complete / partial / recovered API responses, with real worker + mocked transport."""
import os, sys, time, tempfile, json, subprocess, copy
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import patch
ROOT=Path(__file__).resolve().parents[1]
sys.path.insert(0,str(ROOT/'bin'))
with tempfile.TemporaryDirectory() as td:
    root=Path(td)
    for d in ('config','data','log'): (root/d).mkdir()
    env=dict(LBPCONFIGDIR=str(root/'config'), LBPDATADIR=str(root/'data'), LBPLOGDIR=str(root/'log'), LBPTEMPLATEDIR=str(ROOT/'templates'))
    os.environ.update(env)
    import worker as w, velux_api as api
    cfg={'plugin_enabled':True,'udp_enabled':True,'heartbeat_enabled':True,'udp_send_mode':'changed','udp_auto_new':True,'udp_port':5009,'heartbeat_error_threshold':3,'eventstream':{'enabled':True},'poll_interval_minutes':5}
    w.save(w.CONFIG,cfg); w.save(w.TOKENS,{'access_token':'synthetic','expires_at':time.time()+3600})
    raw={'body':{'homes':[{'id':'h','name':'Test','rooms':[{'id':'r','name':'Bad'}],'modules':[{'id':'a','name':'Fenster','type':'NXY'},{'id':'b','name':'Sensor','type':'NXS'},{'id':'c','name':'Gateway','type':'NXG','reachable':True}]}]}}
    full={'body':{'home':{'rooms':[{'id':'r','temperature':20.6,'humidity':48,'co2':440,'lux':0,'air_quality':1,'algo_status':'auto'}],'modules':[{'id':'a','current_position':0,'mode':'algo_available','reachable':True},{'id':'b','battery_percent':81,'reachable':True},{'id':'c','reachable':True,'is_raining':False}]}}}
    partial={'body':{'home':{'rooms':[],'modules':[]}}}
    assert len(w.flatten(raw,{'h':partial})['values'])==1
    assert len(w.flatten(raw,{'h':full})['values'])>=10
    status=[full]; sent=[]; transport_bad=[False]
    def fake_send(args,**kw):
        assert args[-3:]==['1','5009','velux']
        if transport_bad[0]: return SimpleNamespace(returncode=1,stdout='',stderr='offline test')
        payload=json.loads(kw['input']); sent.append(payload)
        return SimpleNamespace(returncode=0,stdout=str(len(payload)),stderr='')
    def cycle():
        with patch.object(w.subprocess,'run',side_effect=fake_send): return w.main(force=True)
    def ui():
        result=subprocess.run([sys.executable,str(ROOT/'bin/webui.py')],env={**os.environ,'REQUEST_METHOD':'GET','QUERY_STRING':'page=status'},capture_output=True,text=True,timeout=20)
        assert result.returncode==0,result.stderr
        return result.stdout
    with patch.object(api,'homesdata',return_value=raw),patch.object(api,'homestatus',side_effect=lambda *_:status[0]):
        assert cycle()==0 and sent[-1]['heartbeat']==1
        before=w.STATE.read_bytes(); cache=w.UDP_LAST.read_bytes()
        w.save(w.DATA/'hap_device_mapping.json',{'2':{'device_key':'fenster'}})
        mapping=(w.DATA/'hap_device_mapping.json').read_bytes()
        # Simulate the scheduler's prior success timestamp. Failed worker runs must not alter it.
        marker=w.DATA/'scheduler_last_success.timestamp'; marker.write_text('123456\n')
        status[0]=partial
        for count,value in enumerate([1,1,0,0],1):
            assert cycle()==3
            assert sent[-1]=={'heartbeat':value},sent[-1]
            assert w.STATE.read_bytes()==before and w.UDP_LAST.read_bytes()==cache
            assert (w.DATA/'hap_device_mapping.json').read_bytes()==mapping and marker.read_text()=='123456\n'
            run=w.load(w.RUN,{})
            assert run['ok'] is False and run['api_ok'] is False and run['partial_data']
            assert run['heartbeat_error_count']==count and run['heartbeat_value']==value
        html=ui(); assert 'Cloud-Abruf unvollständig' in html and 'Heartbeat (Sollwert): 0' in html and 'Fenster' in html
        # Even a failed UDP send leaves the last good state and cache intact.
        transport_bad[0]=True; assert cycle()==3
        assert w.STATE.read_bytes()==before and w.UDP_LAST.read_bytes()==cache
        assert w.load(w.RUN,{})['udp_error']=='LoxBerry UDP: offline test'
        transport_bad[0]=False
        # Recovery must send heartbeat 1 and only genuinely changed values.
        status[0]=full; assert cycle()==0 and sent[-1]=={'heartbeat':1},sent[-1]
        assert w.load(w.HEARTBEAT_STATE,{})['consecutive_transient_errors']==0
        assert 'Cloud-Abruf unvollständig' not in ui()
        # A custom threshold, disabled heartbeat and disabled UDP remain honored.
        cfg['heartbeat_error_threshold']=1; w.save(w.CONFIG,cfg); status[0]=partial
        assert cycle()==3 and sent[-1]=={'heartbeat':0}
        n=len(sent); cfg['heartbeat_enabled']=False; w.save(w.CONFIG,cfg)
        assert cycle()==3 and len(sent)==n
        cfg.update(heartbeat_enabled=True,udp_enabled=False); w.save(w.CONFIG,cfg)
        assert cycle()==3 and len(sent)==n
        # no cloud rejection may accidentally publish stale positions or advance success marker
        assert marker.read_text()=='123456\n'
        logs=(w.LOG/'veluxactive.log').read_text(); assert 'VELUX CLOUD SCHUTZ:' in logs and 'KIG300 SCHUTZ:' not in logs
    assert w.is_transient_cloud_error(TimeoutError('timeout'))
    assert not w.is_transient_cloud_error(RuntimeError('invalid credentials'))
print('PASS: incomplete Cloud -> HB 1/1/0/0, recovery 1; no stale values, cache/state/mapping retained, UDP error/disabled/threshold and UI covered')
