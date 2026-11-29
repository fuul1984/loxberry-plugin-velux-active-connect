"""Actual scheduler subprocess, simulated worker result and clock-independent cadence."""
import os, sys, tempfile, subprocess, time, json
from pathlib import Path
ROOT=Path(__file__).resolve().parents[1]
with tempfile.TemporaryDirectory() as td:
    root=Path(td)
    cfg=root/'config/plugins/veluxactive'; data=root/'data/plugins/veluxactive'; log=root/'log/plugins/veluxactive'; bin=root/'bin/plugins/veluxactive'
    for d in (cfg,data,log,bin): d.mkdir(parents=True)
    (cfg/'config.json').write_text(json.dumps({'plugin_enabled':True,'poll_interval_minutes':5}))
    marker=data/'scheduler_last_success.timestamp'; last=int(time.time())-601; marker.write_text(str(last)+'\n')
    code=data/'worker_result'; code.write_text('3')
    (bin/'worker.py').write_text('''import os,sys
from pathlib import Path
assert sys.argv[1:]==['--force']
d=Path(os.environ['LBPDATADIR'])
with (d/'calls').open('a') as f: f.write('run\\n')
raise SystemExit(int((d/'worker_result').read_text()))
''')
    env={**os.environ,'LBHOMEDIR':str(root),'LBPCONFIGDIR':str(cfg),'LBPDATADIR':str(data),'LBPLOGDIR':str(log)}
    def invoke(): return subprocess.run([sys.executable,str(ROOT/'bin/velux_scheduler.py')],env=env,capture_output=True,text=True,timeout=15).returncode
    assert invoke()==3 and marker.read_text()==str(last)+'\n'
    assert invoke()==3 and marker.read_text()==str(last)+'\n'
    assert (data/'calls').read_text()=='run\nrun\n'
    code.write_text('0'); assert invoke()==0 and int(marker.read_text())>=last+600
    assert invoke()==0 and (data/'calls').read_text()=='run\nrun\nrun\n'
print('PASS: failed partial fetch leaves last success unchanged, next scheduler invocation retries, success restores normal cadence')
