"""Regression: aiohomekit controller registration, HAP setup, and key persistence.

Simulate the real 4.0.1 discovery semantics: finishing pairing registers on the
transport, not on the aggregate controller. An unregistered aggregate writes
an empty JSON object. This test catches the previously missed failure.

No hardware, external Python packages, or live network traffic needed.
"""
import asyncio
import importlib.util
import json
import os
from pathlib import Path
import stat
import sys
import tempfile
import types
from types import SimpleNamespace
from unittest.mock import patch

ROOT = Path(__file__).resolve().parents[1]
APP = ROOT / 'bin' / 'aio_hap.py'
sys.path.insert(0, str(APP.parent))


class FakeZeroconf:
    created = []
    def __init__(self):
        self.zeroconf = self
        self.browsers = []
        self.closed = False
        self.created.append(self)
    async def async_close(self):
        self.closed = True


class FakeBrowser:
    def __init__(self, zeroconf, types, listener):
        self.types = set(types)
        self.cancelled = False
        zeroconf.browsers.append(self)
    async def async_cancel(self):
        self.cancelled = True


CREDS = {
    'Connection': 'IP', 'AccessoryPairingID': '9f:06:6c:f4:fd:9c',
    'iOSPairingId': 'controller-ID', 'iOSDeviceLTSK': 'X' * 128,
    'iOSDeviceLTPK': 'Y' * 64, 'AccessoryLTPK': 'Z' * 64,
    'AccessoryIP': '192.0.2.24', 'AccessoryPort': 5001,
}


class FakePair:
    pairing_data = CREDS
    fail_verify = False
    async def list_accessories_and_characteristics(self):
        if self.fail_verify:
            raise RuntimeError('Simulated HAP authentication failure')
        return [{'aid':1,'services':[]}]


class FakeDiscovery:
    description = SimpleNamespace(address='192.0.2.24', addresses=['192.0.2.24'], port=5001)
    async def async_start_pairing(self, alias):
        async def finish(pin):
            assert pin == '123-45-678', 'PIN was not normalized'
            # Like aiohomekit 4.0.1, the finish callback does not register
            # the pair on the outer controller's aliases dictionary.
            return FakePair()
        return finish


class FakeController:
    instances = []
    def __init__(self, async_zeroconf_instance):
        self.zc = async_zeroconf_instance
        self.aliases = {}
        self.pairings = {}
        self.instances.append(self)
    async def __aenter__(self):
        observed = set().union(*(b.types for b in self.zc.browsers))
        assert {'_hap._tcp.local.', '_hap._udp.local.'} <= observed, 'missing HAP browser'
        return self
    async def __aexit__(self, *exc):
        return False
    async def async_find(self, device_id, timeout):
        assert device_id.lower() == CREDS['AccessoryPairingID']
        return FakeDiscovery()
    def load_pairing(self, alias, pairing_data):
        assert pairing_data == CREDS
        self.aliases[alias] = FakePair()
        self.pairings[CREDS['AccessoryPairingID']] = self.aliases[alias]
        return self.aliases[alias]
    def load_data(self, filename):
        # aiohomekit loads parsed pairing data into pairing objects.
        self.aliases = {alias: FakePair() for alias in json.loads(Path(filename).read_text())}
    def save_data(self, filename):
        # This must behave like the real Controller.save_data(): an unregistered
        # alias would serialize to {}, causing the real-world broken state.
        Path(filename).write_text(json.dumps({k: v.pairing_data for k,v in self.aliases.items()}))


pkg = types.ModuleType('aiohomekit'); pkg.Controller = FakeController
zero = types.ModuleType('zeroconf')
zero_async = types.ModuleType('zeroconf.asyncio')
zero_async.AsyncZeroconf = FakeZeroconf
zero_async.AsyncServiceBrowser = FakeBrowser
zero.asyncio = zero_async
zint = types.ModuleType('aiohomekit.zeroconf')
zint.ZeroconfServiceListener = type('ZeroconfServiceListener', (), {})
sys.modules.update({'aiohomekit': pkg,'aiohomekit.zeroconf': zint,
                    'zeroconf': zero,'zeroconf.asyncio': zero_async})

