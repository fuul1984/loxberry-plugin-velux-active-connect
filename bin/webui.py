from __future__ import annotations
import builtins, html, json, os, re, subprocess, sys, tempfile, time, urllib.parse
from pathlib import Path
from version import plugin_version
from logutil import log
from hap_pairing_store import inspect as inspect_hap_pair, archive_empty
from hap_mapping import cloud_actors, hap_targets, valid_mapping, auto_map, save_manual, save_confirmed_candidate, atomic_json, label_for_aid, persist_auto_mapping
PLUGIN="veluxactive"; VERSION=plugin_version()
LBROOT=Path(os.environ.get("LBHOMEDIR","/opt/loxberry"))
CFG=Path(os.environ.get("LBPCONFIGDIR", str(LBROOT/f"config/plugins/{PLUGIN}")))
DATA=Path(os.environ.get("LBPDATADIR", str(LBROOT/f"data/plugins/{PLUGIN}")))
LOG=Path(os.environ.get("LBPLOGDIR", str(LBROOT/f"log/plugins/{PLUGIN}")))
BIN=Path(os.environ.get("LBPBINDIR", str(LBROOT/f"bin/plugins/{PLUGIN}")))
CFG.mkdir(parents=True,exist_ok=True); DATA.mkdir(parents=True,exist_ok=True); LOG.mkdir(parents=True,exist_ok=True)
config_file=CFG/"config.json"; state_file=DATA/"state.json"; run_file=DATA/"last_run.json"; scheduler_success_file=DATA/"scheduler_last_success.timestamp"; control_state_file=DATA/"control_state.json"; rx_state_file=DATA/"control_rx.json"; log_file=LOG/"veluxactive.log"; token_file=CFG/"tokens.json"; default_file=Path(os.environ.get("LBPTEMPLATEDIR", str(LBROOT/f"templates/plugins/{PLUGIN}")))/"default.json"
def load(p,d):
    try:return json.loads(p.read_text(encoding="utf-8"))
    except:return d
def esc(x): return html.escape(str(x),quote=True)
def fmt_ts(ts):
    try:return time.strftime("%d.%m.%Y %H:%M:%S",time.localtime(int(ts)))
    except:return "-"
def loxone_value(key, value):
    # Loxone-facing representation. Raw VELUX values remain in state.json.
    if str(key).startswith("module.") and str(key).endswith(".mode"):
        return {
            "algo_disabled": 0,
            "manual": 0,
            "algo_available": 1,
            "algo_active": 2,
        }.get(str(value), value)
    return value

def display_value(value, meta=None):
    meta=meta or {}
    if meta.get("unit")=="°C":
        try:
            n=float(value)
            if abs(n)>80: n/=10.0
            return f"{n:.1f}"
        except (TypeError,ValueError):
            pass
    if isinstance(value,bool): return "1" if value else "0"
    return value
def parse_form():
    method=os.environ.get("REQUEST_METHOD","GET").upper(); raw=""
    if method=="POST":
        try:length=int(os.environ.get("CONTENT_LENGTH","0") or 0)
        except ValueError:length=0
        raw=sys.stdin.read(length) if length else ""
    else: raw=os.environ.get("QUERY_STRING","")
    parsed=urllib.parse.parse_qs(raw, keep_blank_values=True)
    return {k:(v[-1] if v else "") for k,v in parsed.items()}
def get_miniservers():
    try:
        r=subprocess.run([str(BIN/"loxberry_bridge.pl"),"list"],capture_output=True,text=True,timeout=10)
        if r.returncode != 0:return [], (r.stderr.strip() or "Miniserver-Abfrage fehlgeschlagen")
        raw=json.loads(r.stdout or "[]")
        if isinstance(raw,dict): raw=[raw]
        return (raw if isinstance(raw,list) else []), ""
    except Exception as e:return [], str(e)
def pick(d,*names,default=""):
    if not isinstance(d,dict): return default
    lower={str(k).lower():v for k,v in d.items()}
    for n in names:
        if n in d and d[n] not in (None,""): return d[n]
        if n.lower() in lower and lower[n.lower()] not in (None,""): return lower[n.lower()]
    return default

def live_event_listener():
    status=load(DATA/'event_status.json',{})
    pidfile=DATA/'event_listener.pid'
    if not (status.get('running') and status.get('state')=='connected' and pidfile.is_file()): return False
    try:
        pid=int(pidfile.read_text().strip())
        if pid<=1: return False
        os.kill(pid,0)
        return True
    except (OSError,ValueError): return False


def overlay_local_display(state,cfg):
    """Show fresh real HAP values immediately, without mutating Cloud snapshot."""
    if not isinstance(state,dict): return state
    ev=cfg.get('eventstream',{}) if isinstance(cfg.get('eventstream'),dict) else {}
    if not ev.get('enabled'): return state
    now=time.time()
    ttl=1800 if live_event_listener() else 300
    out=dict(state)
    values=dict(state.get('values',{}))
    meta={k:(dict(v) if isinstance(v,dict) else v) for k,v in state.get('value_meta',{}).items()}
    devices=[dict(d) if isinstance(d,dict) else d for d in state.get('devices',[])]
    local=load(DATA/'local_values.json',{})
    items=local.get('values',{}) if isinstance(local.get('values'),dict) else {}
    for key,e in items.items():
        if key not in values or not isinstance(e,dict): continue
        try: age=now-float(e.get('timestamp',0))
        except (ValueError,TypeError): continue
        if not 0 <= age <= ttl: continue
        values[key]=e.get('value')
        if isinstance(meta.get(key),dict):
            meta[key]['source']='EVENTSTREAM (lokal)'
            meta[key]['transport_source']='EVENTSTREAM'
            meta[key]['local_characteristic']=e.get('characteristic','')
        if key.startswith('module.') and key.endswith('.position'):
            slug=key[len('module.'):-len('.position')]
            for d in devices:
                if isinstance(d,dict) and d.get('udp_key')==slug:
                    d['current_position']=e.get('value')
                    d['position']=e.get('value')
    out['values']=values;out['value_meta']=meta;out['devices']=devices
    return out


def save_cfg(cfg):
    # A truncated config.json after power loss would take down Cloud, UDP and
    # HAP simultaneously. Stage, flush and atomically replace in same folder.
    config_file.parent.mkdir(parents=True,exist_ok=True)
    fd,name=tempfile.mkstemp(prefix='.velux-config-',dir=config_file.parent)
    try:
        with os.fdopen(fd,'w',encoding='utf-8') as stream:
            os.fchmod(stream.fileno(),0o600)
            json.dump(cfg,stream,indent=2,ensure_ascii=False)
            stream.flush(); os.fsync(stream.fileno())
        os.replace(name,config_file)
    finally:
        try: os.unlink(name)
        except FileNotFoundError: pass

def run_worker(force_login=False):
    env=os.environ.copy(); env.update({"LBPCONFIGDIR":str(CFG),"LBPDATADIR":str(DATA),"LBPLOGDIR":str(LOG),"LBPBINDIR":str(BIN),"LBPTEMPLATEDIR":str(default_file.parent),"LBPCONFIG":str(CFG),"LBPDATA":str(DATA),"LBPLOG":str(LOG)})
    cmd=[sys.executable,str(BIN/"worker.py"),"--force"] + (["--force-login"] if force_login else [])
    return subprocess.run(cmd,capture_output=True,text=True,timeout=90,env=env)


def run_control(device, command, value="1"):
    env=os.environ.copy()
    env.update({
        "LBPCONFIGDIR":str(CFG),
        "LBPDATADIR":str(DATA),
        "LBPLOGDIR":str(LOG),
        "LBPBINDIR":str(BIN),
    })
    cmd=[sys.executable,str(BIN/"control_cli.py"),"--device",str(device),"--command",str(command),"--value",str(value)]
    return subprocess.run(cmd,capture_output=True,text=True,timeout=45,env=env)



def run_export():
    env=os.environ.copy()
    env.update({"LBPCONFIGDIR":str(CFG),"LBPDATADIR":str(DATA),"LBPLOGDIR":str(LOG)})
    return subprocess.run([sys.executable,str(BIN/"loxone_export.py")],capture_output=True,text=True,timeout=20,env=env)



def udp_selftest():
    import socket as _socket
    c=cfg.get("control",{}) if isinstance(cfg.get("control"),dict) else {}
    port=int(c.get("udp_listen_port",7001))
    prefix=str(c.get("command_prefix","velux.cmd") or "velux.cmd").rstrip(".")
    msg=f"{prefix}.__selftest__.ping=1"
    sock=_socket.socket(_socket.AF_INET,_socket.SOCK_DGRAM)
    sock.sendto(msg.encode("utf-8"),("127.0.0.1",port))
    sock.close()
    time.sleep(.25)
    return msg



def loxberry_ip():
    for key in ("loxberry_ip","local_ip"):
        value=str(cfg.get(key,"") or "").strip()
        if value:
            return value
    try:
        import socket
        sock=socket.socket(socket.AF_INET,socket.SOCK_DGRAM)
        sock.connect(("8.8.8.8",80))
        ip=sock.getsockname()[0]
        sock.close()
        if ip and not ip.startswith("127."):
            return ip
    except Exception:
        pass
    return "LOXBERRY-IP"


def get_hap_csrf():
    import secrets
    path=CFG/'hap_ui_csrf_token'
    if path.is_symlink():
        raise RuntimeError('Ungültiger Sicherheitstoken-Pfad')
    try:
        token=path.read_text(encoding='ascii').strip()
        if len(token)>30: return token
    except (OSError, UnicodeError): pass
    token=secrets.token_urlsafe(32)
    try:
        fd=os.open(str(path),os.O_WRONLY | os.O_CREAT | os.O_EXCL, 0o600)
        with os.fdopen(fd,'w',encoding='ascii') as out: out.write(token)
    except FileExistsError:
        token=path.read_text(encoding='ascii').strip()
    return token

HAP_CSRF=get_hap_csrf()

# All plugin actions, including settings, cloud control and UDP, are POST-only
# and protected against cross-site request forgery. Render the token centrally
# so later-added forms cannot accidentally omit it.
_CSRF_FORM_RE = re.compile(r'(<form\b[^>]*\bmethod=["\']post["\'][^>]*>)', re.I)
def print(*items, **kwargs):
    def secure_form(item):
        if not isinstance(item, str):
            return item
        token = '<input type="hidden" name="ui_csrf" value="'+esc(HAP_CSRF)+'">'
        return _CSRF_FORM_RE.sub(lambda match: match.group(1)+token, item)
    return builtins.print(*(secure_form(item) for item in items), **kwargs)

def run_hap_recovery(which, password, backup=''):
    # Sensitive values travel via stdin, never via command arguments or environment.
    python=DATA/'hap_venv/bin/python'
    if not python.is_file():
        raise RuntimeError('aiohomekit-Umgebung nicht verfügbar; dependencies_aio.log prüfen')
    req=json.dumps({'password':password,'backup':backup},ensure_ascii=False)
    result=subprocess.run([str(python),str(BIN/'hap_recovery.py'),which],
                          input=req,capture_output=True,text=True,timeout=25,
                          env={**os.environ,'LBPCONFIGDIR':str(CFG),'LBPDATADIR':str(DATA)})
    try: out=json.loads(result.stdout.strip() or '{}')
    except ValueError: out={}
    if result.returncode or not isinstance(out,dict) or 'error' in out:
        raise RuntimeError(str(out.get('error','Wiederherstellung fehlgeschlagen')))
    return out

form=parse_form(); cfg=load(config_file,load(default_file,{})); state=load(state_file,{})
page=form.get("page","status") or "status"; action=form.get("action",""); message=""; message_cls=""
recovery_export_blob=""; recovery_export_id=""
miniservers,miniserver_error=get_miniservers()

def selected_sender_ips():
    # If the LoxBerry Miniserver list is temporarily unavailable, preserve the
    # existing allow-list instead of silently clearing it while saving settings.
    if miniserver_error or not miniservers:
        return None
    ips=[]
    for i,ms in enumerate(miniservers,1):
        no=int(pick(ms,"_msno",default=i) or i)
        ip=str(pick(ms,"IPAddress","ipaddress","IP","ip",default="") or "").strip()
        if ip and f"control_sender_{no}" in form:
            ips.append(ip)
    return sorted(set(ips))

def save_main_settings():
    global cfg
    old_pw=cfg.get("password","")
    cfg["email"]=form.get("email",cfg.get("email","")).strip()
    pw=form.get("password","")
    if pw: cfg["password"]=pw
    cfg["poll_interval_minutes"]=max(1,int(form.get("poll_interval_minutes",cfg.get("poll_interval_minutes",3))))
    ev=cfg.get("eventstream",{}) if isinstance(cfg.get("eventstream",{}),dict) else {}
    wants_eventstream="eventstream_enabled" in form
    if wants_eventstream and inspect_hap_pair(CFG/'homekit_aio_pairing.json')['state']!='plausible':
        raise RuntimeError('Eventstream kann ohne vollständige lokale HomeKit-Schlüssel nicht aktiviert werden. HomeKit-Kopplungsanalyse durchführen.')
    ev["enabled"]=wants_eventstream
    ev["mode"]="production"
    try: ev["port"]=max(1,min(65535,int(form.get("event_hap_port",ev.get("port",5001)) or ev.get("port",5001) or 5001)))
    except (TypeError,ValueError): ev["port"]=int(ev.get("port",5001) or 5001)
    cfg["eventstream"]=ev
    cfg["udp_enabled"]="udp_enabled" in form
    cfg["miniserver_no"]=max(1,int(form.get("miniserver_no",cfg.get("miniserver_no",1))))
    cfg["udp_port"]=int(form.get("udp_port",cfg.get("udp_port",7000)))
    cfg["udp_prefix"]=form.get("udp_prefix",cfg.get("udp_prefix","velux")).strip() or "velux"
    cfg["heartbeat_enabled"]="heartbeat_enabled" in form
    try: cfg["heartbeat_error_threshold"]=max(1,min(20,int(form.get("heartbeat_error_threshold",cfg.get("heartbeat_error_threshold",3)))))
    except (TypeError,ValueError): cfg["heartbeat_error_threshold"]=3
    cfg["udp_heartbeat_key"]=form.get("udp_heartbeat_key",cfg.get("udp_heartbeat_key","heartbeat")).strip() or "heartbeat"
    cfg["udp_auto_new"]="udp_auto_new" in form
    mode=form.get("udp_send_mode",cfg.get("udp_send_mode","always"))
    cfg["udp_send_mode"]=mode if mode in ("always","changed") else "always"
    c=cfg.get("control",{}) if isinstance(cfg.get("control",{}),dict) else {}
    c["enabled"]="control_enabled" in form
    c["udp_listen_port"]=int(form.get("control_udp_listen_port",c.get("udp_listen_port",7001)))
    c["command_prefix"]=form.get("control_command_prefix",c.get("command_prefix","velux.cmd")).strip() or "velux.cmd"
    primary=form.get("control_primary_path",c.get("primary_path","direct")).strip().lower()
    c["primary_path"]=primary if primary in ("direct","cloud") else "direct"
    sender_ips=selected_sender_ips()
    if sender_ips is not None:
        c["allowed_senders"]=sender_ips
    cfg["control"]=c
    save_cfg(cfg)
    try: (DATA/"udp_last_sent.json").unlink()
    except FileNotFoundError: pass
    try: subprocess.run([str(BIN/"control_watchdog.sh")],capture_output=True,text=True,timeout=10)
    except Exception: pass
    try: subprocess.run([str(BIN/"event_watchdog.sh")],capture_output=True,text=True,timeout=10)
    except Exception: pass
    if pw and pw != old_pw:
        try: token_file.unlink()
        except FileNotFoundError: pass

