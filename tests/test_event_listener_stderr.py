"""Long-running event process must not deadlock when stderr exceeds pipe capacity."""
import os
import subprocess
import sys
import tempfile
from pathlib import Path
from unittest.mock import patch

ROOT=Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT/'bin'))
import event_listener as ev

with tempfile.TemporaryDirectory() as tmp:
    base=Path(tmp)
    ev.DATA=base
    ev.LOG=base
    ev.STATUS=base/'event_status.json'
    ev.STOP=False
    (base/'hap_venv/bin').mkdir(parents=True)
    (base/'hap_venv/bin/python').write_text('synthetic stub')
    original_popen=subprocess.Popen
    code='import sys;sys.stderr.write("E"*250000);sys.stderr.flush();print(\'{"status":"subscribed","count":1}\',flush=True)'
    def fake_popen(*cmdargs,**kwargs):
        return original_popen([sys.executable,'-c',code],**kwargs)
    with patch.object(ev.subprocess,'Popen',fake_popen):
        assert ev.run_once(['1.2'])==0
    import json
    state=json.loads(ev.STATUS.read_text())
    assert state['state']=='connected'
    assert ev.CHILD is None
    print('PASS: event subprocess writing 250KB stderr does not deadlock')
