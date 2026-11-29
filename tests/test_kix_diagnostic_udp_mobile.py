"""KIX300 QA: mDNS fallback must be read-only, and mobile UDP selection must be single-valued."""
import json, os, pathlib, subprocess, sys, tempfile, time, re
ROOT=pathlib.Path(__file__).resolve().parents[1]
BIN=ROOT/'bin'
sys.path.insert(0,str(BIN))

with tempfile.TemporaryDirectory() as temp:
    base=pathlib.Path(temp); config=base/'config'; data=base/'data'; logs=base/'logs'
    for folder in (config,data,logs): folder.mkdir()
    env={**os.environ,'LBPCONFIGDIR':str(config),'LBPDATADIR':str(data),'LBPLOGDIR':str(logs)}
    os.environ.update({k:env[k] for k in ('LBPCONFIGDIR','LBPDATADIR','LBPLOGDIR')})
    import event_setup, aio_bridge, worker
    original_discover=event_setup.discover
    original_command=aio_bridge.command
    original_connect=event_setup.socket.create_connection
    try:
        # Build a structurally complete preexisting pairing; verify it is never touched.
        cred={'AccessoryPairingID':'11:22:33:44:55:66','iOSPairingId':'ctrl',
              'iOSDeviceLTSK':'a'*128,'iOSDeviceLTPK':'b'*64,'AccessoryLTPK':'c'*64,
              'Connection':'IP','AccessoryPort':5001}
        pair=config/'homekit_aio_pairing.json';pair.write_text(json.dumps({'velux_events':cred}));pair.chmod(0o600)
        before=pair.read_bytes(); before_time=pair.stat().st_mtime_ns
        def missing_mdns(_host,timeout=30): raise RuntimeError('kein _hap._tcp per Multicast gefunden')
        event_setup.discover=missing_mdns
        calls=[]
        def fake_command(action,extra=None,timeout=75,stdin_text=None):
            calls.append(action)
            assert action=='accessories' # read-only: no pair/migrate/write
            return [{'aid':1},{'aid':2},{'aid':3}]
        aio_bridge.command=fake_command
        report=event_setup.diagnostic('192.0.2.10')
        assert not report['mdns_ok'] and report['authenticated'] and report['authenticated_accessories']==3,report
        assert report['pairing']['state']=='authenticated' and calls==['accessories'],report
        assert pair.read_bytes()==before and pair.stat().st_mtime_ns==before_time
        assert json.loads((data/'event_hap_diagnostic.json').read_text())==report
        print('PASS: mDNS failure + authenticated existing HAP pairing -> diagnostic warning, no reset/re-pair/key write')
        # A failed authenticated fallback is NOT reported as success.
        def auth_fail(*args,**kwargs): raise RuntimeError('test auth fail')
        aio_bridge.command=auth_fail
        report=event_setup.diagnostic('192.0.2.10')
        assert not report['authenticated'] and report['authentication_error']
        assert pair.read_bytes()==before and pair.stat().st_mtime_ns==before_time
        print('PASS: mDNS + HAP auth failure remains explicit and never changes pairing')
        class FakeConn:
            def __enter__(self): return self
            def __exit__(self,*args): return False
        event_setup.discover=lambda h,timeout=30: {'host':h,'port':5001,'device_id':'id','name':'VELUX KIX','status_flags':'0'}
        event_setup.socket.create_connection=lambda *a,**kw: FakeConn()
        report=event_setup.diagnostic('192.0.2.10')
        assert report['mdns_ok'] and report['tcp_reachable'] and report['pairing']['state']=='paired'
        print('PASS: mDNS success preserves original read-only TCP/sf diagnostics')
    finally:
        event_setup.discover=original_discover
        aio_bridge.command=original_command
        event_setup.socket.create_connection=original_connect

    assert worker.udp_value('module.dachfenster_bad.mode','manual')==0
    assert worker.udp_value('module.dachfenster_bad.mode','algo_available')==1
    assert worker.udp_value('module.dachfenster_bad.mode','algo_active')==2
    assert worker.udp_value('module.dachfenster_bad.mode','unknown_future')=='unknown_future'
    print('PASS: manual mode is 0, automation modes and future modes preserved')

    state={'values':{'module.dachfenster_bad.mode':'manual','room.bad.co2':401},
           'value_meta':{'module.dachfenster_bad.mode':{'label':'Modus'},'room.bad.co2':{'label':'CO2','unit':'ppm'}},
           'devices':[], 'homes':[]}
    (data/'state.json').write_text(json.dumps(state))
    (config/'config.json').write_text(json.dumps({'udp_enabled':True,'udp_prefix':'velux', 'udp_port':5009,'udp_auto_new':True,'udp_messages':{'module.dachfenster_bad.mode':{'enabled':True,'name':'module.dachfenster_bad.mode'}}}))
    p=subprocess.run(['perl',str(ROOT/'webfrontend/htmlauth/index.cgi')],capture_output=True,text=True,timeout=25,
        env={**env,'PERL5LIB':str(ROOT/'tests/perlstub'),'TEST_CFG':str(config),'TEST_DATA':str(data),'TEST_LOG':str(logs),'TEST_BIN':str(BIN),'TEST_TEMPLATES':str(ROOT/'templates'),'REQUEST_METHOD':'GET','QUERY_STRING':'page=udp'})
    assert p.returncode==0,p.stderr
    output=p.stdout
    assert output.count('class="udp-checkbox" data-role="none"')==2,output[-2500:]
    assert 'class="udp-check" data-role="none"' in output
    assert 'grid-row:4!important' in output and 'td:nth-child(5)' in output
    assert 'content:attr(data-label)!important' in output
    assert 'Aktuell' in output and 'Quelle' in output and 'UDP Message' in output
    assert re.search(r'data-label="Aktuell">0\s',output),output[-4500:]
    assert 'name="udp_en_0" checked' in output
    print('PASS: mobile UDP grid contains all five fields, one native checkbox per value, numeric mode display')
print('ALL KIX MOBILE/DIAGNOSTIC QA TESTS PASSED')