def save_udp_settings():
    global cfg
    # IMPORTANT:
    # The "UDP Messages" page contains only the per-value selection/name fields.
    # Do NOT modify general UDP settings here (udp_enabled, heartbeat_enabled,
    # udp_auto_new, miniserver, ports, prefix, send mode). Those belong only
    # to the Settings page. Previously the missing checkboxes were interpreted
    # as False and silently disabled UDP/Heartbeat when saving message choices.
    rules=cfg.get("udp_messages",{}) if isinstance(cfg.get("udp_messages",{}),dict) else {}
    try: count=int(form.get("udp_count","0"))
    except: count=0
    for i in range(count):
        key=form.get(f"udp_key_{i}","")
        if not key: continue
        rules[key]={"enabled":f"udp_en_{i}" in form,"name":form.get(f"udp_name_{i}",key).strip() or key}
    cfg["udp_messages"]=rules; save_cfg(cfg)
    # A change of UDP configuration should perform a fresh initial sync when
    # changed-only mode is active.
    try: (DATA/"udp_last_sent.json").unlink()
    except FileNotFoundError: pass

def save_control_settings():
    global cfg
    c=cfg.get("control",{}) if isinstance(cfg.get("control",{}),dict) else {}
    c["enabled"]="control_enabled" in form
    c["udp_listen_port"]=int(form.get("control_udp_listen_port",c.get("udp_listen_port",7001)))
    c["command_prefix"]=form.get("control_command_prefix",c.get("command_prefix","velux.cmd")).strip() or "velux.cmd"
    sender_ips=selected_sender_ips()
    if sender_ips is not None:
        c["allowed_senders"]=sender_ips
    cfg["control"]=c; save_cfg(cfg)

