"""Strict subprocess boundary between LoxBerry system Python and isolated aiohomekit."""
import json
import os
import subprocess
from pathlib import Path

DATA=Path(os.environ.get('LBPDATADIR','/opt/loxberry/data/plugins/veluxactive'))
PYTHON=DATA/'hap_venv/bin/python'
SCRIPT=Path(__file__).resolve().parent/'aio_hap.py'

def command(action, extra=None, timeout=75, stdin_text=None):
    if not PYTHON.exists():
        raise RuntimeError('aiohomekit nicht installiert: dependencies_aio.log prüfen')
    r=subprocess.run([str(PYTHON),str(SCRIPT),action]+(extra or []),capture_output=True,text=True,timeout=timeout,input=stdin_text)
    lines=r.stdout.splitlines()
    try: value=json.loads(lines[-1]) if lines else {}
    except json.JSONDecodeError: value={}
    if r.returncode:
        raise RuntimeError((value.get('error') if isinstance(value,dict) else '') or (r.stderr or 'HAP-Prozess fehlgeschlagen')[-500:])
    return value

NAMES={
 '6D':'position.current','7C':'position.target','72':'position.state',
 '23':'name','20':'manufacturer','21':'model','30':'serial-number',
 '52':'firmware-revision','53':'hardware-revision',
 '11':'temperature.current','10':'humidity.current','93':'co2.current',
 '6A':'air-quality','6B':'battery-level',
}

def char_name(uuid):
    short=str(uuid).upper().replace('-0000-1000-8000-0026BB765291','')
    short=short.lstrip('0') or '0'
    return NAMES.get(short,str(uuid))

def convert_accessories(raw):
    if not isinstance(raw,list):
        raise RuntimeError('aiohomekit lieferte keine Accessory-Liste')
    chars=[]; metadata=[]; raw_lines=[]
    for accessory in raw:
        if not isinstance(accessory,dict): continue
        aid=int(accessory.get('aid',0))
        for service in accessory.get('services',[]):
            for c in service.get('characteristics',[]):
                iid=int(c.get('iid',0)); perms=c.get('perms',[])
                name=char_name(c.get('type',''))
                value=c.get('value')
                entry={'id':f'{aid}.{iid}','aid':aid,'iid':iid,'value':value,'type':c.get('type',''), 'name':name,'permissions':', '.join(perms)}
                entry['raw']=f'{aid}.{iid}: {value} ({c.get("type","")}) >{name}< [{entry["permissions"]}]'
                raw_lines.append(entry['raw'])
                if name in ('name','manufacturer','model','serial-number','firmware-revision','hardware-revision'):
                    metadata.append(entry)
                if 'ev' in perms or (name=='position.target' and 'pw' in perms) or (name=='position.current' and 'pr' in perms): chars.append(entry)
    return chars,metadata,raw_lines
