"""Simulated interrupted upgrade and CSRF coverage of every rendered POST form."""
import os,re,subprocess,sys,tempfile,pathlib,json,shutil
ROOT=pathlib.Path(__file__).resolve().parents[1]
BIN=ROOT/'bin'
with tempfile.TemporaryDirectory() as temp:
    root=pathlib.Path(temp)/'loxberry'
    for area in ('config','data','log'):
        (root/area/'plugins/veluxactive').mkdir(parents=True)
    old=root/'config/plugins/veluxactive/config.json'
    old.write_text('{"original":true}')
    old.chmod(0o600)
    id='ABORT'+str(os.getpid())
    args=[id,'unused','veluxactive','unused',str(root),str(ROOT)]
    pre=subprocess.run(['bash',str(ROOT/'preupgrade.sh'),*args],capture_output=True,text=True,timeout=20)
    assert pre.returncode==0,pre.stderr
    backup=pathlib.Path(f'/tmp/{id}_veluxactive_upgrade')
    assert backup.is_dir() and backup.stat().st_mode & 0o077 == 0
    old.write_text('{"new":true}')
    fakebin=pathlib.Path(temp)/'fakebin';fakebin.mkdir()
    cp=fakebin/'cp'
    cp.write_text('#!/bin/sh\ncase "$2" in /tmp/'+id+'_veluxactive_upgrade/*) exit 65;; esac\nexec /bin/cp "$@"\n');cp.chmod(0o755)
    post=subprocess.run(['bash',str(ROOT/'postupgrade.sh'),*args],env={**os.environ,'PATH':str(fakebin)+':'+os.environ['PATH']},capture_output=True,text=True,timeout=20)
    assert post.returncode!=0, 'injected restore failure should be reported'
    assert backup.is_dir() and (backup/'config/veluxactive/config.json').read_text()=='{"original":true}'
    assert json.loads(old.read_text())=={'new':True},'destination must not be removed before copy'
    shutil.rmtree(backup)
    print('PASS interrupted upgrade keeps private recoverable backup and does not delete destination')

    cfg=pathlib.Path(temp)/'config'; dat=pathlib.Path(temp)/'data';log=pathlib.Path(temp)/'log'
    for p in (cfg,dat,log): p.mkdir()
    env={**os.environ,'LBPCONFIGDIR':str(cfg),'LBPDATADIR':str(dat),'LBPLOGDIR':str(log),'LBPBINDIR':str(BIN),'LBPTEMPLATEDIR':str(ROOT/'templates')}
    for page in ('settings','status','udp','control','hap'):
        r=subprocess.run([sys.executable,str(BIN/'webui.py')],env={**env,'REQUEST_METHOD':'GET','QUERY_STRING':'page='+page},capture_output=True,text=True,timeout=20)
        assert r.returncode==0,r.stderr
        forms=re.findall(r'<form\b[^>]*\bmethod="post"[^>]*>.*?</form>',r.stdout,flags=re.S|re.I)
        assert forms,(page,'no post forms to inspect')
        assert all('name="ui_csrf"' in frm for frm in forms),(page,'missing form csrf')
        print(f'PASS {page}: all {len(forms)} POST forms render CSRF token')

    # No action may be accepted as GET or POST without the token.
    for method in ('GET','POST'):
        payload='page=status&action=toggle_plugin'
        params={'REQUEST_METHOD':method,'QUERY_STRING':payload if method=='GET' else '', 'CONTENT_LENGTH':str(len(payload)) if method=='POST' else '0'}
        r=subprocess.run([sys.executable,str(BIN/'webui.py')],env={**env,**params},input=payload if method=='POST' else '',capture_output=True,text=True,timeout=20)
        assert r.returncode==0 and 'Sicherheitsprüfung fehlgeschlagen' in r.stdout
        assert not (cfg/'config.json').exists(), 'csrf should not modify config'
    print('PASS CSRF protects sensitive actions in GET and POST')