try:
    if action and (os.environ.get('REQUEST_METHOD', 'GET').upper() != 'POST' or form.get('ui_csrf') != HAP_CSRF):
        raise RuntimeError('Sicherheitsprüfung fehlgeschlagen. Seite neu laden und Aktion erneut ausführen.')
    if action in ('hap_backup_export', 'hap_backup_import', 'hap_archive_empty') and (os.environ.get('REQUEST_METHOD','GET').upper() != 'POST' or form.get('hap_csrf','') != HAP_CSRF):
        raise RuntimeError('Sicherheitsprüfung fehlgeschlagen. Seite neu laden und erneut versuchen.')
    if action=='hap_mapping_auto':
        current=load(DATA/'hap_device_mapping.json',{})
        actors=cloud_actors(load(state_file,{}))
        targets=hap_targets(load(DATA/'event_characteristics.json',[]))
        updated=auto_map(current,actors,targets,load(DATA/'event_accessory_metadata.json',[]))
        persist_auto_mapping(DATA/'hap_device_mapping.json',current,updated)
        message=f'Automatische Zuordnung geprüft: {len(updated)}/{len(actors)} eindeutig zugeordnet. Uneindeutige Geräte bleiben frei.'
        message_cls='okbox'; page='hap'
    elif action=='hap_mapping_save':
        st=load(state_file,{})
        actors=cloud_actors(st)
        n=int(form.get('hap_actor_count','-1'))
        if n!=len(actors) or n>100:
            raise RuntimeError('Geräteliste hat sich geändert. Bitte Seite neu laden.')
        assignments={}
        for i in range(n):
            key=form.get(f'hap_device_{i}','')
            if key in assignments: raise RuntimeError('Doppelter Geräteeintrag im Formular')
            assignments[key]=form.get(f'hap_target_{i}','')
        mapped=save_manual(DATA/'hap_device_mapping.json',st,load(DATA/'event_characteristics.json',[]),assignments)
        message=f'Gerätezuordnung gespeichert: {len(mapped)} Gerät(e). Der Eventstream und die Steuerung übernehmen die Zuordnung ohne Neustart.'
        message_cls='okbox'; page='hap'
    elif action=='hap_mapping_learn':
        st=load(state_file,{})
        key=form.get('hap_map_device','')
        if key not in cloud_actors(st): raise RuntimeError('Unbekanntes VELUX-Gerät')
        if not hap_targets(load(DATA/'event_characteristics.json',[])):
            raise RuntimeError('Keine beschreibbaren HAP-Geräte erkannt. Lokale Werte neu erkennen.')
        now=time.time()
        atomic_json(DATA/'hap_manual_learning.json',{'device_key':key,'started_at':int(now),
            'expires_at':int(now)+150,'observed_aids':{},'candidate_aids':[]})
        message='Lernmodus aktiviert (150 Sekunden). Bitte jetzt NUR diesen Rollladen über die VELUX-App bewegen, warten bis er fertig ist und die HomeKit-Seite neu laden. Es erfolgt keine automatische Zuordnung.'
        message_cls='okbox';page='hap'
    elif action=='hap_mapping_confirm':
        probe=load(DATA/'hap_manual_learning.json',{})
        now=time.time()
        if now>float(probe.get('expires_at',0) or 0):
            raise RuntimeError('Lernfenster abgelaufen. Lernmodus neu starten.')
        candidates=probe.get('candidate_aids',[])
        aid=form.get('hap_map_aid','')
        if not isinstance(candidates,list) or len(candidates)!=1 or aid!=str(candidates[0]):
            raise RuntimeError('HAP-Bewegung nicht eindeutig. Bitte Lernmodus wiederholen oder manuell zuordnen.')
        st=load(state_file,{})
        mapped=save_confirmed_candidate(DATA/'hap_device_mapping.json',st,load(DATA/'event_characteristics.json',[]),str(probe.get('device_key','')),aid)
        (DATA/'hap_manual_learning.json').unlink(missing_ok=True)
        message=f'Bewegung bestätigt: HAP-Accessory {aid} ist zugeordnet. Insgesamt {len(mapped)} Gerätezuordnung(en).'
        message_cls='okbox';page='hap'
    elif action=='hap_archive_empty':
        if form.get('hap_archive_confirm')!='yes':
            raise RuntimeError('Archivierung einer nachweislich leeren Datei nicht bestätigt')
        archive_empty(CFG/'homekit_aio_pairing.json')
        (DATA/'hap_verify.json').unlink(missing_ok=True)
        ev=cfg.get('eventstream') if isinstance(cfg.get('eventstream'),dict) else {}
        ev['enabled']=False
        cfg['eventstream']=ev
        save_cfg(cfg)
        try: subprocess.run([str(BIN/'event_watchdog.sh')],capture_output=True,text=True,timeout=10)
        except Exception: pass
        message='Leere lokale Kopplungsdatei gesichert. Gateway bleibt unverändert. Bei sf=0 weiterhin nicht neu koppeln; zunächst Backups prüfen.'
        message_cls='okbox'; page='hap'
    elif action=='hap_backup_export':
        result=run_hap_recovery('export',form.get('hap_backup_password',''))
        recovery_export_blob=result.get('backup','')
        recovery_export_id=result.get('device_id','')
        message='Verschlüsselte Sicherung erstellt. Den gesamten Text sicher ausserhalb des LoxBerry speichern und Passwort separat aufbewahren.'
        message_cls='okbox'; page='hap'
    elif action=='hap_backup_import':
        if form.get('hap_import_confirm')!='yes':
            raise RuntimeError('Wiederherstellung nicht ausdrücklich bestätigt')
        result=run_hap_recovery('import',form.get('hap_import_password',''),form.get('hap_backup_data','').strip())
        (DATA/'hap_verify.json').unlink(missing_ok=True)
        # A restored key is structurally valid, but still not authenticated.
        # Do not automatically start the Eventstream before verification.
        ev=cfg.get('eventstream') if isinstance(cfg.get('eventstream'),dict) else {}
        ev['enabled']=False
        cfg['eventstream']=ev
        save_cfg(cfg)
        message='Kopplungsdatei wiederhergestellt. Eventstream bleibt bis zur Verbindungsprüfung deaktiviert.' 
        message_cls='okbox'; page='hap'
    elif action=='hap_migrate_legacy':
        if form.get('hap_migrate_confirm') != 'yes':
            raise RuntimeError('Migration nicht ausdrücklich bestätigt')
        if inspect_hap_pair(CFG/'homekit_aio_pairing.json')['state']!='missing':
            raise RuntimeError('Neue Kopplungsdatei existiert bereits; keine Migration mit Überschreiben')
        from aio_bridge import command as hap_command
        result=hap_command('migrate',timeout=60)
        if not (isinstance(result,dict) and result.get('migrated') and result.get('verified')):
            raise RuntimeError('Migration konnte nicht authentifiziert abgeschlossen werden')
        ev=cfg.get('eventstream') if isinstance(cfg.get('eventstream'),dict) else {}
        ev['enabled']=False
        cfg['eventstream']=ev
        save_cfg(cfg)
        (DATA/'hap_verify.json').unlink(missing_ok=True)
        message='Alte HomeKit-Kopplung am Gateway authentifiziert und in neues Format übernommen. Alte Schlüsseldatei erhalten. Bitte HAP-Verbindung verifizieren und dann Eventstream prüfen.'
        message_cls='okbox'; page='hap'
    elif action=='hap_recover_emergency':
        if form.get('hap_recover_confirm') != 'yes':
            raise RuntimeError('Wiederherstellung nicht ausdrücklich bestätigt')
        if inspect_hap_pair(CFG/'homekit_aio_pairing.json')['state']!='missing':
            raise RuntimeError('Vorhandene Kopplungsdatei wird nicht überschrieben')
        from aio_bridge import command as hap_command
        result=hap_command('recover',timeout=60)
        if not (isinstance(result,dict) and result.get('recovered') and result.get('verified')):
            raise RuntimeError('Wiederherstellung konnte nicht authentifiziert werden')
        ev=cfg.get('eventstream') if isinstance(cfg.get('eventstream'),dict) else {}
        ev['enabled']=False
        cfg['eventstream']=ev
        save_cfg(cfg)
        (DATA/'hap_verify.json').unlink(missing_ok=True)
        message='HomeKit-Notfallschlüssel authentifiziert und sicher wiederhergestellt. Bitte anschliessend HAP-Verbindung verifizieren und lokale Werte neu erkennen.'
        message_cls='okbox'; page='hap'
    elif action=='hap_verify':
        pair_file=CFG/'homekit_aio_pairing.json'
        store=inspect_hap_pair(pair_file)
        if store['state']!='plausible':
            raise RuntimeError('HAP-Verbindung kann nicht geprüft werden: '+store['reason'])
        env=os.environ.copy(); env.update({'LBPCONFIGDIR':str(CFG),'LBPDATADIR':str(DATA),'LBPLOGDIR':str(LOG)})
        # Verify authenticated HAP access, independently of event subscriptions
        # or the event-capable characteristic discovery.
        from aio_bridge import command as hap_command
        try:
            raw=hap_command('accessories',timeout=85)
        except Exception as exc:
            raise RuntimeError('HAP-Schlüssel vorhanden, aber Gateway-Authentifizierung fehlgeschlagen (' + type(exc).__name__ + '). Keine Schlüssel löschen oder erneut koppeln.') from exc
        if not isinstance(raw,list) or not raw:
            raise RuntimeError('HAP hat keine Zubehördaten geliefert; Authentifizierung nicht bestätigt')
        pair_stat=pair_file.stat()
        report={'checked_at':int(time.time()),'credentials_verified':True,'accessories_received':True,'event_values':len(raw),'pair_mtime_ns':pair_stat.st_mtime_ns,'pair_size':pair_stat.st_size}
        target=DATA/'hap_verify.json'; temp=target.with_suffix('.tmp')
        temp.write_text(json.dumps(report),encoding='utf-8'); os.chmod(temp,0o600); os.replace(temp,target)
        message=f'HomeKit-Kopplung authentifiziert: {len(raw)} HAP-Accessory(s) gelesen.'
        message_cls='okbox'; page='hap'
    elif action=="save_settings":
        save_main_settings()
        try: subprocess.run([str(BIN/"event_watchdog.sh")],capture_output=True,text=True,timeout=10)
        except Exception: pass
        message="Einstellungen gespeichert."; message_cls="okbox"; page="settings"
    elif action=="save_udp": save_udp_settings(); message="UDP-Messages gespeichert."; message_cls="okbox"; page="udp"
    elif action in ("udp_all_on","udp_all_off"):
        vals=state.get("values",{}) if isinstance(state.get("values",{}),dict) else {}
        rules=cfg.get("udp_messages",{}) if isinstance(cfg.get("udp_messages",{}),dict) else {}
        enabled=(action=="udp_all_on")
        for key in vals:
            old=rules.get(key,{}) if isinstance(rules.get(key,{}),dict) else {}
            rules[key]={"enabled":enabled,"name":old.get("name") or key}
        cfg["udp_messages"]=rules; save_cfg(cfg)
        try: (DATA/"udp_last_sent.json").unlink()
        except FileNotFoundError: pass
        message=("Alle erkannten UDP-Werte aktiviert." if enabled else "Alle erkannten UDP-Werte deaktiviert.")
        message_cls="okbox"; page="udp"
    elif action=="save_control":
        save_control_settings()
        try:
            subprocess.run([str(BIN/"control_watchdog.sh")],capture_output=True,text=True,timeout=10)
        except Exception:
            pass
        message="Steuerungseinstellungen gespeichert."; message_cls="okbox"; page="control"
    elif action=="toggle_plugin":
        cfg["plugin_enabled"]=not bool(cfg.get("plugin_enabled",True))
        save_cfg(cfg)
        try:
            subprocess.run([str(BIN/"control_watchdog.sh")],capture_output=True,text=True,timeout=10)
        except Exception:
            pass
        message=("Plugin aktiviert." if cfg["plugin_enabled"] else "Plugin deaktiviert.")
        message_cls="okbox"; page="status"
    elif action=="udp_selftest":
        try:
            sent=udp_selftest()
            rx_state=load(rx_state_file,{})
            if rx_state.get("text")==sent:
                message="UDP-Listener Selbsttest OK: Paket wurde lokal empfangen."; message_cls="okbox"
            else:
                message="UDP-Listener Selbsttest fehlgeschlagen: Listener/Port empfängt das Testpaket nicht."; message_cls="badbox"
        except Exception as e:
            message=f"UDP-Listener Selbsttest fehlgeschlagen: {e}"; message_cls="badbox"
        page="control"
    elif action=="event_pairing_audit":
        env=os.environ.copy(); env.update({"LBPCONFIGDIR":str(CFG),"LBPDATADIR":str(DATA)})
        try:
            result=subprocess.run([sys.executable,str(BIN/"pairing_audit.py")],capture_output=True,text=True,timeout=12,env=env)
            if result.returncode: raise RuntimeError("Prüfung konnte nicht abgeschlossen werden")
            report=json.loads(result.stdout)
            message="Kopplungsprüfung abgeschlossen: "+str(report.get("assessment",""))
            message_cls="okbox"
        except (OSError,ValueError,RuntimeError,subprocess.TimeoutExpired) as e:
            message="Kopplungsprüfung fehlgeschlagen: "+type(e).__name__; message_cls="badbox"
        page="hap"
    elif action=="event_diagnose":
        env=os.environ.copy(); env.update({"LBPCONFIGDIR":str(CFG),"LBPDATADIR":str(DATA),"LBPLOGDIR":str(LOG)})
        known_gateway_ip=str((cfg.get("signing",{}) if isinstance(cfg.get("signing",{}),dict) else {}).get("gateway_ip","") or "").strip()
        cmd=[sys.executable,str(BIN/"event_setup.py"),"diagnose"]
        if known_gateway_ip: cmd += ["--host",known_gateway_ip]
        try:
            r=subprocess.run(cmd,capture_output=True,text=True,timeout=50,env=env)
            result=json.loads(r.stdout.strip() or '{}')
            if r.returncode==0 and isinstance(result,dict):
                log('HAP DIAGNOSE -> mDNS=' + ('OK' if result.get('mdns_ok') else str(result.get('mdns_error','nicht verfügbar'))) +
                    '; TCP=' + ('OK' if result.get('tcp_reachable') else 'nicht bestätigt') +
                    '; Authentifiziert=' + ('ja' if result.get('authenticated') else 'nicht separat geprüft oder fehlgeschlagen'))
                status=result.get('pairing',{})
                if result.get('mdns_ok'):
                    message=("Gateway-Diagnose abgeschlossen: " + str(status.get('label','Status unbekannt')) +
                        ("; TCP erreichbar." if result.get('tcp_reachable') else "; TCP nicht erreichbar: "+str(result.get('tcp_error','unbekannt'))))
                    message_cls='okbox' if result.get('tcp_reachable') else 'badbox'
                elif result.get('authenticated'):
                    message=("HomeKit-Kopplung weiterhin authentifiziert ("+str(result.get('authenticated_accessories',0))+
                        " Accessories). mDNS-Gateway-Erkennung derzeit nicht möglich; Diagnose eingeschränkt, kein neues Pairing erforderlich.")
                    message_cls='warnbox'
                else:
                    message=("Gateway-Diagnose nicht abgeschlossen: mDNS: "+str(result.get('mdns_error') or 'unbekannt')+
                        "; bestehende HAP-Kopplung: "+str(result.get('authentication_error') or 'nicht bestätigt')+
                        ". Bitte weder Reset noch neue Kopplung ausführen.")
                    message_cls='badbox'
            else:
                message='Gateway-Diagnose fehlgeschlagen: '+str(result.get('error') if isinstance(result,dict) else r.stderr.strip()); message_cls='badbox'
        except (subprocess.TimeoutExpired,ValueError, OSError) as exc:
            message='Gateway-Diagnose fehlgeschlagen: '+type(exc).__name__+'; bestehende Kopplung nicht verändern.'; message_cls='badbox'
        page='hap'
    elif action=="event_reinit":
        env=os.environ.copy(); env.update({"LBPCONFIGDIR":str(CFG),"LBPDATADIR":str(DATA),"LBPLOGDIR":str(LOG)})
        r=subprocess.run([sys.executable,str(BIN/"event_setup.py"),"accessories"],capture_output=True,text=True,timeout=60,env=env)
        try: result=json.loads(r.stdout.strip() or "[]")
        except Exception: result=[]
        if r.returncode==0 and isinstance(result,list) and result:
            ev=cfg.get("eventstream",{}) if isinstance(cfg.get("eventstream",{}),dict) else {}
            ev["enabled"]=True; ev["mode"]="production"; cfg["eventstream"]=ev; save_cfg(cfg)
            try:
                pid=(DATA/"event_listener.pid")
                if pid.exists():
                    oldpid=int(pid.read_text().strip()); os.kill(oldpid,15); time.sleep(1)
            except Exception: pass
            try: subprocess.run([str(BIN/"event_watchdog.sh")],capture_output=True,text=True,timeout=10)
            except Exception: pass
            message=f"Eventstream neu initialisiert: {len(result)} Event-Werte eingerichtet."; message_cls="okbox"
        else:
            message="Eventstream konnte nicht neu initialisiert werden: "+str((result.get("error") if isinstance(result,dict) else "") or r.stderr.strip() or r.stdout.strip() or r.returncode); message_cls="badbox"
        page="settings"
    elif action=="event_pair":
        ev=cfg.get("eventstream",{}) if isinstance(cfg.get("eventstream",{}),dict) else {}
        env=os.environ.copy(); env.update({"LBPCONFIGDIR":str(CFG),"LBPDATADIR":str(DATA),"LBPLOGDIR":str(LOG)})
        cmd=[sys.executable,str(BIN/"event_setup.py"),"pair"]
        known_gateway_ip=str((cfg.get("signing",{}) if isinstance(cfg.get("signing",{}),dict) else {}).get("gateway_ip","") or "").strip()
        if known_gateway_ip:
            cmd += ["--host",known_gateway_ip]
        cmd += ["--code-stdin","--port",form.get("event_hap_port",str(ev.get("port",5001) or 5001)).strip()]
        r=subprocess.run(cmd,capture_output=True,text=True,timeout=120,env=env,input=form.get("event_homekit_code","").strip()+"\n")
        try: result=json.loads(r.stdout.strip() or "{}")
        except: result={}
        if r.returncode==0:
            ev=cfg.get("eventstream",{}) if isinstance(cfg.get("eventstream",{}),dict) else {}
            try: ev["port"]=int(result.get("gateway",{}).get("port") or form.get("event_hap_port",ev.get("port",5001)) or 5001)
            except (TypeError,ValueError): ev["port"]=5001
            # Never launch a stream with stale characteristic IDs from a previous controller.
            ev["enabled"]=False
            ev["mode"]="production"
            cfg["eventstream"]=ev; save_cfg(cfg)
            # A fresh HAP pairing may expose a different gateway/accessory AID layout.
            # Never carry learned mappings across a new pairing.
            for stale in (DATA/"hap_device_mapping.json", DATA/"hap_mapping_pending.json"):
                try: stale.unlink()
                except FileNotFoundError: pass
                except Exception as e: log(f"HAP MAP RESET WARNUNG: {stale.name}: {e}")
            log("HAP MAP RESET -> neue HAP-Kopplung; gelernte AID-Zuordnungen wurden verworfen")
            # Productive setup: after Pair-Setup, determine event-capable
            # characteristics automatically. This replaces the former
            # diagnostic "Event-Werte lesen" button.
            scan=subprocess.run([sys.executable,str(BIN/"event_setup.py"),"accessories"],capture_output=True,text=True,timeout=60,env=env)
            try: scan_result=json.loads(scan.stdout.strip() or "[]")
            except Exception: scan_result=[]
            if scan.returncode!=0 or not isinstance(scan_result,list) or not scan_result:
                message="HAP-Kopplung erfolgreich, aber Event-Characteristics konnten nicht automatisch eingerichtet werden: "+(scan.stderr.strip() or scan.stdout.strip() or "keine eventfähigen Werte gefunden")
                message_cls="badbox"
            else:
                ev["enabled"]=True; cfg["eventstream"]=ev; save_cfg(cfg)
                try: subprocess.run([str(BIN/"event_watchdog.sh")],capture_output=True,text=True,timeout=10)
                except Exception: pass
                message=f"Lokales HAP/Eventstream-Pairing erfolgreich. {len(scan_result)} Event-Werte eingerichtet. Der HomeKit-Code wurde nicht gespeichert."
                message_cls="okbox"
        else: message="Eventstream-Aktion fehlgeschlagen: "+str(result.get("error") or r.stderr.strip() or r.stdout.strip() or r.returncode); message_cls="badbox"
        page="settings"
    elif action in ("pair_gateway_prepare","pair_gateway_fetch"):
        host=form.get("gateway_ip","").strip()
        gateway_id=form.get("gateway_id","").strip()
        mode="prepare" if action=="pair_gateway_prepare" else "fetch"
        if mode=="prepare" and not host:
            message="Gateway-IP fehlt."; message_cls="badbox"; page="settings"
        else:
            env=os.environ.copy(); env.update({"LBPCONFIGDIR":str(CFG),"LBPDATADIR":str(DATA),"LBPLOGDIR":str(LOG)})
            cmd=[sys.executable,str(BIN/"gateway_pair.py"),"--mode",mode]
            if mode=="prepare":
                cmd+=["--host",host]
                if gateway_id: cmd+=["--gateway-id",gateway_id]
            r=subprocess.run(cmd,capture_output=True,text=True,timeout=60,env=env)
            cfg=load(config_file,cfg)
            if r.returncode==0 and mode=="prepare":
                message="Gateway vorbereitet. Bitte jetzt die Pairing-Taste am VELUX Gateway drücken und danach 'Taste gedrückt – Schlüssel abrufen' wählen. Der vorhandene Signierschlüssel bleibt bis zum vollständigen Erfolg erhalten."; message_cls="okbox"
            elif r.returncode==0:
                message="Gateway erfolgreich gekoppelt. Neuer Signierschlüssel wurde vollständig abgerufen und gespeichert."; message_cls="okbox"
            else:
                try: err=json.loads(r.stdout.strip()).get("error")
                except: err=None
                message="Gateway-Kopplung fehlgeschlagen: "+(err or r.stderr.strip() or r.stdout.strip() or f"Code {r.returncode}"); message_cls="badbox"
            page="settings"
    elif action=="control_automation":
        r=run_control("velux_active","automation","1")
        control_state=load(control_state_file,{})
        if r.returncode==0:
            message="VELUX ACTIVE Automatisierung aktiviert."
            message_cls="okbox"
        else:
            # Prefer the subprocess error. control_state may still contain an older command
            # if control_cli failed before it could write a new state.
            detail=(r.stderr.strip() or r.stdout.strip() or control_state.get("result") or f"Code {r.returncode}")
            message="Automatisierung konnte nicht aktiviert werden: "+detail
            message_cls="badbox"
        page="control"
    elif action in ("control_open","control_close","control_stop","control_position"):
        device=form.get("control_device","").strip()
        cmd={"control_open":"open","control_close":"close","control_stop":"stop","control_position":"position"}[action]
        value=form.get("control_value","1") if cmd=="position" else "1"
        r=run_control(device,cmd,value)
        control_state=load(control_state_file,{})
        rx_state=load(rx_state_file,{})
        if r.returncode==0:
            message=f"Steuerbefehl erfolgreich: {control_state.get('device',device)} – {cmd}={value} – {control_state.get('result','OK')}"
            message_cls="okbox"
        else:
            message="Steuerbefehl fehlgeschlagen: "+(control_state.get("result") or r.stderr.strip() or r.stdout.strip() or f"Code {r.returncode}")
            message_cls="badbox"
        page="control"
    elif action in ("fetch","relogin"):
        r=run_worker(action=="relogin"); state=load(state_file,{})
        if r.returncode==0: message=f"VELUX Abruf erfolgreich: {len(state.get('devices',[]))} Gerät(e), {len(state.get('values',{}))} Wert(e), UDP={state.get('udp_messages',0)}."; message_cls="okbox"
        else: message="VELUX Abruf fehlgeschlagen: "+(load(run_file,{}).get("error") or state.get("error") or r.stderr.strip() or f"Worker Code {r.returncode}"); message_cls="badbox"
        page="status"
except Exception as e:
    message=f"Aktion fehlgeschlagen: {type(e).__name__}: {e}"; message_cls="badbox"

state=overlay_local_display(load(state_file,{}),cfg)
run_state=load(run_file,{})
scheduler_last_success=0
try:
    _raw=scheduler_success_file.read_text(encoding="utf-8").strip()
    scheduler_last_success=int(_raw) if _raw.isdigit() else 0
except Exception:
    scheduler_last_success=0
control_state=load(control_state_file,{})
rx_state=load(rx_state_file,{})
try: log_lines=log_file.read_text(encoding="utf-8",errors="replace").splitlines()[-250:]
except: log_lines=[]
def checked(v):return "checked" if v else ""
def nav(name,label):return f'<a class="nav {"active" if page==name else ""}" href="?page={name}">{label}</a>'

