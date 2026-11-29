import json,os,tempfile,pathlib,subprocess,sys,urllib.parse,re,html
ROOT=pathlib.Path(__file__).resolve().parents[1]; BIN=ROOT/'bin'; CGI=ROOT/'webfrontend/htmlauth/index.cgi'
with tempfile.TemporaryDirectory() as tmp:
 base=pathlib.Path(tmp)
 for sub in ('config','data','log'): (base/sub).mkdir()
 venv=base/'data/hap_venv/bin'; venv.mkdir(parents=True); (venv/'python').symlink_to(sys.executable)
 sample={'velux_events':{'AccessoryPairingID':'11:22:33:44:55:66','iOSPairingId':'controller-1','iOSDeviceLTSK':'0'*128,'iOSDeviceLTPK':'1'*64,'AccessoryLTPK':'2'*64,'AccessoryPort':5001,'Connection':'IP'}}
 f=base/'config/homekit_aio_pairing.json'; f.write_text(json.dumps(sample));f.chmod(0o600)
 env={**os.environ,'PERL5LIB':str(ROOT/'tests/perlstub'),'TEST_CFG':str(base/'config'),'TEST_DATA':str(base/'data'),'TEST_LOG':str(base/'log'),'TEST_BIN':str(BIN),'TEST_TEMPLATES':str(ROOT/'templates')}
 def request(action=None, **kwargs):
  if action:
   payload=urllib.parse.urlencode({'page':'hap','action':action,'ui_csrf':(base/'config/hap_ui_csrf_token').read_text().strip(),**kwargs}); params={'REQUEST_METHOD':'POST','CONTENT_LENGTH':str(len(payload)),'QUERY_STRING':''}
  else: payload='';params={'REQUEST_METHOD':'GET','QUERY_STRING':'page=hap'}
  r=subprocess.run(['perl',str(CGI)],env={**env,**params},input=payload,capture_output=True,text=True,timeout=25)
  assert r.returncode==0,r.stderr
  return r.stdout
 html_get=request(); assert 'Gespeicherte Kopplungen prüfen' in html_get
 csrf=(base/'config/hap_ui_csrf_token').read_text().strip(); password='ein_TEST_passwort_123456789!'
 output=request('hap_backup_export',hap_csrf=csrf,hap_backup_password=password)
 assert 'Verschlüsselte Sicherung erstellt' in output,output[-1000:]
 backup=html.unescape(re.search(r'<textarea readonly[^>]*>([^<]+)</textarea>',output).group(1))
 assert len(backup)>200
 assert sample['velux_events']['iOSPairingId'] not in backup
 f.unlink()
 bad=request('hap_backup_import',hap_csrf=csrf,hap_import_password='ein_falsches_Passwort12345',hap_backup_data=backup,hap_import_confirm='yes')
 assert 'Backup konnte nicht entschlüsselt' in bad and not f.exists()
 output=request('hap_backup_import',hap_csrf=csrf,hap_import_password=password,hap_backup_data=backup,hap_import_confirm='yes')
 assert 'Kopplungsdatei wiederhergestellt' in output and f.exists()
 assert json.loads(f.read_text())==sample
 output=request('hap_backup_import',hap_csrf=csrf,hap_import_password=password,hap_backup_data=backup,hap_import_confirm='yes')
 assert 'niemals überschrieben' in output
 print('PASS CGI GET+POST Backup Export/Import fehlerfrei')
 print('PASS CGI Passwort verborgen, Daten nicht überschrieben')
 print('PASS Wiederherstellung mit korrektem/ungültigem Passwort')
