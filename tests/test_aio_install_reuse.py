"""Offline dependency script invocation; fake pip and synthetic distribution metadata."""
import os, tempfile, subprocess, sys
from pathlib import Path
ROOT=Path(__file__).resolve().parents[1]
with tempfile.TemporaryDirectory() as td:
    root=Path(td); venv=root/'data/plugins/veluxactive/hap_venv'; (venv/'bin').mkdir(parents=True)
    fake=root/'fake';fake.mkdir(); calls=root/'pip_calls'; shim=root/'shim';shim.mkdir()
    (shim/'runuser').write_text('#!/bin/sh\nshift 3\nexec "$@"\n');(shim/'runuser').chmod(0o755)
    # The script uses real Python for metadata and import checks. pip operations
    # are stubbed to prevent network requests or package changes.
    helper=venv/'bin/python';helper.write_text(f'''#!{sys.executable}
import os,sys,pathlib
root=pathlib.Path({str(fake)!r})
calls=pathlib.Path({str(calls)!r})
args=sys.argv[1:]
if args[:2]==['-m','pip']:
    with calls.open('a') as f: f.write(' '.join(args[2:])+'\\n')
    if args[2]=='install':
        assert args[-1]=='aiohomekit==4.0.1'
        dist=root/'aiohomekit-4.0.1.dist-info';dist.mkdir(exist_ok=True)
        (dist/'METADATA').write_text('Name: aiohomekit\\nVersion: 4.0.1\\n')
        (root/'aiohomekit.py').write_text('class Controller: pass\\n')
        (root/'zeroconf.py').write_text('')
    raise SystemExit(0)
os.environ['PYTHONPATH']=str(root)
os.execv(sys.executable,[sys.executable,"-S",*args])
''');helper.chmod(0o755)
    env={**os.environ,'PATH':str(shim)+':'+os.environ['PATH']}
    def run():
        p=subprocess.run(['bash',str(ROOT/'bin/install_aio_hap.sh'),'TEST','unused','veluxactive','unused',str(root)],env=env,capture_output=True,text=True,timeout=20)
        assert p.returncode==0,p.stderr
        return (root/'log/plugins/veluxactive/dependencies_aio.log').read_text()
    # System site-packages are excluded by -S; initial metadata is absent.
    dist=fake/'aiohomekit-4.0.1.dist-info'
    text=run(); assert 'AIO_HAP_INSTALL_REQUIRED (aiohomekit fehlt)' in text and 'AIO_HAP_READY' in text and 'Traceback' not in text
    assert sum(line.startswith('install ') for line in calls.read_text().splitlines())==1
    calls.write_text(''); text=run();assert 'AIO_HAP_ENV_REUSED' in text and 'AIO_HAP_READY' in text
    assert not any(line.startswith('install ') for line in calls.read_text().splitlines())
    # Make pinned package metadata wrong to exercise controlled repair.
    (dist/'METADATA').write_text('Name: aiohomekit\nVersion: 0.0.1\n')
    calls.write_text('');text=run();assert 'AIO_HAP_INSTALL_REQUIRED (Version 0.0.1)' in text
    assert sum(line.startswith('install ') for line in calls.read_text().splitlines())==1
    calls.write_text('');text=run();assert text.count('AIO_HAP_ENV_REUSED')==2 and 'AIO_HAP_READY' in text
    assert not any(line.startswith('install ') for line in calls.read_text().splitlines())
print('PASS: real installer handles absent metadata cleanly, reuses pinned environment, repairs wrong version once')