print(f'''<style>
*{{box-sizing:border-box}}
.wrap{{max-width:1180px;margin:18px auto;padding:0 12px;color:#222}}
.hero{{background:#ef7d00!important;background-image:none!important;color:#fff!important;padding:18px 22px;border-radius:10px;display:flex;align-items:center;gap:16px;box-shadow:none!important;filter:none!important}}
.hero img{{width:54px;height:54px;flex:0 0 auto}}
.hero,.hero *,h1,h2,h3,h4,h5,h6{{text-shadow:none!important;filter:none!important}}
.hero h1{{margin:0;color:#fff!important;font-size:28px;line-height:1.2}}
.hero h1 small{{color:#fff!important;font-size:.58em;font-weight:600;white-space:nowrap}}
.tabs{{display:flex;gap:7px;flex-wrap:wrap;margin:14px 0}}
.nav,.nav:link,.nav:visited{{padding:10px 15px;background:#e9edf0!important;background-image:none!important;color:#223!important;text-decoration:none!important;border:1px solid #c5ccd2!important;border-radius:7px;font-weight:700;text-shadow:none!important;box-shadow:none!important;filter:none!important}}
.nav:hover,.nav:focus{{background:#dfe5e9!important;color:#17212a!important}}
.nav.active,.nav.active:link,.nav.active:visited,.nav.active:hover,.nav.active:focus,.nav.active:active{{background:#34495e!important;background-image:none!important;color:#fff!important;border-color:#263746!important;text-shadow:none!important;box-shadow:none!important;filter:none!important;outline:none!important}}
.card{{background:#fff;color:#222;padding:18px;border-radius:10px;margin:12px 0;box-shadow:0 1px 7px #0001;overflow:hidden}}
.card h2{{margin-top:0;font-size:21px}}
.section-head{{display:flex;align-items:flex-start;justify-content:space-between;gap:12px;flex-wrap:wrap;margin-bottom:12px}}
.section-head h2{{margin:0}}
.grid{{display:grid;grid-template-columns:repeat(auto-fit,minmax(230px,1fr));gap:14px}}
.field{{min-width:0}}
label{{display:block;font-weight:700;margin:0 0 5px}}
input[type=text],input[type=password],input[type=number],select{{width:100%;max-width:100%;padding:10px;border:1px solid #ccd2d8;border-radius:6px;background:#fff!important;color:#222!important;min-height:42px}}
input[type=checkbox]{{width:20px;height:20px;flex:0 0 20px}}
.btn,.btn:link,.btn:visited{{appearance:none!important;-webkit-appearance:none!important;background-image:none!important;border:1px solid transparent!important;border-radius:7px!important;padding:10px 16px!important;font-weight:700!important;cursor:pointer;margin:3px;line-height:1.25;text-decoration:none!important;text-shadow:none!important;box-shadow:none!important;filter:none!important;min-height:42px}}
.btn.primary{{background:#ef7d00!important;color:#fff!important;border-color:#c96700!important}}
.btn.secondary{{background:#34495e!important;color:#fff!important;border-color:#263746!important}}
.btn.ghost{{background:#e9edf0!important;color:#1f2d38!important;border-color:#bfc7ce!important}}
.btn.up{{background:#16833b!important;color:#fff!important;border-color:#10642d!important}}
.btn.stop{{background:#b77900!important;color:#fff!important;border-color:#8f5e00!important}}
.btn.down{{background:#c0392b!important;color:#fff!important;border-color:#922b21!important}}
.btn:hover{{opacity:.92}} .btn:focus{{outline:3px solid rgba(52,73,94,.25)!important;outline-offset:2px}} .btn:active,.btn.active{{transform:none!important}} .btn:disabled{{opacity:.55;cursor:not-allowed}}
.ok{{color:#16833b}}.bad{{color:#c0392b}}
.okbox{{background:#eaf7ee!important;color:#183b23!important;border-left:5px solid #16833b;padding:12px}}
.badbox{{background:#fdeeee!important;color:#4d1712!important;border-left:5px solid #c0392b;padding:12px}}
.warnbox{{background:#fff4dd!important;color:#6b4700!important;border-left:5px solid #b77900;padding:12px}}
.muted{{color:#667;font-size:13px}} .badge{{display:inline-block;padding:3px 8px;border-radius:15px;background:#eef1f3;color:#27333d;font-size:12px}}
.statusbar{{display:flex;gap:8px;flex-wrap:wrap;margin:10px 0 14px}}
.statuspill{{display:inline-flex;align-items:center;gap:6px;padding:7px 10px;border-radius:999px;background:#eef1f3;color:#27333d;font-weight:700;font-size:13px}}
.statuspill.on{{background:#eaf7ee;color:#17612e}} .statuspill.off{{background:#f3f3f3;color:#666}} .statuspill.warn{{background:#fff4dd;color:#805500}}
.switchline{{display:flex;gap:9px;align-items:flex-start;font-weight:700;margin:7px 0}}
.setting-row{{display:flex;gap:14px;align-items:center;justify-content:space-between;padding:11px 0;border-bottom:1px solid #eef0f2}} .setting-row:last-child{{border-bottom:0}} .setting-main{{min-width:0;flex:1}} .setting-main b{{display:block}} .setting-control{{min-width:190px;max-width:320px;flex:0 0 38%}} .setting-control input,.setting-control select{{margin:0!important}}
.compact-grid{{display:grid;grid-template-columns:repeat(2,minmax(0,1fr));gap:12px}} .subcard{{border:1px solid #e4e8eb;border-radius:8px;padding:12px;background:#fafbfc}} .subcard h3{{margin:0 0 8px;font-size:15px;text-shadow:none!important}} details.advanced{{margin-top:12px;border-top:1px solid #e8ebed;padding-top:10px}} details.advanced summary{{cursor:pointer;font-weight:700;color:#34495e}}
.help{{margin-top:5px;color:#667;font-size:13px;line-height:1.35}}
.udpname{{min-width:0}} .ctrlrow{{display:flex;gap:7px;align-items:center;flex-wrap:wrap}} .ctrlrow input[type=number]{{width:90px}}
table.responsive{{width:100%;border-collapse:collapse;table-layout:fixed}} table.responsive th,table.responsive td{{padding:9px;border-bottom:1px solid #eee;text-align:left;vertical-align:middle;overflow-wrap:anywhere}}
table.responsive th:first-child{{width:90px}} table.responsive code{{overflow-wrap:anywhere;word-break:break-word}}
.udp-table{{table-layout:auto!important}}
.udp-table th:nth-child(1),.udp-table td:nth-child(1){{width:84px!important;min-width:84px!important;max-width:84px!important}}
.udp-table th:nth-child(2),.udp-table td:nth-child(2){{width:34%}}
.udp-table th:nth-child(3),.udp-table td:nth-child(3){{width:110px;min-width:90px}}
.udp-table th:nth-child(4),.udp-table td:nth-child(4){{width:auto}}
.udp-table td{{vertical-align:middle}}
.udp-table .udpname{{width:100%;box-sizing:border-box;min-width:180px}}
.udp-table th:first-child,.udp-table td:first-child{{text-align:center!important}}
.udp-check{{display:flex!important;align-items:center!important;justify-content:center!important;width:100%!important;min-height:32px!important;cursor:pointer!important;margin:0!important}}
/* Native checkbox; jQuery Mobile must not add its own checkbox widget. */
.udp-table .udp-checkbox{{appearance:auto!important;-webkit-appearance:checkbox!important;accent-color:#176a39!important;display:inline-block!important;position:static!important;opacity:1!important;visibility:visible!important;pointer-events:auto!important;width:24px!important;height:24px!important;min-width:24px!important;min-height:24px!important;margin:0!important;padding:0!important;transform:none!important;box-shadow:none!important;outline-offset:3px!important}}
.udp-table .udp-checkbox:checked:after{{content:none!important;display:none!important}}
.udp-table .udp-checkbox:focus-visible{{outline:3px solid #ef7d00!important}}

.udp-key{{display:block;margin-top:4px;color:#66727c;font-size:12px;word-break:break-all}}
.udp-current{{white-space:nowrap}}

.current-values-table{{table-layout:auto!important}}
.current-values-table th:nth-child(1),.current-values-table td:nth-child(1){{width:42%!important}}
.current-values-table th:nth-child(2),.current-values-table td:nth-child(2){{width:18%!important;min-width:120px!important;white-space:nowrap!important}}
.current-values-table th:nth-child(3),.current-values-table td:nth-child(3){{width:40%!important}}
.current-values-table td{{vertical-align:middle!important}}
.current-values-table td:nth-child(1) b{{display:block;line-height:1.3}}
.current-values-table code{{display:block;font-size:12px;line-height:1.35;color:#66727c;word-break:break-word;overflow-wrap:anywhere}}

code{{font-size:12px;overflow-wrap:anywhere}} pre{{white-space:pre-wrap;word-break:break-word;background:#111;color:#eee;padding:12px;border-radius:7px;max-height:520px;overflow:auto;font-size:12px;line-height:1.45}}
.actions{{display:flex;gap:8px;flex-wrap:wrap;align-items:center}}
@media(max-width:700px){{
 .wrap{{margin:8px auto;padding:0 7px}} .hero{{padding:13px 14px;gap:10px;border-radius:8px}} .hero img{{width:42px;height:42px}} .hero h1{{font-size:20px}} .hero h1 small{{display:block;font-size:12px;margin-top:3px}} .hero div>div{{font-size:12px}}
 .tabs{{display:grid;grid-template-columns:repeat(2,minmax(0,1fr));gap:6px;margin:9px 0}} .nav,.nav:link,.nav:visited{{padding:10px 8px;text-align:center;font-size:13px}}
 .card{{padding:13px;margin:9px 0;border-radius:8px}} .card h2{{font-size:18px}} .grid,.compact-grid{{grid-template-columns:1fr;gap:11px}} .section-head{{display:block}} .setting-row{{display:block}} .setting-control{{min-width:0;max-width:none;margin-top:8px}}
 .actions{{display:grid;grid-template-columns:1fr;gap:6px}} .actions .btn,.card>form>.btn{{width:100%;margin:0}} .btn{{margin:2px 0}}
 table.responsive,table.responsive tbody,table.responsive tr,table.responsive td{{display:block;width:100%}} table.responsive thead{{display:none}} table.responsive tr{{border:1px solid #e1e5e8;border-radius:8px;margin:10px 0;padding:4px 10px;background:#fff}} table.responsive td{{border:0;border-bottom:1px solid #f0f1f2;padding:8px 0;display:grid;grid-template-columns:minmax(92px,34%) 1fr;gap:8px;align-items:start}} table.responsive td:last-child{{border-bottom:0}} table.responsive td:before{{content:attr(data-label);font-weight:700;color:#56616b}}
 .udp-table{{table-layout:auto!important}} .udp-table .udpname{{width:100%!important;min-width:0}} .udp-current{{white-space:normal}} .udpname{{width:100%!important}} .ctrlrow{{display:grid;grid-template-columns:repeat(3,1fr);width:100%}} .ctrlrow input[type=number]{{width:100%;grid-column:1/-1}} .ctrlrow .secondary{{grid-column:1/-1}} .statusbar{{gap:5px}} .statuspill{{font-size:12px;padding:6px 8px}} pre{{max-height:65vh;font-size:11px}}
}}
@media(max-width:390px){{.tabs{{grid-template-columns:1fr}} .hero h1{{font-size:18px}}}}

 @media(max-width:700px){{
   .udp-table,.udp-table tbody{{display:block!important;width:100%!important}}
   .udp-table thead{{display:none!important}}
   .udp-table tr{{display:grid!important;grid-template-columns:42px minmax(0,1fr)!important;gap:10px 12px!important;border:1px solid #e1e5e8!important;border-radius:10px!important;margin:10px 0!important;padding:12px!important;background:#fff!important;width:100%!important;box-sizing:border-box!important}}
   .udp-table td{{display:block!important;width:100%!important;min-width:0!important;max-width:none!important;border:0!important;padding:0!important;text-align:left!important;overflow-wrap:anywhere!important}}
   .udp-table td:before{{display:none!important;content:none!important}}
   .udp-table td:nth-child(1){{grid-column:1!important;grid-row:1!important;display:flex!important;align-items:center!important;justify-content:center!important;width:42px!important;padding:0!important}}
   .udp-table td:nth-child(2){{grid-column:2!important;grid-row:1!important;min-width:0!important}}
   .udp-table td:nth-child(3){{grid-column:1 / -1!important;grid-row:2!important;padding-top:8px!important;border-top:1px solid #f0f1f2!important}}
   .udp-table td:nth-child(4){{grid-column:1 / -1!important;grid-row:3!important;padding-top:6px!important}}
   .udp-table td:nth-child(5){{grid-column:1 / -1!important;grid-row:4!important;padding-top:8px!important;border-top:1px solid #f0f1f2!important}}
   .udp-table td:nth-child(n+3):before{{display:block!important;content:attr(data-label)!important;font-weight:700!important;color:#56616b!important;margin-bottom:5px!important;font-size:13px!important}}
   .udp-table .udpname{{width:100%!important;min-width:0!important;font-size:16px!important}}
   .udp-table .udp-key{{font-size:11px!important;line-height:1.3!important}}
   .udp-table .udp-checkbox{{width:24px!important;height:24px!important;min-width:24px!important;min-height:24px!important}}
 }}


 @media(max-width:700px){{
   .current-values-table td{{width:100%!important;min-width:0!important;max-width:none!important;white-space:normal!important}}
   .current-values-table td:nth-child(2){{font-size:16px!important;font-weight:700!important}}
   .current-values-table code{{font-size:11px!important}}
 }}


 @media(max-width:700px){{
   .current-values-table,.current-values-table tbody{{display:block!important;width:100%!important}}
   .current-values-table thead{{display:none!important}}
   .current-values-table tr{{display:block!important;border:1px solid #e1e5e8!important;border-radius:10px!important;margin:10px 0!important;padding:12px!important;background:#fff!important;width:100%!important;box-sizing:border-box!important}}
   .current-values-table td{{display:block!important;width:100%!important;min-width:0!important;max-width:none!important;border:0!important;padding:0!important;text-align:left!important;white-space:normal!important}}
   .current-values-table td:before{{display:none!important;content:none!important}}
   .current-values-table td:nth-child(1){{font-size:16px!important;font-weight:700!important;line-height:1.35!important}}
   .current-values-table td:nth-child(2){{margin-top:8px!important;padding:8px 0!important;border-top:1px solid #f0f1f2!important;font-size:19px!important;font-weight:700!important;line-height:1.25!important}}
   .current-values-table td:nth-child(2):before{{display:inline!important;content:"Aktuell: "!important;font-size:13px!important;font-weight:700!important;color:#66727c!important}}
   .current-values-table td:nth-child(3){{margin-top:2px!important;padding-top:7px!important}}
   .current-values-table td:nth-child(3):before{{display:block!important;content:"VELUX Schlüssel"!important;font-size:12px!important;font-weight:700!important;color:#66727c!important;margin-bottom:3px!important}}
   .current-values-table code{{font-size:11px!important;line-height:1.3!important;word-break:break-all!important;overflow-wrap:anywhere!important;color:#66727c!important}}
 }}

</style>
<div class="wrap"><div class="hero"><img src="icon_128.png" alt="VELUX Active Connect"><div><h1>VELUX Active Connect <small>{esc(VERSION)}</small></h1><div>VELUX ACTIVE / App Control → LoxBerry → Loxone</div></div></div>
<div class="tabs">{nav('status','Status')}{nav('settings','Einstellungen')}{nav('hap','HomeKit')}{nav('udp','UDP Messages')}{nav('control','Steuerung')}{nav('log','Log')}</div>''')
if message: print(f'<div class="card {message_cls}"><b>{esc(message)}</b></div>')

