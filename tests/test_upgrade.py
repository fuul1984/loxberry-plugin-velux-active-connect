import os, json, pathlib, subprocess, tempfile, shutil
SRC=pathlib.Path(__file__).resolve().parents[1]
with tempfile.TemporaryDirectory() as temp:
 root=pathlib.Path(temp)/'lb';(root/'config/plugins/veluxactive').mkdir(parents=True);(root/'data/plugins/veluxactive').mkdir(parents=True);(root/'log/plugins/veluxactive').mkdir(parents=True);(root/'bin/plugins/veluxactive').mkdir(parents=True);(root/'webfrontend/htmlauth/plugins/veluxactive').mkdir(parents=True)
 config=root/'config/plugins/veluxactive/config.json'; before={'plugin_enabled':True,'udp_messages':{'module.test.position':{'enabled':True,'name':'roofwindow'}} ,'signing':{'sign_key_id':'sensitive-test'},'control':{'allowed_senders':['192.168.1.10']},'eventstream':{'enabled':False,'port':5001}}
 config.write_text(json.dumps(before));config.chmod(0o600)
 pair=root/'config/plugins/veluxactive/homekit_aio_pairing.json';pair.write_text('{"velux_events":"DEMO-SECRET"}'); pair.chmod(0o600)
 legacy=root/'config/plugins/veluxactive/homekit_pairing.json';legacy.write_text('{"velux_events":"LEGACY-SECRET"}');legacy.chmod(0o600)
 marker=root/'data/plugins/veluxactive/hap_device_mapping.json';marker.write_text('{"mapping":true}')
 homekit_dir=root/'data/plugins/veluxactive/hap_venv/bin';homekit_dir.mkdir(parents=True);(homekit_dir/'python').write_text('dummy')
 for name in ('install_dependencies.sh','install_aio_hap.sh','control_watchdog.sh','event_watchdog.sh','loxberry_bridge.pl'):
  file=root/'bin/plugins/veluxactive'/name
  file.write_text('#!/bin/sh\necho "[]"\n' if name=='loxberry_bridge.pl' else '#!/bin/sh\nexit 0\n')
  file.chmod(0o755)
 backupid='TEST987'+str(os.getpid()); args=[backupid,'unused','veluxactive','unused',str(root),str(SRC)]
 pre=subprocess.run(['bash',str(SRC/'preupgrade.sh'),*args],capture_output=True,text=True,timeout=25)
 assert pre.returncode==0,pre.stderr
 config.write_text('{}');pair.unlink();legacy.unlink();marker.unlink()
 post=subprocess.run(['bash',str(SRC/'postupgrade.sh'),*args],capture_output=True,text=True,timeout=25)
 assert post.returncode==0,post.stderr
 assert json.loads(config.read_text())==before,'Configuration changed by update'
 assert pair.exists() and 'DEMO-SECRET' in pair.read_text(),'HomeKit credentials lost in upgrade'
 assert pair.stat().st_mode & 0o077==0,'Credential permissions changed in upgrade'
 assert marker.exists(),'Mapping lost in upgrade'
 assert legacy.is_file() and 'LEGACY-SECRET' in legacy.read_text(),'Legacy HomeKit migration source lost during update'
 snapshot=root/'config/plugins/veluxactive/.migration_backup_stable_1_5_0'
 assert snapshot.is_dir() and snapshot.stat().st_mode & 0o077==0,'Restricted persistent migration snapshot missing'
 assert (snapshot/'homekit_pairing.json').read_bytes()==legacy.read_bytes(),'Legacy credential snapshot mismatch'
 assert (snapshot/'config.json').read_bytes()==config.read_bytes(),'Settings snapshot mismatch'
 assert (snapshot/'hap_device_mapping.json').read_bytes()==marker.read_bytes(),'Legacy mapping snapshot mismatch'
 assert all(f.stat().st_mode & 0o077==0 for f in snapshot.iterdir() if f.is_file()),'Migration snapshot files must be 0600'
 assert (root/'data/plugins/veluxactive/hap_venv/bin/python').exists(),'venv lost in upgrade'
 print('PASS LoxBerry preupgrade/postupgrade preserves config, UDP selection, gateway signing metadata, HAP credentials/mapping, runtime and 0600')
