"""Simulated aiohomekit event subscription: ensure false successes are rejected."""
import contextlib
import io
import os
import json
import tempfile
from pathlib import Path
import sys
import importlib.util
import asyncio
import types
from types import SimpleNamespace

ROOT=Path(__file__).resolve().parents[1]
sys.path.insert(0,str(ROOT/'bin'))
CREDS={'Connection':'IP','AccessoryPairingID':'9f:06:6c:f4:fd:9c','iOSPairingId':'id',
       'iOSDeviceLTSK':'a'*128,'iOSDeviceLTPK':'b'*64,'AccessoryLTPK':'c'*64}

class FakeZeroconf:
    def __init__(self): self.zeroconf=self
    async def async_close(self): pass
class FakeBrowser:
    def __init__(self,*args,**kwargs): pass
    async def async_cancel(self): pass
class FakePairing:
    def __init__(self,mode):
        self.mode=mode
        self.supports_subscribe=mode!='unsupported'
        self.is_connected=mode!='disconnected'
    def dispatcher_connect(self,handler): self.callback=handler
    async def subscribe(self,characteristics):
        if self.mode=='unsupported': return None
        if self.mode=='disconnected': return {}
        if self.mode=='all-rejected': return {(1,2):{'status':-70409}}
        if self.mode=='partial-rejected': return {(1,2):{'status':-70409}}
        return {}
    async def list_accessories_and_characteristics(self): return []
class FakeController:
    mode='success'
    def __init__(self,async_zeroconf_instance): self.aliases={}
    async def __aenter__(self): return self
    async def __aexit__(self,*args): pass
    def load_data(self,filename): self.aliases={'velux_events':FakePairing(self.mode)}

pkg=types.ModuleType('aiohomekit');pkg.Controller=FakeController
zp=types.ModuleType('zeroconf');zap=types.ModuleType('zeroconf.asyncio');
zap.AsyncZeroconf=FakeZeroconf;zap.AsyncServiceBrowser=FakeBrowser;zp.asyncio=zap
zi=types.ModuleType('aiohomekit.zeroconf');zi.ZeroconfServiceListener=type('ZeroconfServiceListener', (), {})
sys.modules.update({'aiohomekit':pkg,'zeroconf':zp,'zeroconf.asyncio':zap,'aiohomekit.zeroconf':zi})

with tempfile.TemporaryDirectory() as tmp:
    os.environ['LBPCONFIGDIR']=tmp
    p=Path(tmp)/'homekit_aio_pairing.json';p.write_text(json.dumps({'velux_events':CREDS}));p.chmod(0o600)
    path=ROOT/'bin/aio_hap.py'
    spec=importlib.util.spec_from_file_location('aio_hap_subscription_test',path)
    mod=importlib.util.module_from_spec(spec);spec.loader.exec_module(mod)
    args=SimpleNamespace(ids=['1.2'])
    for mode in ('unsupported','disconnected','all-rejected'):
        FakeController.mode=mode
        output=io.StringIO()
        with contextlib.redirect_stdout(output):
            try:
                asyncio.run(mod.run('events',args))
            except RuntimeError: pass
            else: raise AssertionError(f'{mode}: should reject subscription')
        assert '"status": "subscribed"' not in output.getvalue(),mode
        print('PASS: no false connected state for '+mode)

    FakeController.mode='success'
    out=io.StringIO()
    async def stop_after_subscribe(_): raise KeyboardInterrupt
    old_sleep=mod.asyncio.sleep;mod.asyncio.sleep=stop_after_subscribe
    try:
        with contextlib.redirect_stdout(out):
            try: asyncio.run(mod.run('events',args))
            except KeyboardInterrupt: pass
        assert '"status": "subscribed"' in out.getvalue(),out.getvalue()
    finally: mod.asyncio.sleep=old_sleep
    print('PASS: connected and subscribed state emitted for valid event subscription')