if page=="settings":
    c=cfg.get("control",{}) if isinstance(cfg.get("control",{}),dict) else {}
    signing=cfg.get("signing",{}) if isinstance(cfg.get("signing",{}),dict) else {}
    gateways=[d for d in state.get("devices",[]) if str(d.get("type","")).upper()=="NXG"]
    print('<form method="post"><input type="hidden" name="page" value="settings">')
    print('<div class="card"><div class="section-head"><div><h2>VELUX Cloud</h2><div class="muted">Cloud-Anmeldung und regelmäßiger Datenabruf über VELUX ACTIVE / App Control. Das Passwortfeld bleibt beim Speichern unverändert, wenn es leer ist.</div></div></div><div class="grid">')
    print(f'<div class="field"><label>E-Mail</label><input type="text" name="email" value="{esc(cfg.get("email",""))}" autocomplete="username"></div>')
    print('<div class="field"><label>Passwort</label><input type="password" name="password" placeholder="Gespeichertes Passwort unverändert lassen" autocomplete="current-password"></div></div></div>')
    print('<div class="card"><h2>Abruf & Plugin</h2><div class="grid">')
    print(f'<div class="field"><label>Abrufintervall</label><input type="number" min="1" name="poll_interval_minutes" value="{esc(cfg.get("poll_interval_minutes",3))}"><div class="help">Intervall in Minuten. Der Scheduler prüft jede Minute, ob ein Abruf fällig ist.<br><strong>Empfehlung: mindestens 3 Minuten.</strong> Kürzere Abrufintervalle können bei VELUX-Gateways zu unvollständigen API-Antworten, temporären Verbindungsproblemen und Störungen bei Steuerbefehlen führen. Für einen stabilen Betrieb werden <strong>3 Minuten oder länger</strong> empfohlen.</div></div>')
    print(f'<div class="field"><label>Pluginstatus</label><div class="statuspill {"on" if cfg.get("plugin_enabled",True) else "off"}">{"Aktiv" if cfg.get("plugin_enabled",True) else "Inaktiv"}</div><div class="help">Aktivieren/Deaktivieren erfolgt auf der Statusseite.</div></div></div></div>')
    print('<div class="card"><h2>Cloud-Steuerung · Gateway-Kopplung</h2>')
    try:
        dep=subprocess.run([sys.executable,"-c","import cryptography; print(cryptography.__version__)"],capture_output=True,text=True,timeout=5)
        crypto_ok=dep.returncode==0
        print(f'<div class="statusbar"><span class="statuspill {"on" if crypto_ok else "off"}">Kryptografie: {"bereit" if crypto_ok else "fehlt"}</span><span class="statuspill {"on" if signing.get("sign_key_id") and signing.get("hash_sign_key") else "off"}">Gateway: {"gekoppelt" if signing.get("sign_key_id") and signing.get("hash_sign_key") else "nicht gekoppelt"}</span></div>')
    except Exception:
        print('<div class="statuspill off">Kryptografie: Prüfung fehlgeschlagen</div>')
    if signing.get("sign_key_id") and signing.get("hash_sign_key"):
        print(f'<p><b>Gateway-ID:</b> <code>{esc(signing.get("gateway_id",""))}</code><br><b>Gateway-IP:</b> {esc(signing.get("gateway_ip",""))}<br><b>Gekoppelt:</b> {esc(fmt_ts(signing.get("paired_at")))}</p>')
    print('<div class="grid">')
    print(f'<div class="field"><label>Gateway-IP</label><input type="text" name="gateway_ip" value="{esc(signing.get("gateway_ip",""))}" placeholder="192.168.1.x"></div>')
    print('<div class="field"><label>Gateway</label><select name="gateway_id">')
    if gateways:
        for g in gateways:
            sel=' selected' if g.get("id")==signing.get("gateway_id") else ''
            print(f'<option value="{esc(g.get("id"))}"{sel}>{esc(g.get("name"))} – {esc(g.get("id"))}</option>')
    else: print('<option value="">Kein NXG-Gateway erkannt</option>')
    print('</select></div></div><div class="help"><b>Teil der VELUX Cloud-Steuerung.</b> Die Kopplung wird für signierte Cloud-Befehle und den Cloud-Fallback benötigt.<br>Zweistufige Kopplung: Zuerst bereitet die VELUX-Cloud das Gateway vor. Danach die Pairing-Taste am Gateway drücken und erst anschließend den Signierschlüssel lokal über TCP-Port 25050 abrufen.</div>')
    pending=load(DATA/"pairing_pending.json",{})
    pending_age=int(time.time())-int(pending.get("prepared_at",0) or 0) if pending.get("prepared_at") else 999999
    pending_ok=bool(pending.get("host") and pending.get("gateway_id") and 0 <= pending_age <= 15*60)
    print('<div class="actions" style="margin-top:12px"><button class="btn secondary" name="action" value="pair_gateway_prepare">1. Kopplung vorbereiten</button>')
    if pending_ok:
        print('<button class="btn primary" name="action" value="pair_gateway_fetch">2. Taste gedrückt – Schlüssel abrufen</button>')
        print(f'<span class="muted">Vorbereitet für {esc(pending.get("host",""))}; bestehender Schlüssel bleibt bis zum Erfolg erhalten.</span>')
    print('</div></div>')
    ev=cfg.get("eventstream",{}) if isinstance(cfg.get("eventstream",{}),dict) else {}
    evst=load(DATA/"event_status.json",{}); evchars=load(DATA/"event_characteristics.json",[])
    gw=ev.get("gateway",{}) if isinstance(ev.get("gateway",{}),dict) else {}
    hap_paired=inspect_hap_pair(CFG/'homekit_aio_pairing.json')['state']=='plausible'
    hapdiag=load(DATA/"event_hap_diagnostic.json",{})
    pair_audit=load(DATA/"event_pairing_audit.json",{})
    localmap=load(DATA/"hap_local_mapping.json",{})
    hapmap=load(DATA/"hap_device_mapping.json",{})
    local_keys={e.get("key") for e in localmap.values() if isinstance(e,dict) and e.get("key")} if isinstance(localmap,dict) else set()
    mapped_positions={e.get("position_key") for e in hapmap.values() if isinstance(e,dict) and e.get("position_key")} if isinstance(hapmap,dict) else set()
    position_keys=[k for k in state.get("values",{}) if str(k).startswith("module.") and str(k).endswith(".position")] if isinstance(state,dict) else []
    if len(position_keys)==1 and any(str(c.get("name","")).lower().startswith("position.") for c in evchars if isinstance(c,dict)): mapped_positions.add(position_keys[0])
    local_published=len(local_keys | mapped_positions)
    print('<div class="card"><h2>Lokale VELUX-Verbindung · KIX/KIG (HomeKit/HAP)</h2><div class="muted"><b>Empfohlen: Cloud und lokale Verbindung einrichten.</b> Das Plugin erkennt automatisch alle lokal verfügbaren HAP-Werte. Lokal verfügbare Werte werden bevorzugt und Änderungen unmittelbar verarbeitet; die VELUX Cloud ergänzt nur Funktionen und Werte, die lokal nicht verfügbar oder nicht eindeutig zuordenbar sind. Falls die automatische Zuordnung nicht eindeutig ist, kannst du sie im HomeKit-Reiter manuell vornehmen.</div>')
    print(f'<div class="statusbar"><span class="statuspill {"on" if ev.get("enabled") else "off"}">Eventstream konfiguriert: {"ja" if ev.get("enabled") else "nein"}</span><span class="statuspill {"on" if evst.get("running") and evst.get("state")=="connected" else "off"}">Listener: {esc(evst.get("state","nicht bestätigt"))}</span><span class="statuspill {"on" if hap_paired else "off"}">HAP: {"Schlüsselstruktur vorhanden (ungeprüft)" if hap_paired else "keine vollständigen Schlüssel"}</span><span class="statuspill">Lokal erkannt: {len(evchars) if isinstance(evchars,list) else 0} Characteristics</span><span class="statuspill">Lokal verwendet: {local_published} UDP-Werte</span></div>')
    print(f'<label class="switchline"><input type="checkbox" name="eventstream_enabled" {checked(ev.get("enabled",False))}> Lokale Verbindung / Eventstream aktiv</label>')
    print(f'<div class="grid" style="margin-top:10px"><div class="field"><label>HAP-Port</label><input type="number" min="1" max="65535" name="event_hap_port" value="{esc(ev.get("port",5001) or 5001)}"><div class="help">Standard bei Neuinstallation: 5001. Ein gespeicherter bzw. erkannter Port wird übernommen.</div></div><div class="field"><label>HomeKit Setup-Code</label><input type="password" name="event_homekit_code" placeholder="{"Vorhanden – nichts ändern" if hap_paired else "123-45-678"}" autocomplete="off"><div class="help">{"Vorhanden – nichts ändern. Der Setup-Code wird nicht gespeichert oder angezeigt." if hap_paired else "Nur für die erstmalige Kopplung erforderlich; der Code wird nicht gespeichert."}</div></div></div>')
    print('<div class="actions"><button class="btn secondary" name="action" value="event_diagnose">Gateway und Kopplungsstatus prüfen (nur lesen)</button></div>')
    if isinstance(hapdiag,dict) and hapdiag.get('checked_at'):
        hp=hapdiag.get('pairing',{}) if isinstance(hapdiag.get('pairing'),dict) else {}
        print(f'<div class="subcard" style="margin-top:10px"><b>Letzte HAP-Diagnose:</b> {esc(hp.get("label","Unbekannt"))}<div class="help">Gateway: {esc(hapdiag.get("model","?"))} · IP: {esc(hapdiag.get("host","?"))} · Port: {esc(hapdiag.get("port","?"))} · HAP-ID: {esc(hapdiag.get("device_id","?"))} · TCP: {"erreichbar" if hapdiag.get("tcp_reachable") else "nicht erreichbar"}</div><div class="help">Zeitpunkt: {esc(fmt_ts(hapdiag.get("checked_at")))}</div></div>')
    print('<div class="help"><b>NEU:</b> Die vollständige Gateway-, Kopplungs- und Wiederherstellungsdiagnose befindet sich im eigenen Reiter <a href="?page=hap">HomeKit</a>.</div>')
    if isinstance(pair_audit,dict) and pair_audit.get('checked_at'):
        print(f'<div class="subcard" style="margin-top:10px"><b>Letzte Kopplungsprüfung:</b> {esc(pair_audit.get("assessment",""))}<div class="help">Gefundene Dateien: {len(pair_audit.get("files",[]))} · Zugangsschlüssel werden nicht angezeigt oder protokolliert. Eine vorhandene Datei beweist noch keine gültige Kopplung.</div></div>')
        for item in pair_audit.get('files',[]):
            if isinstance(item,dict):
                print(f'<div class="help">{esc(item.get("area",""))}/{esc(item.get("name",""))} – {"JSON lesbar" if item.get("json_valid") else "Format nicht geprüft"}, {"geschützte Dateirechte" if item.get("private") else "Dateirechte prüfen"}</div>')
    print('<div class="help"><b>Bei LoxBerry-Neuinstallation:</b> HomeKit-Kopplungsdateien vorab zusammen mit der Plugin-Konfiguration sicher sichern. Ohne gültige Kopplungsschlüssel ist bei sf=0 keine erneute Erstkopplung möglich. Kein automatischer HomeKit-Reset.</div>')
    local_state=inspect_hap_pair(CFG/'homekit_aio_pairing.json')
    if local_state['state']=='missing':
        print('<div class="actions"><button class="btn primary" name="action" value="event_pair">Lokale Verbindung koppeln</button></div>')
    elif not hap_paired:
        print(f'<div class="help"><b>Kopplung gesperrt:</b> {esc(local_state["reason"])}. Unter HomeKit analysieren und niemals blind neu koppeln.</div>')
    else:
        if gw:
            print(f'<div class="help">Gekoppeltes HAP-Gateway: {esc(gw.get("host","?"))}:{esc(gw.get("port",ev.get("port",5001)))}</div>')
        print('<div class="actions"><button class="btn secondary" name="action" value="event_reinit">Lokale Werte neu erkennen</button></div><div class="help">Prüft das gekoppelte Gateway vollständig neu und übernimmt alle eindeutig zuordenbaren lokalen Werte automatisch. Es ist kein HomeKit-Code erforderlich.</div>')
    print('</div>')
    print('<div class="card"><div class="section-head"><div><h2>VELUX → Loxone · UDP Statuswerte</h2><div class="muted">Nur die wichtigsten Einstellungen direkt sichtbar. Die Auswahl einzelner Werte erfolgt unter „UDP Messages“.</div></div></div>')
    print('<div class="compact-grid">')
    print('<div class="subcard"><h3>Versand</h3>')
    print(f'<label class="switchline"><input type="checkbox" name="udp_enabled" {checked(cfg.get("udp_enabled"))}> UDP-Ausgabe aktiv</label>')
    print(f'<div class="field"><label>Sendeverhalten</label><select name="udp_send_mode"><option value="always" {"selected" if cfg.get("udp_send_mode","always")=="always" else ""}>Alle ausgewählten Werte</option><option value="changed" {"selected" if cfg.get("udp_send_mode")=="changed" else ""}>Nur Änderungen</option></select></div>')
    print('</div>')
    print('<div class="subcard"><h3>Ziel Loxone</h3><div class="field"><label>Miniserver</label><select name="miniserver_no">')
    selected=int(cfg.get("miniserver_no",1) or 1)
    if miniservers:
        for i,ms in enumerate(miniservers,1):
            no=int(pick(ms,"_msno",default=i) or i); name=pick(ms,"Name","name",default=f"Miniserver {no}"); ip=pick(ms,"IPAddress","ipaddress","IP","ip",default=""); sel=" selected" if no==selected else ""
            print(f'<option value="{no}"{sel}>{esc(name)}{esc(" — "+ip if ip else "")}</option>')
    else: print('<option value="1">Kein Miniserver gefunden</option>')
    print('</select></div>')
    print(f'<div class="field"><label>UDP-Port</label><input type="number" name="udp_port" min="1" max="65535" value="{esc(cfg.get("udp_port",7000))}"></div></div></div>')
    print('<details class="advanced"><summary>Erweiterte UDP-Einstellungen</summary><div class="compact-grid" style="margin-top:10px">')
    print(f'<div class="field"><label>Status-Präfix</label><input type="text" name="udp_prefix" value="{esc(cfg.get("udp_prefix","velux"))}"><div class="help">Beispiel: velux.module.dachfenster_bad.position</div></div>')
    print(f'<div class="field"><label class="switchline"><input type="checkbox" name="heartbeat_enabled" {checked(cfg.get("heartbeat_enabled",True))}> Heartbeat senden</label><input type="text" name="udp_heartbeat_key" value="{esc(cfg.get("udp_heartbeat_key","heartbeat"))}" aria-label="Heartbeat-Name"><div class="help">Name des Heartbeat-Werts.</div><label style="margin-top:8px">Heartbeat – Fehlertoleranz</label><input type="number" min="1" max="20" name="heartbeat_error_threshold" value="{esc(cfg.get("heartbeat_error_threshold",3))}"><div class="help">Anzahl aufeinanderfolgender temporärer Cloud-/API-Fehler (auch unvollständige Abrufe) bis Heartbeat 0. Fehler werden beim nächsten Minutenlauf erneut geprüft. Empfehlung: nicht unter 3.</div></div>')
    print(f'<div class="field"><label class="switchline"><input type="checkbox" name="udp_auto_new" {checked(cfg.get("udp_auto_new",True))}> Neue erkannte Werte automatisch aktivieren</label><div class="help">Kann anschließend unter „UDP Messages“ individuell angepasst werden.</div></div>')
    print('</div></details><div class="help" style="margin-top:10px">Welche Werte gesendet werden, stellst du übersichtlich auf der Seite <b>UDP Messages</b> ein.</div></div>')
    print('<div class="card"><h2>Loxone → VELUX · UDP Steuerung</h2><div class="grid">')
    print('<div class="field"><label>Steuerweg</label><div class="statuspill on">Automatisch · Local-first</div><div class="help">Das Plugin verwendet automatisch HAP/HomeKit, wenn der Befehl lokal und eindeutig unterstützt wird. Andernfalls erfolgt Cloud-Fallback. STOP und VELUX-Automatik bleiben Cloud, solange das Gateway dafür keinen sicheren lokalen Schreibbefehl anbietet.</div></div>')
    print(f'<div class="field"><label class="switchline"><input type="checkbox" name="control_enabled" {checked(c.get("enabled",False))}> UDP-Steuerung aktiv</label><div class="help">Startet den überwachten Listener für Loxone-Befehle.</div></div>')
    print(f'<div class="field"><label>UDP-Empfangsport</label><input type="number" min="1" max="65535" name="control_udp_listen_port" value="{esc(c.get("udp_listen_port",7001))}"></div>')
    print(f'<div class="field"><label>Befehls-Präfix</label><input type="text" name="control_command_prefix" value="{esc(c.get("command_prefix","velux.cmd"))}"><div class="help">Standard: velux.cmd</div></div></div>')
    allowed=set(str(x) for x in c.get("allowed_senders",[]) if str(x))
    print('<h3>Erlaubte Absender</h3>')
    if miniservers:
        for i,ms in enumerate(miniservers,1):
            no=int(pick(ms,"_msno",default=i) or i); name=pick(ms,"Name","name",default=f"Miniserver {no}"); ip=str(pick(ms,"IPAddress","ipaddress","IP","ip",default="") or "").strip()
            if ip: print(f'<label class="switchline"><input type="checkbox" name="control_sender_{no}" {checked(ip in allowed)}> <span>{esc(name)}<br><span class="muted">{esc(ip)}</span></span></label>')
    else:
        detail=(" – "+esc(miniserver_error)) if miniserver_error else ""
        print(f'<div class="badbox"><b>Keine Miniserver gefunden{detail}.</b><br>Vorhandene erlaubte Absender bleiben beim Speichern unverändert.</div>')
    print('<div class="help">Ohne ausgewählten Absender werden Netzwerk-Steuerbefehle abgewiesen. Der lokale Selbsttest bleibt möglich.</div></div>')
    print('<div class="card"><div class="actions"><button class="btn primary" name="action" value="save_settings">Einstellungen speichern</button></div></div></form>')
