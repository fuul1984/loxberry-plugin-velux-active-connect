import importlib.util
import json, os, pathlib, subprocess, sys, tempfile, urllib.parse

ROOT=pathlib.Path(__file__).resolve().parents[1]
BIN=ROOT/'bin'

def check(condition, message):
    if not condition: raise AssertionError(message)
    print('PASS',message)

def cli(env, mode, data):
    return subprocess.run([sys.executable,str(BIN/'hap_recovery.py'),mode],input=json.dumps(data),text=True,capture_output=True,env=env)

with tempfile.TemporaryDirectory() as t:
    base=pathlib.Path(t); cfg=base/'config'; dat=base/'data'; log=base/'log'; cfg.mkdir(); dat.mkdir(); log.mkdir()
    env={**os.environ,'LBPCONFIGDIR':str(cfg),'LBPDATADIR':str(dat),'LBPLOGDIR':str(log),'LBPBINDIR':str(BIN),'LBPTEMPLATEDIR':str(ROOT/'templates')}
    sample={'velux_events':{
        'AccessoryPairingID':'11:22:33:44:55:66',
        'iOSPairingId':'controller-1',
        'iOSDeviceLTSK':'0'*128, 'iOSDeviceLTPK':'1'*64,
        'AccessoryLTPK':'2'*64, 'Connection':'IP', 'AccessoryIP':'10.1.1.1', 'AccessoryPort':5001
    }}
    pair=cfg/'homekit_aio_pairing.json'; pair.write_text(json.dumps(sample)); pair.chmod(0o600)
    pwd='EINLANGES_sicheresTESTpasswort!'
    result=cli(env,'export',{'password':pwd}); check(result.returncode==0,'verschlüsselter Export erfolgreich')
    backup=json.loads(result.stdout)['backup']; check('AccessoryPairingID' not in backup,'Geheimnisse nicht im verschlüsselten Export sichtbar')
    check('controller-1' not in backup,'Controller-Daten nicht im Export im Klartext')
    pair.unlink()
    res=cli(env,'import',{'password':'falsches_passwort_123','backup':backup}); check(res.returncode!=0 and not pair.exists(),'falsches Passwort ohne Dateischreibzugriff')
    res=cli(env,'import',{'password':pwd,'backup':backup}); check(res.returncode==0 and pair.exists(),'Backup wiederhergestellt')
    check(json.loads(pair.read_text())==sample,'Wiederherstellung byte-/datengetreu')
    check(pair.stat().st_mode & 0o077==0,'Kopplungsdatei 0600')
    res=cli(env,'import',{'password':pwd,'backup':backup}); check(res.returncode!=0,'Kein Überschreiben einer bestehenden Kopplung')
    res=cli(env,'export',{'password':'kurz'}); check(res.returncode!=0,'schwaches Backup-Passwort zurückgewiesen')
    res=cli(env,'export',{'password':pwd}); check(res.returncode==0,'erneuter Export möglich')
    pair.chmod(0o644)
    res=cli(env,'export',{'password':pwd}); check(res.returncode!=0,'unprivate lokale Kopplungsdatei wird nicht exportiert')
    pair.chmod(0o600)
    (dat/'pairing_pending.json').write_text('{"host":"cloud","gateway_id":"abc"}')
    aud=subprocess.run([sys.executable,str(BIN/'pairing_audit.py')],text=True,capture_output=True,env=env)
    check(aud.returncode==0,'Kopplungsaudit ausführbar')
    report=json.loads(aud.stdout)
    check(all(i['name']!='pairing_pending.json' for i in report['files']),'Cloud-pairing_pending nicht als HomeKit-Kopplung gezählt')
    check(any(i['name']=='homekit_aio_pairing.json' for i in report['files']),'HomeKit-Kopplungsdatei im Audit erkannt')
    # CGI HTML in standalone environment - inspect actual generated output.
    out=subprocess.run([sys.executable,str(BIN/'webui.py')],capture_output=True,text=True,env={**env,'REQUEST_METHOD':'GET','QUERY_STRING':'page=hap'},timeout=20)
    if out.returncode: raise AssertionError(out.stderr[-1500:])
    check('HomeKit – Diagnose und Wiederherstellung' in out.stdout,'eigener HomeKit-Reiter vorhanden')
    check('value="event_pairing_audit"' in out.stdout,'Analyse-Button im gerenderten HTML vorhanden')
    check('value="event_diagnose"' in out.stdout,'Gateway-Diagnose-Button im HTML vorhanden')
    check('value="hap_verify"' in out.stdout,'Authentifizierter Verbindungsprüf-Button im HTML vorhanden')
    check('value="hap_backup_export"' in out.stdout and 'value="hap_backup_import"' in out.stdout,'Backup-/Wiederherstellungsbuttons vorhanden')
    check('WLAN über die VELUX-App erneut einrichten' in out.stdout,'Reset-WLAN-Hinweis sichtbar')
    out2=subprocess.run([sys.executable,str(BIN/'webui.py')],capture_output=True,text=True,env={**env,'REQUEST_METHOD':'GET','QUERY_STRING':'page=udp'},timeout=20)
    check(out2.returncode==0 and 'UDP Messages' in out2.stdout and 'udp-checkbox' in out2.stdout,'bestehende UDP-Messages-Seite vorhanden')
    # End-to-end POST of the audit, using original form mechanism and standalone invocation.
    post=urllib.parse.urlencode({'page':'hap','action':'event_pairing_audit','ui_csrf':(cfg/'hap_ui_csrf_token').read_text().strip()})
    r=subprocess.run([sys.executable,str(BIN/'webui.py')],capture_output=True,text=True,input=post,env={**env,'REQUEST_METHOD':'POST','CONTENT_LENGTH':str(len(post))},timeout=20)
    check(r.returncode==0 and 'Kopplungsprüfung abgeschlossen' in r.stdout,'Audit-Aktion funktioniert über POST und meldet Ergebnis')
    check('value="event_pairing_audit"' in r.stdout,'Analyse-Button bleibt nach Prüfung sichtbar')
    # A forged state-changing request must not overwrite settings.
    settings_before=(cfg/'config.json').read_bytes() if (cfg/'config.json').exists() else None
    post=urllib.parse.urlencode({'page':'status','action':'toggle_plugin'})
    r=subprocess.run([sys.executable,str(BIN/'webui.py')],capture_output=True,text=True,input=post,env={**env,'REQUEST_METHOD':'POST','CONTENT_LENGTH':str(len(post))},timeout=20)
    check('Sicherheitsprüfung fehlgeschlagen' in r.stdout, 'Plugin-Toggle ohne CSRF abgewehrt')
    if settings_before is not None: check((cfg/'config.json').read_bytes()==settings_before, 'CSRF-Angriff hat Konfiguration nicht verändert')
    # UI must reject forgeable export without CSRF.
    post=urllib.parse.urlencode({'page':'hap','action':'hap_backup_export','hap_backup_password':pwd})
    r=subprocess.run([sys.executable,str(BIN/'webui.py')],capture_output=True,text=True,input=post,env={**env,'REQUEST_METHOD':'POST','CONTENT_LENGTH':str(len(post))},timeout=20)
    check('Sicherheitsprüfung fehlgeschlagen' in r.stdout,'Backup-Export ohne CSRF abgewehrt')
print('ALL TESTS PASSED')