with tempfile.TemporaryDirectory() as tmp:
    os.environ['LBPCONFIGDIR'] = str(Path(tmp) / 'config')
    os.environ['LBPDATADIR'] = str(Path(tmp) / 'data')
    spec = importlib.util.spec_from_file_location('aio_hap_test', APP)
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    args = SimpleNamespace(device_id='9F:06:6C:F4:FD:9C',host='192.0.2.24',code='12345678')
    result = asyncio.run(module.run('pair', args))
    assert result['paired'] and result['port']==5001
    pair_path = module.PAIR
    assert pair_path.is_file()
    assert json.loads(pair_path.read_text())=={'velux_events': CREDS}
    assert stat.S_IMODE(pair_path.stat().st_mode)==0o600
    assert all(zc.closed and all(br.cancelled for br in zc.browsers) for zc in FakeZeroconf.created)
    print('PASS: both IP/CoAP zeroconf browsers and cleanup')
    print('PASS: genuine controller alias registered before save_data')
    print('PASS: valid HAP credential structure saved atomically with mode 0600')
    try:
        asyncio.run(module.run('pair',args))
        raise AssertionError('pairing unexpectedly allowed overwrite')
    except RuntimeError as e:
        assert 'überschreiben' in str(e),e
    assert json.loads(pair_path.read_text())=={'velux_events':CREDS}
    print('PASS: existing HAP credentials cannot be overwritten')

    from hap_pairing_store import inspect, archive_empty
    pair_path.write_text('{}'); pair_path.chmod(0o600)
    assert inspect(pair_path)['state']=='empty'
    try:
        asyncio.run(module.run('pair',args))
        raise AssertionError('empty credential file unexpectedly allowed pairing')
    except RuntimeError as e:
        assert 'vorhanden' in str(e)
    archived = archive_empty(pair_path)
    assert archived['archived'] is True and not pair_path.exists()
    assert len(list((pair_path.parent/'hap_quarantine').glob('*.json'))) == 1
    print('PASS: empty local file detected, explicit archive without gateway actions')
    with patch('os.link',side_effect=OSError('simulated hard-link failure')):
        try:
            asyncio.run(module.run('pair',args))
            raise AssertionError('failed save unexpectedly accepted')
        except RuntimeError as e:
            assert 'Wiederherstellungsdatei' in str(e),e
    assert not pair_path.exists()
    emergency=list(pair_path.parent.glob('hap_uncommitted_pair_*.json'))
    assert len(emergency)==1
    assert json.loads(emergency[0].read_text())=={'velux_events':CREDS}
    assert stat.S_IMODE(emergency[0].stat().st_mode)==0o600
    print('PASS: simulated disk/link failure retains valid private HAP recovery credentials')
    # The remote gateway must authenticate a recovery key before the main
    # pairing file is recreated. A failed authentication never writes keys.
    FakePair.fail_verify=True
    try:
        asyncio.run(module.run('recover',args))
        raise AssertionError('Unverified emergency pairing restored unexpectedly')
    except RuntimeError as err:
        assert 'Simulated HAP' in str(err)
    assert not pair_path.exists()
    FakePair.fail_verify=False
    recovered=asyncio.run(module.run('recover',args))
    assert recovered['recovered'] and recovered['verified']
    assert json.loads(pair_path.read_text())=={'velux_events': CREDS}
    assert emergency[0].exists(), 'original recovery candidate must be preserved'
    print('PASS: failed verification does not write keys; valid emergency keys recover non-destructively')
    # Proven format migration from original homekit_python (homekit_pairing.json)
    # to aiohomekit: first prove Pair-Verify; never remove the old file.
    pair_path.unlink()
    old_file=module.LEGACY_PAIR
    old_file.write_text(json.dumps({'velux_events': CREDS}))
    # Original stable homekit_python used umask and may leave 0644 keys.
    old_file.chmod(0o644)
    FakePair.fail_verify=True
    try:
        asyncio.run(module.run('migrate',args))
        raise AssertionError('Unverified legacy credentials migrated unexpectedly')
    except RuntimeError as e:
        assert 'Simulated HAP' in str(e)
    assert not pair_path.exists() and old_file.exists()
    assert stat.S_IMODE(old_file.stat().st_mode)==0o600, 'Legacy 0644 must be hardened before reading'
    FakePair.fail_verify=False
    result=asyncio.run(module.run('migrate',args))
    assert result['migrated'] and result['verified']
    assert json.loads(pair_path.read_text())=={'velux_events':CREDS}
    assert old_file.exists()
    print('PASS: old homekit_python credentials migrate only after gateway authentication; original retained')

print('ALL TESTS PASSED')