elif page=="hap":
    # Independent forms, without nesting in the Settings form, ensure each
    # diagnostic action is accessible on mobile and in every supported browser.
    hapdiag=load(DATA/'event_hap_diagnostic.json',{})
    hap_audit=load(DATA/'event_pairing_audit.json',{})
    verified=load(DATA/'hap_verify.json',{})
    local_pair=CFG/'homekit_aio_pairing.json'
    print('<div class="card"><h2>HomeKit – Diagnose und Wiederherstellung</h2>')
    print('<div class="help">Cloud-Gateway-Kopplung und lokale HomeKit-Kopplung sind getrennte Funktionen. Die Datei pairing_pending.json gehört zur Cloud und ist kein HomeKit-Schlüssel.</div>')
    print('<div class="statusbar">')
    local_state=inspect_hap_pair(local_pair)
    is_verified = bool(verified.get('credentials_verified') and local_pair.is_file() and local_pair.stat().st_size==verified.get('pair_size') and local_pair.stat().st_mtime_ns==verified.get('pair_mtime_ns'))
    print(f'<span class="statuspill">Schlüsseldatei: {esc("Struktur vollständig" if local_state["state"]=="plausible" else local_state["reason"])}</span>')
    print(f'<span class="statuspill {"on" if is_verified else "warn"}">Authentifizierung: {"bestätigt · "+fmt_ts(verified.get("checked_at"))+" · "+str(verified.get("event_values","?"))+" Accessories" if is_verified else "noch nicht bestätigt"}</span></div>')
    print('<div class="subcard"><h3>1. Gateway- und Kopplungsdiagnose</h3>')
    print('<div class="help">Liest mDNS-Status, Port und TCP-Erreichbarkeit. Kein Pairing, keine Fenstersteuerung, kein Reset.</div>')
    print('<form method="post"><input type="hidden" name="page" value="hap"><div class="actions"><button class="btn secondary" type="submit" name="action" value="event_diagnose">Gateway prüfen (nur lesen)</button></div></form>')
    if hapdiag.get('checked_at'):
        pair_info=hapdiag.get('pairing',{}) if isinstance(hapdiag.get('pairing'),dict) else {}
        if hapdiag.get('mdns_ok',True):
            print(f'<div class="help">{esc(pair_info.get("label","Unbekannt"))} · IP {esc(hapdiag.get("host","?"))} · Port {esc(hapdiag.get("port","?"))} · HAP-ID {esc(hapdiag.get("device_id","?"))} · TCP {"erreichbar" if hapdiag.get("tcp_reachable") else "nicht erreichbar"} · {esc(fmt_ts(hapdiag.get("checked_at")))}</div>')
        else:
            print(f'<div class="help"><b>{esc(pair_info.get("label","mDNS nicht verfügbar"))}</b> · {esc(hapdiag.get("authenticated_accessories",0))} authentifizierte Accessories · {esc(fmt_ts(hapdiag.get("checked_at")))}<div class="help">mDNS-Hinweis: {esc(hapdiag.get("mdns_error","nicht erkannt"))}</div></div>')
    print('</div>')
    print('<div class="subcard" style="margin-top:12px"><h3>2. Lokale HomeKit-Kopplungen analysieren</h3>')
    print('<div class="help">Suche in den bekannten Plugin-Verzeichnissen. Keine geheimen Schlüssel oder PINs werden angezeigt.</div>')
    print('<form method="post"><input type="hidden" name="page" value="hap"><div class="actions"><button class="btn secondary" type="submit" name="action" value="event_pairing_audit">Gespeicherte Kopplungen prüfen (nur lesen)</button></div></form>')
    if hap_audit.get('checked_at'):
        print(f'<div class="help"><b>{esc(hap_audit.get("assessment",""))}</b> ({esc(fmt_ts(hap_audit.get("checked_at")))})</div>')
        for item in hap_audit.get('files',[]):
            if isinstance(item,dict):
                print(f'<div class="help">{esc(item.get("area","?"))}/{esc(item.get("name","?"))} – {"geschützt" if item.get("private") else "Berechtigungen prüfen"}, {"JSON vorhanden" if item.get("json_valid") else "Format ungeprüft"}</div>')
    print('</div>')
    print('<div class="subcard" style="margin-top:12px"><h3>3. Bestehende Kopplung authentifiziert prüfen</h3>')
    print('<div class="help">Testet, ob das Gateway die lokal gespeicherten Schlüssel wirklich akzeptiert. Wird nur bei vorhandener Datei angeboten.</div>')
    if local_state['state']=='plausible':
        print('<form method="post"><input type="hidden" name="page" value="hap"><div class="actions"><button class="btn secondary" type="submit" name="action" value="hap_verify">HAP-Verbindung verifizieren</button></div></form>')
    else:
        print('<button type="button" class="btn secondary" disabled>HAP-Verbindung verifizieren (keine vollständigen Schlüssel)</button>')
    if local_state['state']=='empty':
        print('<div class="subcard"><b>Leere lokale Kopplungsdatei entdeckt.</b><div class="help">Diese Datei enthält keine verwendbaren HomeKit-Schlüssel. Die folgende Aktion archiviert ausschliesslich nachweislich leeres JSON. Sie setzt das KIG300 nicht zurück und macht sf=0 nicht kopplungsbereit.</div>')
        print(f'<form method="post"><input type="hidden" name="page" value="hap"><input type="hidden" name="hap_csrf" value="{esc(HAP_CSRF)}"><label class="switchline"><input type="checkbox" required name="hap_archive_confirm" value="yes"> Ich möchte ausschliesslich die leere lokale Datei archivieren.</label><div class="actions"><button class="btn secondary" type="submit" name="action" value="hap_archive_empty">Leere Datei sicher archivieren</button></div></form></div>')
    print('</div>')
    print('<div class="help">Neue Kopplung anlegen: unter <a href="?page=settings">Einstellungen → Lokale VELUX-Verbindung</a>. Bei sf=0 und ohne gültige Schlüssel kann kein neues Erst-Pairing gestartet werden.</div>')
    # Old homekit_python credentials must only be migrated after proving
    # authentication against the gateway. Preserve the old file as fallback.
    legacy_path=CFG/'homekit_pairing.json'
    migration=load(DATA/'hap_migration_status.json',{})
    if legacy_path.is_file():
        migration_state=str(migration.get('state','noch nicht gestartet'))
        print(f'<div class="help"><b>Migration der bisherigen HomeKit-Kopplung:</b> {esc(migration_state)}')
        if migration_state=='verified':
            print(f' – authentifiziert, {esc(migration.get("mapped",0))}/{esc(migration.get("previous_mappings",0))} alte Gerätezuordnung(en) übernommen.')
        elif migration.get('error'):
            print(' – '+esc(migration.get('error'))+'. Bisherige Kopplungsdatei bleibt erhalten; kein Reset durchführen.')
        print('</div>')
    if legacy_path.is_file() and local_state['state']=='missing':
        print('<div class="subcard" style="margin-top:12px"><h3>Bestehende HomeKit-Kopplung migrieren</h3>')
        print('<div class="help">Alte homekit_python-Datei gefunden. Migration erst nach erfolgreicher authentifizierter Gateway-Abfrage. Die alte Datei wird weder gelöscht noch überschrieben. Bestehende Dateirechte werden vor dem Lesen auf 0600 eingeschränkt, wenn der Plugin-Benutzer Eigentümer ist.</div>')
        print('<form method="post"><input type="hidden" name="page" value="hap"><label class="switchline"><input type="checkbox" name="hap_migrate_confirm" value="yes" required> Ich habe ein Backup und möchte die bisherige Kopplung ohne Gateway-Reset prüfen und übernehmen.</label><div class="actions"><button class="btn secondary" name="action" value="hap_migrate_legacy">Vorhandene HomeKit-Kopplung migrieren</button></div></form>')
        print('</div>')
    # Optional key recovery: only for a prior failed *local* save transaction.
    # Do not offer a reset or a blind import; verify the recovered keys first.
    emergency=[x for x in CFG.glob('hap_uncommitted_pair_*.json') if inspect_hap_pair(x)['state']=='plausible']
    if local_state['state']=='missing' and emergency:
        print('<div class="subcard" style="margin-top:12px"><h3>HomeKit-Notfallwiederherstellung</h3>')
        print('<div class="help">Nach einem Speicherfehler wurden geschützte Kopplungsdaten gefunden. Die Wiederherstellung prüft die Schlüssel authentifiziert am Gateway. Kein Reset und kein neues Pairing. Die Notfalldatei bleibt erhalten.</div>')
        if len(emergency)==1:
            print('<form method="post"><input type="hidden" name="page" value="hap"><label class="switchline"><input type="checkbox" name="hap_recover_confirm" value="yes" required> Ich möchte die vorhandenen Notfallschlüssel authentifiziert prüfen und übernehmen.</label><div class="actions"><button class="btn secondary" name="action" value="hap_recover_emergency">Notfallschlüssel sicher wiederherstellen</button></div></form>')
        else:
            print('<div class="badbox">Mehrere Notfall-Dateien gefunden. Automatische Wiederherstellung aus Sicherheitsgründen gesperrt.</div>')
        print('</div>')
    print('<div class="subcard" style="margin-top:12px"><h3>4. HomeKit-Gerätezuordnung</h3>')
    print('<div class="help">Eindeutige Geräte werden automatisch zugeordnet. Bei mehreren Rollläden kannst du die Zuordnung manuell auswählen oder anhand einer Bewegung lernen. Manuelle Zuordnungen haben Vorrang und bleiben bei Updates erhalten. Es wird kein Rollladen automatisch bewegt.</div>')
    cloud=cloud_actors(state)
    rawchars=load(DATA/'event_characteristics.json',[])
    targets=hap_targets(rawchars)
    mapped=valid_mapping(load(DATA/'hap_device_mapping.json',{}),cloud,targets)
    metadata=load(DATA/'event_accessory_metadata.json',[])
    print(f'<p><b>Cloud-Aktoren:</b> {len(cloud)} · <b>HAP-Aktoren:</b> {len(targets)} · <b>Zugeordnet:</b> {len(mapped)}</p>')
    print('<form method="post"><input type="hidden" name="page" value="hap"><button class="btn secondary" name="action" value="hap_mapping_auto">Eindeutige Zuordnung automatisch prüfen</button></form>')
    if cloud and targets:
        print('<form method="post"><input type="hidden" name="page" value="hap"><div class="grid">')
        for i,(key,actor) in enumerate(cloud.items()):
            selected=next((a for a,e in mapped.items() if e.get('device_key')==key),'')
            method=mapped.get(selected,{}).get('method','nicht zugeordnet') if selected else 'nicht zugeordnet'
            print(f'<div class="field"><label>{esc(actor["label"])} · {esc(actor["room"])} <span class="muted">({esc(method)})</span></label>')
            print(f'<input type="hidden" name="hap_device_{i}" value="{esc(key)}"><select name="hap_target_{i}"><option value="">Nicht zugeordnet</option>')
            for aid in sorted(targets,key=lambda x:int(x)):
                sel=' selected' if aid==selected else ''
                print(f'<option value="{esc(aid)}"{sel}>{esc(label_for_aid(aid,metadata))} · AID {esc(aid)}</option>')
            print('</select></div>')
        print(f'</div><input type="hidden" name="hap_actor_count" value="{len(cloud)}"><button class="btn primary" name="action" value="hap_mapping_save">Zuordnungen speichern</button></form>')
        print('<div class="help">Lernmodus: Einen Rollladen auswählen, Start drücken und nur diesen über die VELUX-App bewegen. Nach Ende der Bewegung die Seite neu laden. Die Zuordnung wird erst durch deine Bestätigung gespeichert.</div>')
        print('<form method="post"><input type="hidden" name="page" value="hap"><select name="hap_map_device">')
        for key,actor in cloud.items(): print(f'<option value="{esc(key)}">{esc(actor["label"])} · {esc(actor["room"])}</option>')
        print('</select><button class="btn secondary" name="action" value="hap_mapping_learn">Lernmodus starten (150 s)</button></form>')
        probe=load(DATA/'hap_manual_learning.json',{})
        if isinstance(probe,dict) and time.time()<=float(probe.get('expires_at',0) or 0):
            candidates=probe.get('candidate_aids',[])
            print(f'<p>Aktiver Lernmodus für <b>{esc(probe.get("device_key","?"))}</b>, bis {esc(fmt_ts(probe.get("expires_at")))}. Beobachtete HAP-Aktoren: {esc(", ".join(str(a) for a in candidates) if candidates else "noch keine Positionsereignisse")}.</p>')
            if isinstance(candidates,list) and len(candidates)==1 and str(candidates[0]) in targets:
                aid=str(candidates[0])
                print(f'<form method="post"><input type="hidden" name="page" value="hap"><input type="hidden" name="hap_map_aid" value="{esc(aid)}"><button class="btn primary" name="action" value="hap_mapping_confirm">Bewegung bestätigen: AID {esc(aid)} zuordnen</button></form>')
            elif isinstance(candidates,list) and len(candidates)>1:
                print('<div class="badbox">Mehrere HAP-Aktoren bewegt: keine automatische Zuordnung. Bitte manuell auswählen oder Lernmodus wiederholen.</div>')
    else:
        print('<div class="help">Gerätezuordnung erst verfügbar, wenn Cloud-Geräte und beschreibbare HAP-Positionswerte erkannt wurden.</div>')
    print('</div>')
    print('<div class="subcard" style="margin-top:12px"><h3>5. Verschlüsseltes HomeKit-Backup erstellen</h3>')
    print('<div class="help">Für eine spätere Neuinstallation des LoxBerry: Export mit AES-256-GCM und passwortbasierter Schlüsselableitung. Passwort separat verwahren (mindestens 14 Zeichen). Dieses Backup enthält ausschliesslich die lokale HomeKit-Kopplung, nicht die gesamte LoxBerry-Konfiguration.</div>')
    print(f'<form method="post"><input type="hidden" name="page" value="hap"><input type="hidden" name="hap_csrf" value="{esc(HAP_CSRF)}"><div class="field"><label>Backup-Passwort (mindestens 14 Zeichen)</label><input type="password" name="hap_backup_password" minlength="14" maxlength="256" autocomplete="new-password" required></div><div class="actions"><button class="btn secondary" type="submit" name="action" value="hap_backup_export">Sicherung verschlüsselt erstellen</button></div></form>')
    if recovery_export_blob:
        print('<div class="field"><label>Verschlüsselter Sicherungstext (vollständig kopieren)</label>')
        print(f'<textarea readonly rows="5" spellcheck="false" style="width:100%;max-width:100%;overflow-wrap:anywhere;">{esc(recovery_export_blob)}</textarea></div>')
        print('<div class="help">Nach Verlassen dieser Seite wird der Sicherungstext nicht mehr angezeigt. In einem sicheren Passwortmanager oder einer verschlüsselten Datei ablegen.</div>')
    print('</div>')
    print('<div class="subcard" style="margin-top:12px"><h3>6. Kopplung nach LoxBerry-Neuinstallation wiederherstellen</h3>')
    print('<div class="help">Importiert ausschliesslich einen gültigen, verschlüsselten Export dieses Plugins. Vorhandene Kopplungsdateien werden NICHT überschrieben. Anschliessend Gateway prüfen und HAP-Verbindung verifizieren.</div>')
    print(f'<form method="post"><input type="hidden" name="page" value="hap"><input type="hidden" name="hap_csrf" value="{esc(HAP_CSRF)}"><div class="field"><label>Verschlüsselter Sicherungstext</label><textarea name="hap_backup_data" rows="4" style="width:100%;max-width:100%;" required></textarea></div><div class="field"><label>Backup-Passwort</label><input type="password" name="hap_import_password" autocomplete="off" required></div><label class="switchline"><input type="checkbox" name="hap_import_confirm" value="yes" required> Ich möchte diese Kopplung wiederherstellen und habe ein Backup der aktuellen Konfiguration.</label><div class="actions"><button class="btn secondary" type="submit" name="action" value="hap_backup_import">Verschlüsseltes Backup importieren</button></div></form>')
    print('</div>')
    print('<div class="subcard" style="margin-top:12px"><h3>7. HomeKit-Kopplung verloren: Anleitung zum Reset</h3>')
    print('<p><b>Achtung:</b> Kein Reset vom Plugin aus. Erst vorhandene Kopplungsdateien/Backups prüfen. Ein HomeKit-Reset trennt auch das WLAN; Dachfenster-, Sonnen­schutz-, Sensor- und Schalter-Kopplungen bleiben laut VELUX erhalten. Kein vollständiger Werksreset!</p>')
    print('<ol><li>Aktuelle VELUX-Einstellungen und Plugin-Konfiguration sichern; in der VELUX-App kontrollieren, ob alle Geräte bedienbar sind.</li><li>Nur wenn keine gültigen HomeKit-Schlüssel wiederherstellbar sind: Am Gateway die Taste mit dem Zahnradsymbol gedrückt halten.</li><li>Wenn die LED rot blinkt, loslassen und kurz erneut drücken, um den HomeKit-Reset zu bestätigen.</li><li>Nach dem Neustart WLAN über die VELUX-App erneut einrichten. Internet- und Cloud-Funktion prüfen.</li><li>Erneut Gateway-Diagnose starten (Kopplung möglich / sf-Bit prüfen). HomeKit-Setup-Code verwenden und lokal koppeln.</li><li>Nach erfolgreicher Kopplung HAP-Verbindung verifizieren, Eventstream testen und sofort verschlüsseltes Backup erstellen.</li></ol>')
    print('<p class="help"><b>Nicht verwechseln:</b> Der vollständige Werksreset kann alle Produkt- und Raumzuordnungen löschen. Offizielle Anleitung: <a href="https://info.velux.ch/de-ch/velux-active-support" target="_blank" rel="noopener noreferrer">VELUX ACTIVE Support</a>.</p>')
    print('</div></div>')
