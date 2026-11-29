"""Offline integration tests for LoxBerry postinstall / postupgrade HAP dependency order.

Only runs in a temporary LBROOT. Never touches a live LoxBerry installation.
"""
from pathlib import Path
import os, subprocess, tempfile, json, configparser

ROOT = Path(__file__).resolve().parents[1]

def make_root(base):
    root=Path(base)
    for sub in ('bin/plugins/veluxactive', 'config/plugins/veluxactive',
                'data/plugins/veluxactive', 'log/plugins/veluxactive',
                'templates/plugins/veluxactive', 'webfrontend/htmlauth/plugins/veluxactive'):
        (root/sub).mkdir(parents=True, exist_ok=True)
    (root/'templates/plugins/veluxactive/default.json').write_text('{"enabled":true}')
    for name in ('install_dependencies.sh', 'install_aio_hap.sh', 'control_watchdog.sh', 'event_watchdog.sh', 'loxberry_bridge.pl'):
        f = root/'bin/plugins/veluxactive'/name
        if name == 'loxberry_bridge.pl':
            f.write_text('#!/bin/sh\necho "[]"\n')
        elif name in ('install_aio_hap.sh','install_dependencies.sh'):
            label='aio' if name=='install_aio_hap.sh' else 'crypto'
            f.write_text(f'#!/bin/sh\ntest -f "{root}/config/plugins/veluxactive/config.json" || exit 1\nprintf "{label}\\n" >>"{root}/{label}_calls"\n')
        else:
            f.write_text('#!/bin/sh\nexit 0\n')
        f.chmod(0o755)
    return root

def run_hook(script,args):
    proc=subprocess.run(['bash', str(ROOT/script), *args],text=True,capture_output=True,timeout=35)
    assert proc.returncode == 0, f'{script}: {proc.returncode}\n{proc.stdout}\n{proc.stderr}'
    return proc

with tempfile.TemporaryDirectory() as td:
    root=make_root(Path(td)/'new')
    args=['N'+str(os.getpid()), 'test','veluxactive','test',str(root),str(ROOT)]
    out=run_hook('postinstall.sh',args)
    assert (root/'aio_calls').read_text() == 'aio\n', 'Fresh install must install aio once'
    assert (root/'crypto_calls').read_text()=='crypto\n'
    assert json.loads((root/'config/plugins/veluxactive/config.json').read_text())=={'enabled':True}

with tempfile.TemporaryDirectory() as td:
    root=make_root(Path(td)/'upgrade')
    cfg=root/'config/plugins/veluxactive/config.json'
    cfg.write_text('{"saved":true,"control":{"allowed_senders":[]}}')
    venv=root/'data/plugins/veluxactive/hap_venv/bin/python'
    venv.parent.mkdir(parents=True)
    venv.write_text('existing environment')
    logfile=root/'log/plugins/veluxactive/veluxactive.log'; logfile.write_text('existing history\n')
    pair=cfg.parent/'homekit_aio_pairing.json'; pair.write_text('synthetic pairing'); pair.chmod(0o600)
    args=['U'+str(os.getpid()),'test','veluxactive','test',str(root),str(ROOT)]
    run_hook('preupgrade.sh',args)
    # LoxBerry may remove persistent files between preupgrade and postupgrade.
    venv.unlink()
    cfg.unlink(); pair.unlink(); logfile.unlink()
    out=run_hook('postinstall.sh',args)
    assert 'postinstall-Abhaengigkeiten uebersprungen' in out.stdout
    assert not (root/'crypto_calls').exists()
    assert not (root/'aio_calls').exists(), 'Upgrade postinstall must not install HAP before restore'
    assert not cfg.exists(), 'Upgrade postinstall must not create default config before restore'
    run_hook('postupgrade.sh',args)
    assert venv.read_text() == 'existing environment', 'Existing HomeKit environment must be restored'
    assert json.loads(cfg.read_text()) == {'saved':True,'control':{'allowed_senders':[]}}, 'Existing configuration must be restored'
    assert logfile.read_text()=='existing history\n'
    assert pair.read_text()=='synthetic pairing' and pair.stat().st_mode & 0o077==0
    assert (root/'crypto_calls').read_text()=='crypto\n'
    meta=configparser.ConfigParser(); meta.read(cfg.parent/'plugin.cfg'); assert meta['PLUGIN']['VERSION']=='2.0.0'
    assert (root/'aio_calls').read_text()=='aio\n', 'Upgrade should check/install HomeKit exactly once, after restore'
print('PASS: fresh install checks aio once, upgrade skips early reinstall, restores venv/config and checks aio once')
