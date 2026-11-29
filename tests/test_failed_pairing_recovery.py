"""Regression for reported NameError and empty-aiohomekit pairing state.

This simulates successful local pairing *from the CGI perspective* and verifies
that the post-pairing UI path does not crash with an unbound logging function.
No connection to a gateway and no production credentials.
"""
import json
import os
from pathlib import Path
import shutil
import subprocess
import sys
import tempfile
import urllib.parse

ROOT=Path(__file__).resolve().parents[1]
CGI=ROOT/'webfrontend/htmlauth/index.cgi'
with tempfile.TemporaryDirectory() as t:
    base=Path(t)
    for d in ('config','data','log','bin'): (base/d).mkdir()
    for name in ('webui.py','version.py','logutil.py','hap_pairing_store.py','aio_bridge.py','hap_mapping.py'):
        shutil.copy2(ROOT/'bin'/name, base/'bin'/name)
    # Stub the CGI's pair/accessories operations as deterministic local actors.
    setup=base/'bin/event_setup.py'
    setup.write_text('''#!/usr/bin/env python3
import sys, json, os
from pathlib import Path
if sys.argv[1] == 'pair':
    print(json.dumps({'paired':True,'gateway':{'port':5001,'host':'192.0.2.24'}}))
elif sys.argv[1] == 'accessories':
    print(json.dumps([{'id':'1.2','name':'position.current'}]))
else:
    print('{}')
''')
    # Pairing state written by the mock is NOT used to imply real hardware success.
    (base/'bin/event_watchdog.sh').write_text('#!/bin/sh\nexit 0\n')
    (base/'bin/event_watchdog.sh').chmod(0o755)
    env={**os.environ,'PERL5LIB':str(ROOT/'tests/perlstub'),
         'TEST_CFG':str(base/'config'),'TEST_DATA':str(base/'data'),
         'TEST_LOG':str(base/'log'),'TEST_BIN':str(base/'bin'),
         'TEST_TEMPLATES':str(ROOT/'templates')}
    subprocess.run(['perl',str(CGI)],env={**env,'REQUEST_METHOD':'GET','QUERY_STRING':'page=settings'},capture_output=True,text=True,timeout=20,check=True)
    csrf=(base/'config/hap_ui_csrf_token').read_text().strip()
    form=urllib.parse.urlencode({'ui_csrf':csrf,'page':'settings','action':'event_pair','event_hap_port':'5001','event_homekit_code':'123-45-678'})
    r=subprocess.run(['perl',str(CGI)],input=form,env={**env,'REQUEST_METHOD':'POST','CONTENT_LENGTH':str(len(form)), 'QUERY_STRING':''},capture_output=True,text=True,timeout=30)
    assert r.returncode==0,r.stderr
    assert 'NameError' not in r.stdout
    assert 'nicht definiert' not in r.stdout
    assert 'Lokales HAP/Eventstream-Pairing erfolgreich' in r.stdout,r.stdout[-3000:]
    print('PASS: CGI successful pairing path does not fail with NameError')
    # A stale {} file must show an explicit unverified/invalid state and block start.
    (base/'config/homekit_aio_pairing.json').write_text('{}')
    (base/'config/homekit_aio_pairing.json').chmod(0o600)
    r=subprocess.run(['perl',str(CGI)],env={**env,'REQUEST_METHOD':'GET','QUERY_STRING':'page=hap'},capture_output=True,text=True,timeout=20)
    assert r.returncode==0,r.stderr
    assert 'Leere lokale Kopplungsdatei entdeckt' in r.stdout
    assert 'HAP-Verbindung verifizieren (keine vollständigen Schlüssel)' in r.stdout
    print('PASS: CGI explicitly detects and offers safe archiving for empty file')
    csrf=(base/'config/hap_ui_csrf_token').read_text().strip()
    form=urllib.parse.urlencode({'ui_csrf':csrf,'page':'hap','action':'hap_archive_empty','hap_csrf':csrf,'hap_archive_confirm':'yes'})
    r=subprocess.run(['perl',str(CGI)],input=form,env={**env,'REQUEST_METHOD':'POST','CONTENT_LENGTH':str(len(form)), 'QUERY_STRING':''},capture_output=True,text=True,timeout=30)
    assert r.returncode==0,r.stderr
    assert 'Leere lokale Kopplungsdatei gesichert' in r.stdout,r.stdout[-2500:]
    assert not (base/'config/homekit_aio_pairing.json').exists()
    assert len(list((base/'config/hap_quarantine').glob('empty-pairing-*.json')))==1
    print('PASS: opt-in empty local file safely archived, no gateway reset')
print('ALL TESTS PASSED')