elif page=="udp":
    vals=state.get("values",{}) if isinstance(state.get("values",{}),dict) else {}
    meta=state.get("value_meta",{}) if isinstance(state.get("value_meta",{}),dict) else {}
    rules=cfg.get("udp_messages",{}) if isinstance(cfg.get("udp_messages",{}),dict) else {}
    enabled_count=0
    for key in vals:
        rule=rules.get(key,{})
        en=(rule.get("enabled",cfg.get("udp_auto_new",True)) if isinstance(rule,dict) else cfg.get("udp_auto_new",True))
        enabled_count += 1 if en else 0
    ms_label=f"Miniserver {cfg.get('miniserver_no',1)}"
    for i,ms in enumerate(miniservers,1):
        no=int(pick(ms,"_msno",default=i) or i)
        if no==int(cfg.get("miniserver_no",1) or 1):
            ms_label=str(pick(ms,"Name","name",default=ms_label)); ip=pick(ms,"IPAddress","ipaddress","IP","ip",default="")
            if ip: ms_label += f" · {ip}"
            break
    print('<div class="card"><div class="section-head"><div><h2>UDP Messages</h2><div class="muted">Auswahl der VELUX-Werte, die an Loxone gesendet werden.</div></div></div>')
    print('<div class="statusbar">')
    print(f'<span class="statuspill {"on" if cfg.get("udp_enabled") else "off"}">UDP: {"aktiv" if cfg.get("udp_enabled") else "inaktiv"}</span>')
    print(f'<span class="statuspill {"on" if cfg.get("heartbeat_enabled",True) else "off"}">Heartbeat: {"aktiv" if cfg.get("heartbeat_enabled",True) else "inaktiv"}</span>')
    print(f'<span class="statuspill">Modus: {"nur Änderungen" if cfg.get("udp_send_mode")=="changed" else "alle Werte"}</span>')
    print(f'<span class="statuspill">Aktiviert: {enabled_count}/{len(vals)}</span></div>')
    print(f'<p><b>Ziel:</b> {esc(ms_label)} · UDP {esc(cfg.get("udp_port",7000))}<br><b>Präfix:</b> <code>{esc(cfg.get("udp_prefix","velux"))}</code></p>')
    print('<div class="actions"><form method="post"><input type="hidden" name="page" value="udp"><button class="btn secondary" name="action" value="udp_all_on">Alle aktivieren</button><button class="btn ghost" name="action" value="udp_all_off">Alle deaktivieren</button></form></div><div class="help">Globale UDP-Einstellungen werden unter Einstellungen geändert.</div></div>')
    print('<form method="post"><input type="hidden" name="page" value="udp"><div class="card"><h2>Erkannte Werte</h2>')
    if vals:
        print('<table class="responsive udp-table"><thead><tr><th>Senden</th><th>VELUX Wert</th><th>Aktuell</th><th>Quelle</th><th>UDP Message</th></tr></thead><tbody>')
        for i,key in enumerate(sorted(vals)):
            rule=rules.get(key,{}); en=rule.get("enabled",cfg.get("udp_auto_new",True)) if isinstance(rule,dict) else cfg.get("udp_auto_new",True); name=(rule.get("name") if isinstance(rule,dict) else None) or key; m=meta.get(key,{})
            shown=loxone_value(key, vals[key])
            localmap=load(DATA/"hap_local_mapping.json",{})
            mapped_keys={e.get("key") for e in localmap.values() if isinstance(e,dict) and e.get("key")} if isinstance(localmap,dict) else set()
            hapmap=load(DATA/"hap_device_mapping.json",{})
            mapped_positions={e.get("position_key") for e in hapmap.values() if isinstance(e,dict) and e.get("position_key")} if isinstance(hapmap,dict) else set()
            kl=str(key).lower()
            event_capable=(key in mapped_keys) or (key in mapped_positions) or ((kl.startswith("module.") and kl.endswith(".position")) and len([k for k in vals if str(k).startswith("module.") and str(k).endswith(".position")])==1)
            source_label="Lokal (Eventstream) + Cloud-Fallback" if event_capable else "Cloud"
            print(f'<tr><td data-label="Senden"><label class="udp-check" data-role="none" title="Diesen Wert an Loxone senden"><input class="udp-checkbox" data-role="none" type="checkbox" name="udp_en_{i}" {checked(en)} aria-label="Diesen Wert an Loxone senden"></label><input type="hidden" name="udp_key_{i}" value="{esc(key)}"></td><td data-label="VELUX Wert"><b>{esc(m.get("label",key))}</b><code class="udp-key">{esc(key)}</code></td><td class="udp-current" data-label="Aktuell">{esc(display_value(shown,m))} {esc(m.get("unit",""))}</td><td data-label="Quelle"><span class="badge">{esc(source_label)}</span></td><td data-label="UDP Message"><input class="udpname" type="text" name="udp_name_{i}" value="{esc(name)}"><div class="help"><code>{esc(cfg.get("udp_prefix","velux"))}.{esc(name)}=\\v</code></div></td></tr>')
        print(f'</tbody></table><input type="hidden" name="udp_count" value="{len(vals)}">')
    else: print('<div class="badbox">Noch keine Werte vorhanden. Bitte zuerst auf der Statusseite <b>VELUX Daten jetzt abrufen</b> ausführen.</div>')
    print('<div class="actions" style="margin-top:14px"><button class="btn primary" name="action" value="save_udp">UDP-Auswahl speichern</button></div></div></form>')
elif page=="control":
    c=cfg.get("control",{}) if isinstance(cfg.get("control",{}),dict) else {}
    primary_label="Direkt (HAP/HomeKit)"
    fallback_label="Cloud"
    print('<div class="card"><h2>Steuerung</h2><p>Hier kannst du die erkannten VELUX-Aktoren bedienen.</p><p><b>Betriebsart:</b> Local-first &nbsp;→&nbsp; <b>Fallback:</b> Cloud<br><span class="muted">Der Steuerweg wird automatisch je Gerät und Befehl gewählt. Lokal beschreibbare und eindeutig zugeordnete HAP-Funktionen werden direkt verwendet; alle übrigen Befehle gehen über die Cloud.</span></p></div>')
    paired=True
    print('<div class="card"><h2>VELUX ACTIVE Automatisierung</h2>')
    print('<p>Setzt den VELUX Fenstermodus wieder auf <code>algo_available</code> und gibt damit die automatische Lüftung wieder frei.</p>')
    if paired:
        print('<form method="post"><input type="hidden" name="page" value="control"><button class="btn primary" name="action" value="control_automation">Automatisierung aktivieren</button></form>')
        print('<p><b>Loxone UDP:</b> <code>velux.cmd.velux_active.automation=\\v</code><br><span class="muted">\\v = 1 gibt die VELUX-Automatik wieder frei. Status: <code>module.&lt;gerät&gt;.mode</code> = 0 deaktiviert, 1 verfügbar, 2 aktiv.</span></p>')
    else:
        print('<p><b>Hinweis:</b> Dieser Automatik-Befehl benötigt keine Signatur.</p>')
    print('</div>')
    c=cfg.get("control",{}) if isinstance(cfg.get("control",{}),dict) else {}
    pidfile=DATA/"control_listener.pid"
    listener_running=False; listener_pid=""
    try:
        listener_pid=pidfile.read_text().strip()
        if listener_pid:
            os.kill(int(listener_pid),0); listener_running=True
    except Exception:
        listener_running=False
    print('<div class="card"><h2>UDP Empfangsdiagnose</h2>')
    print(f'<p><b>Listener:</b> {"läuft" if listener_running else "NICHT aktiv"} {("· PID "+listener_pid) if listener_pid else ""}<br><b>Port:</b> {esc(c.get("udp_listen_port",7001))}<br><b>Erwartetes Präfix:</b> <code>{esc(c.get("command_prefix","velux.cmd"))}</code></p>')
    if rx_state:
        print(f'<p><b>Letztes UDP-Paket:</b> {esc(fmt_ts(rx_state.get("timestamp")))} von {esc(rx_state.get("source_ip",""))}:{esc(rx_state.get("source_port",""))}<br><code>{esc(rx_state.get("text",""))}</code><br><b>Erkannt:</b> {"Ja" if rx_state.get("parsed") else "Nein"}</p>')
    else:
        print('<p class="muted">Noch kein UDP-Paket empfangen.</p>')
    print('<form method="post"><input type="hidden" name="page" value="control"><button class="btn secondary" name="action" value="udp_selftest">UDP Listener Selbsttest</button></form></div>')
    if control_state:
        ok=bool(control_state.get("ok"))
        print(f'<div class="card {"okbox" if ok else "badbox"}"><h3>Letzter Steuerbefehl</h3><b>Quelle:</b> {esc(control_state.get("source","UDP"))}<br><b>Befehl:</b> <code>{esc(control_state.get("command","-"))}</code><br><b>Gerät:</b> {esc(control_state.get("device","-"))}<br><b>Ergebnis:</b> {esc(control_state.get("result","-"))}<br><b>Zeit:</b> {esc(fmt_ts(control_state.get("timestamp")))}</div>')
    devices=[d for d in state.get("devices",[]) if d.get("role")=="Aktor"]
    if devices:
        print(f'<div class="card"><h2>VELUX Aktorsteuerung</h2><p class="muted">Steuerweg automatisch: lokal wenn eindeutig unterstützt, sonst Cloud-Fallback. STOP derzeit Cloud.</p>')
        for d in devices:
            key=d.get("udp_key") or d.get("id")
            pos=pick(d,"current_position","position","target_position",default="-")
            print('<div style="padding:12px 0;border-bottom:1px solid #eee">')
            print(f'<div><b>{esc(d.get("name"))}</b> <span class="badge">{esc(d.get("type",""))}</span><br><span class="muted">{esc(d.get("room_name",""))} · Position: {esc(pos)} % · <code>{esc(key)}</code></span></div>')
            default_pos=pos if isinstance(pos,(int,float)) else 50
            print(f'<form method="post" class="ctrlrow" style="margin-top:8px"><input type="hidden" name="page" value="control"><input type="hidden" name="control_device" value="{esc(key)}"><button class="btn up" name="action" value="control_open">AUF</button><button class="btn stop" name="action" value="control_stop">STOP</button><button class="btn down" name="action" value="control_close">ZU</button><input type="number" name="control_value" min="0" max="100" step="1" value="{esc(default_pos)}"><button class="btn secondary" name="action" value="control_position">Position fahren</button></form>')
            prefix=c.get("command_prefix","velux.cmd")
            lbip=loxberry_ip()
            port=c.get("udp_listen_port",7001)
            print('<details style="margin-top:10px"><summary><b>Loxone Beispiel anzeigen</b></summary><div style="padding:10px 0">')
            print(f'<p><b>Virtueller UDP-Ausgang – Adresse</b><br><code>/dev/udp/{esc(lbip)}/{esc(port)}</code><br><b>Verbindung nach Senden schließen:</b> aktivieren</p>')
            print(f'<p><b>AUF – Befehl bei EIN</b><br><code>{esc(prefix)}.{esc(key)}.open=\\v</code><br><span class="muted">\\v = 1 für AUF</span></p>')
            print(f'<p><b>STOP – Befehl bei EIN</b><br><code>{esc(prefix)}.{esc(key)}.stop=\\v</code><br><span class="muted">\\v = 1 für STOP</span></p>')
            print(f'<p><b>ZU – Befehl bei EIN</b><br><code>{esc(prefix)}.{esc(key)}.close=\\v</code><br><span class="muted">\\v = 1 für ZU</span></p>')
            print(f'<p><b>POSITION – analoger Ausgangsbefehl</b><br><code>{esc(prefix)}.{esc(key)}.position=\\v</code><br><span class="muted">\\v = Analogwert 0–100.</span></p>')
            print('</div></details>')
            print('</div>')
        print('</div>')
    else:
        print('<div class="card"><p class="muted">Aktuell wurde noch kein Gerät mit Positionswert als Aktor erkannt. Bitte zuerst auf der Statusseite VELUX-Daten abrufen.</p></div>')
elif page=="log":
    print('<div class="card"><div class="section-head"><div><h2>Log</h2><div class="muted">Zeigt API-Abrufe, gesendete UDP-Telegramme, empfangene Steuerbefehle und Fehler. Neueste Einträge stehen unten.</div></div></div><pre>'+esc("\n".join(log_lines) if log_lines else "Noch kein Log vorhanden.")+'</pre></div>')
else:
    status="Noch kein Abruf"; cls=""
    if state: status="Verbunden" if state.get("ok") else "Fehler"; cls="ok" if state.get("ok") else "bad"
    partial_cloud = run_state.get("ok") is False and run_state.get("partial_data") is True
    if partial_cloud:
        status="Cloud-Abruf unvollständig"; cls="bad"
    print(f'<div class="card"><h2>Status: <span class="{cls}">{status}</span></h2>')
    if partial_cloud:
        print(f'<p class="bad"><b>Cloud-Störung:</b> {esc(run_state.get("error", "Unvollständige Daten"))}. Letzte vollständige Gerätedaten bleiben erhalten; lokale Werte werden weiterhin aktualisiert, sofern der Eventstream verbunden ist.</p>')
        if cfg.get("heartbeat_enabled", True) and "heartbeat_value" in run_state:
            print(f'<p>Heartbeat (Sollwert): {esc(run_state["heartbeat_value"])} · Fehlerversuche: {esc(run_state.get("heartbeat_error_count"))}/{esc(run_state.get("heartbeat_error_threshold"))}</p>')
        if run_state.get("udp_error"):
            print(f'<p class="bad"><b>Heartbeat-UDP-Fehler:</b> {esc(run_state["udp_error"])}</p>')
    signing=cfg.get("signing",{}) if isinstance(cfg.get("signing",{}),dict) else {}
    paired=bool(signing.get("sign_key_id") and signing.get("hash_sign_key"))
    print(f'<h2>Gateway Kopplung: <span class="{"ok" if paired else "bad"}">{"Gekoppelt" if paired else "Nicht gekoppelt"}</span></h2>')
    plugin_enabled=bool(cfg.get("plugin_enabled",True))
    plugin_state="🟢 Aktiv" if plugin_enabled else "⚪ Inaktiv"
    plugin_btn="Plugin deaktivieren" if plugin_enabled else "Plugin aktivieren"
    plugin_btn_class="secondary" if plugin_enabled else "primary"
    print(f'<div style="margin:10px 0 18px"><b>Plugin:</b> {plugin_state} <form method="post" style="display:inline;margin-left:10px"><input type="hidden" name="page" value="status"><button class="btn {plugin_btn_class}" name="action" value="toggle_plugin">{plugin_btn}</button></form></div>')
    ev=cfg.get("eventstream",{}) if isinstance(cfg.get("eventstream",{}),dict) else {}
    evst=load(DATA/"event_status.json",{}); evchars=load(DATA/"event_characteristics.json",[])
    hap_paired=inspect_hap_pair(CFG/'homekit_aio_pairing.json')['state']=='plausible'
    ev_enabled=bool(ev.get("enabled"))
    ev_running=bool(evst.get("running")) and evst.get("state") in ("starting","subscribing","connected","reconnecting")
    ev_connected=live_event_listener()
    if not ev_enabled: ev_label="Inaktiv"; ev_cls="off"
    elif not hap_paired: ev_label="Aktivierung konfiguriert – HomeKit-Schlüssel fehlen/ungültig"; ev_cls="warn"
    elif ev_connected: ev_label="Verbunden"; ev_cls="on"
    elif ev_running: ev_label="Verbindungsaufbau"; ev_cls="warn"
    else: ev_label="Aktiv – Listener nicht verbunden"; ev_cls="warn"
    localmap=load(DATA/"hap_local_mapping.json",{}); hapmap=load(DATA/"hap_device_mapping.json",{})
    local_keys={e.get("key") for e in localmap.values() if isinstance(e,dict) and e.get("key")} if isinstance(localmap,dict) else set()
    mapped_positions={e.get("position_key") for e in hapmap.values() if isinstance(e,dict) and e.get("position_key")} if isinstance(hapmap,dict) else set()
    position_keys=[k for k in state.get("values",{}) if str(k).startswith("module.") and str(k).endswith(".position")] if isinstance(state,dict) else []
    if len(position_keys)==1 and any(str(c.get("name","")).lower().startswith("position.") for c in evchars if isinstance(c,dict)): mapped_positions.add(position_keys[0])
    local_published=len(local_keys | mapped_positions)
    print('<div class="subcard" style="margin-bottom:16px"><h3>Lokaler Eventstream</h3>')
    print(f'<div class="statusbar"><span class="statuspill {ev_cls}">Eventstream: {ev_label}</span><span class="statuspill {"on" if hap_paired else "off"}">HAP: {"Schlüssel vorhanden (ungeprüft)" if hap_paired else "keine vollständigen Schlüssel"}</span><span class="statuspill">Lokal erkannt: {esc(evst.get("characteristics",len(evchars) if isinstance(evchars,list) else 0))} Characteristics</span><span class="statuspill">Lokal verwendet: {local_published} UDP-Werte</span></div>')
    if evst.get("last_event_at"):
        print(f'<div><b>Letztes Event:</b> {esc(fmt_ts(evst.get("last_event_at")))} · <code>{esc(evst.get("last_characteristic",""))}={esc(evst.get("last_value",""))}</code></div>')
    if ev_enabled and evst.get("error"):
        print(f'<div class="bad" style="margin-top:6px"><b>Eventstream-Fehler:</b> {esc(evst.get("error"))}</div>')
    print('</div>')
    if state:
        interval=max(1,int(cfg.get("poll_interval_minutes",3)))
        last_started=float(run_state.get("started_at",run_state.get("timestamp",0)) or 0)
        next_run=scheduler_last_success+interval*60 if scheduler_last_success else None
        next_run_text=fmt_ts(next_run) if next_run else "noch nicht geplant"
        print(f'<div class="grid"><div><b>Letzter Abruf</b><br>{esc(fmt_ts(state.get("timestamp")))}</div><div><b>Abrufintervall</b><br>{interval} min</div><div><b>Nächster Lauf ab</b><br>{esc(next_run_text)}</div><div><b>Homes</b><br>{len(state.get("homes",[]))}</div><div><b>Räume</b><br>{len(state.get("rooms",[]))}</div><div><b>Geräte</b><br>{len(state.get("devices",[]))}</div><div><b>Werte</b><br>{len(state.get("values",{}))}</div><div><b>UDP gesendet</b><br>{esc(state.get("udp_messages",0))}</div></div>')
        if state.get("error"): print(f'<p class="bad"><b>Fehler:</b> {esc(state.get("error"))}</p>')
        if state.get("udp_error"): print(f'<p class="bad"><b>UDP-Warnung:</b> {esc(state.get("udp_error"))}</p>')
    print('<form method="post"><input type="hidden" name="page" value="status"><button class="btn primary" name="action" value="fetch">VELUX Daten jetzt abrufen</button><button class="btn ghost" name="action" value="relogin">Login komplett neu testen</button></form></div>')
    homes=state.get("homes",[])
    if homes:
        print('<div class="card"><h2>Homes</h2><table class="responsive"><thead><tr><th>Name</th><th>Räume</th><th>Geräte</th></tr></thead><tbody>')
        for h in homes:print(f'<tr><td data-label="Name"><b>{esc(h.get("name",""))}</b></td><td data-label="Räume">{esc(h.get("room_count",0))}</td><td data-label="Geräte">{esc(h.get("module_count",0))}</td></tr>')
        print('</tbody></table></div>')
    devices=state.get("devices",[])
    if devices:
        print('<div class="card"><h2>Geräte</h2><table class="responsive"><thead><tr><th>Name</th><th>Raum</th><th>Rolle / Typ</th><th>Position</th><th>UDP-Schlüssel</th></tr></thead><tbody>')
        for d in devices:
            pos=d.get("current_position",d.get("target_position",d.get("position","-")))
            print(f'<tr><td data-label="Name"><b>{esc(d.get("name",""))}</b></td><td data-label="Raum">{esc(d.get("room_name","-"))}</td><td data-label="Rolle / Typ">{esc(d.get("role",""))}<br><code>{esc(d.get("type",""))}</code></td><td data-label="Position">{esc(pos)}</td><td data-label="UDP-Schlüssel"><code>{esc(d.get("udp_key",""))}</code></td></tr>')
        print('</tbody></table></div>')
    vals=state.get("values",{}); meta=state.get("value_meta",{})
    if vals:
        print('<div class="card"><h2>Aktuelle Werte</h2><table class="responsive current-values-table"><thead><tr><th>Wert</th><th>Aktuell</th><th>VELUX Schlüssel</th></tr></thead><tbody>')
        for k in sorted(vals):
            m=meta.get(k,{})
            shown=loxone_value(k, vals[k])
            print(f'<tr><td data-label="Wert"><b>{esc(m.get("label",k))}</b></td><td data-label="Aktuell">{esc(display_value(shown,m))} {esc(m.get("unit",""))}</td><td data-label="VELUX Schlüssel"><code>{esc(k)}</code></td></tr>')
        print('</tbody></table></div>')
print('</div>')
