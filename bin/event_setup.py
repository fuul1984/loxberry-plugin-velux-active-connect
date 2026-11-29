#!/usr/bin/env python3
import argparse,json,os,re,socket,subprocess,sys,time
from pathlib import Path
CFG=Path(os.environ.get('LBPCONFIGDIR','/opt/loxberry/config/plugins/veluxactive'))
DATA=Path(os.environ.get('LBPDATADIR','/opt/loxberry/data/plugins/veluxactive'))
PAIR=CFG/'homekit_aio_pairing.json'; STATUS=DATA/'event_status.json'
ALIAS='velux_events'
def _discover_zeroconf(preferred_host=''):
    """Read _hap._tcp service records directly. The HAP port always comes from mDNS."""
    try:
        import socket
        from zeroconf import Zeroconf, ServiceBrowser, ServiceListener
    except Exception as e:
        return [], 'Zeroconf nicht verfügbar: '+str(e)
    found=[]
    class Listener(ServiceListener):
        def add_service(self, zc, stype, name):
            try:
                info=zc.get_service_info(stype,name,timeout=2500)
                if not info: return
                props={}
                for k,v in (info.properties or {}).items():
                    try: kk=k.decode('utf-8','replace') if isinstance(k,bytes) else str(k)
                    except Exception: kk=str(k)
                    try: vv=v.decode('utf-8','replace') if isinstance(v,bytes) else str(v)
                    except Exception: vv=str(v)
                    props[kk]=vv
                addrs=[]
                try: addrs=info.parsed_addresses()
                except Exception:
                    for raw in getattr(info,'addresses',[]) or []:
                        try: addrs.append(socket.inet_ntoa(raw))
                        except Exception: pass
                host=(preferred_host if preferred_host and preferred_host in addrs else (addrs[0] if addrs else (getattr(info,'server','') or '').rstrip('.')))
                found.append({'name':name.rstrip('.'),'device_id':props.get('id',''),'host':host,'addresses':addrs,'port':int(info.port),'model':props.get('md',''),'protocol':props.get('pv',''),'status_flags':props.get('sf',''),'configuration_number':props.get('c#',''),'source':'_hap._tcp'})
            except Exception: pass
        def update_service(self, zc, stype, name): self.add_service(zc,stype,name)
        def remove_service(self, zc, stype, name): pass
    zc=Zeroconf()
    try:
        browser=ServiceBrowser(zc,'_hap._tcp.local.',Listener())
        time.sleep(8)
        try: browser.cancel()
        except Exception: pass
    finally:
        zc.close()
    # de-duplicate service announcements
    uniq={}
    for x in found: uniq[(x.get('device_id'),x.get('host'),x.get('port'))]=x
    return list(uniq.values()), ''

def pairing_status(record):
    """Interpret HAP TXT sf bit 0 without mistaking unknown states for unpaired."""
    sf=str(record.get('status_flags','')).strip()
    try: flags=int(sf,10)
    except (ValueError, TypeError):
        return {'state':'unknown','label':'Unbekannt (sf fehlt/ungültig)', 'can_pair':False}
    if flags < 0:
        return {'state':'unknown','label':'Unbekannt (sf ungültig)', 'can_pair':False}
    if flags & 4:
        return {'state':'problem','label':f'Gateway meldet Problem (sf={flags})','can_pair':False}
    if flags & 1:
        return {'state':'unpaired','label':f'Kopplung möglich (sf={flags})','can_pair':True}
    return {'state':'paired','label':f'Bereits gekoppelt (sf={flags})','can_pair':False}


def diagnostic(preferred_host=''):
    """Read-only HAP diagnosis with safe, authenticated fallback if mDNS fails.

    mDNS is discovery, *not* proof that the already-paired gateway is broken.
    Never start Pair-Setup, change configuration or replace keys here.
    """
    gateway=None
    mdns_error=''
    try:
        gateway=discover(preferred_host,timeout=18)
    except Exception as exc:
        mdns_error=type(exc).__name__+': '+str(exc)[:180]

    fields=('name','model','host','port','device_id','protocol','status_flags','configuration_number','source')
    out={key:(gateway.get(key) if gateway else '') for key in fields}
    out.update({
        'mdns_ok':bool(gateway), 'mdns_error':mdns_error,
        'pairing':pairing_status(gateway) if gateway else {
            'state':'unknown','label':'mDNS-Erkennung nicht verfügbar','can_pair':False},
        'tcp_reachable':False, 'tcp_error':'',
        'authenticated':False, 'authenticated_accessories':0, 'authentication_error':'',
    })
    if gateway:
        try:
            with socket.create_connection((gateway['host'],int(gateway['port'])),timeout=4):
                out['tcp_reachable']=True
        except (OSError, ValueError, TypeError) as exc:
            out['tcp_error']=type(exc).__name__+': '+str(exc)[:120]
    else:
        # A functioning Eventstream may already have a live, authenticated HAP
        # session while multicast DNS is temporarily filtered or unreachable.
        # Verify *existing* credentials. Do not infer pairing from sf=0 alone.
        try:
            from hap_pairing_store import inspect
            if inspect(PAIR).get('state')=='plausible':
                from aio_bridge import command
                raw=command('accessories',timeout=20)
                if isinstance(raw,list) and raw:
                    out['authenticated']=True
                    out['authenticated_accessories']=len(raw)
                    out['pairing']={
                        'state':'authenticated',
                        'label':'Bestehende HomeKit-Kopplung authentifiziert (mDNS-Diagnose eingeschränkt)',
                        'can_pair':False,
                    }
                else:
                    out['authentication_error']='Authentifizierte Zubehörliste ist leer'
            else:
                out['authentication_error']='Keine vollständige lokale Kopplungsdatei vorhanden'
        except Exception as exc:
            # Diagnostic errors never trigger a reset, pairing, or any key write.
            out['authentication_error']=type(exc).__name__+': '+str(exc)[:160]

    out['checked_at']=int(time.time())
    DATA.mkdir(parents=True,exist_ok=True)
    dest=DATA/'event_hap_diagnostic.json'
    tmp=dest.with_suffix('.tmp')
    tmp.write_text(json.dumps(out,indent=2,ensure_ascii=False),encoding='utf-8')
    os.replace(tmp,dest)
    return out


def discover(preferred_host='',timeout=30):
    """Only accept authoritative HAP advertisements from our isolated environment."""
    from aio_bridge import command
    found=command('discover',['--host',preferred_host],timeout=timeout)
    if not found or not isinstance(found,list):
        raise RuntimeError('Kein HAP-Service (_hap._tcp) gefunden.')
    if preferred_host:
        matches=[x for x in found if preferred_host==x.get('host') or preferred_host in x.get('addresses',[])]
        if len(matches)==1: return matches[0]
        raise RuntimeError('Keine eindeutige HAP-Geräte-ID zur bekannten Gateway-IP '+preferred_host+'.')
    velux=[x for x in found if 'VELUX' in ('%s %s'%(x.get('name',''),x.get('model',''))).upper()]
    if len(velux)==1: return velux[0]
    if len(found)==1: return found[0]
    raise RuntimeError('Mehrere HAP-Geräte erkannt; eindeutige Gateway-Zuordnung erforderlich.')

def probe(host,port):
    """Read-only direct TCP/HAP diagnostic. Does not pair, identify or control the accessory."""
    host=(host or '').strip()
    if not host: raise RuntimeError('Bekannte Gateway-IP fehlt.')
    try: port=int(port)
    except Exception: raise RuntimeError('HAP-Port fehlt oder ist ungültig.')
    if not (1 <= port <= 65535): raise RuntimeError('HAP-Port ist ungültig.')
    started=time.time()
    try:
        with socket.create_connection((host,port),timeout=3) as s:
            s.settimeout(3)
            # GET /accessories is read-only. An unpaired HAP accessory normally rejects it,
            # but an HAP-formatted HTTP response proves that the endpoint speaks HAP/HTTP.
            req=(f'GET /accessories HTTP/1.1\r\nHost: {host}:{port}\r\nConnection: close\r\n\r\n').encode('ascii')
            s.sendall(req)
            data=b''
            try:
                while len(data)<4096:
                    chunk=s.recv(1024)
                    if not chunk: break
                    data+=chunk
                    if b'\r\n\r\n' in data: break
            except socket.timeout:
                pass
    except Exception as e:
        raise RuntimeError(f'Direkte TCP-Verbindung zu {host}:{port} fehlgeschlagen: {e}. Prüfe, ob das VELUX-Gateway auf diesem Port einen HAP-Dienst anbietet; Port 5001 ist nur ein Standardwert, kein Nachweis.')
    text=data.decode('iso-8859-1','replace')
    first=text.splitlines()[0] if text.splitlines() else ''
    hapish=('HTTP/1.1' in first or 'HTTP/1.0' in first or 'application/hap+json' in text.lower())
    out={'host':host,'port':port,'tcp':True,'hap_http_response':bool(hapish),'response':first or '(keine HTTP-Statuszeile)','elapsed_ms':int((time.time()-started)*1000),'source':'direct-diagnostic'}
    DATA.mkdir(parents=True,exist_ok=True)
    (DATA/'event_probe.json').write_text(json.dumps(out,indent=2,ensure_ascii=False),encoding='utf-8')
    return out

def pair(code,preferred_host='',preferred_port=''):
    """Pair using a real mDNS device identifier, never a fake resolver."""
    from aio_bridge import command
    gateway=discover(preferred_host)
    status=pairing_status(gateway)
    if not status['can_pair']:
        raise RuntimeError('HomeKit-Pairing nicht gestartet: '+status['label']+'. Bitte Diagnose ansehen; Gateway nicht zurücksetzen.')
    host=gateway['host']
    result=command('pair',['--device-id',gateway['device_id'],'--host',host,'--code-stdin'],timeout=90,stdin_text=code+'\n')
    st={'paired':True,'gateway':gateway,'paired_at':int(time.time()),'mode':'aiohomekit'}
    DATA.mkdir(parents=True,exist_ok=True)
    STATUS.write_text(json.dumps(st,indent=2,ensure_ascii=False),encoding='utf-8')
    return st

def accessories():
    from aio_bridge import command, convert_accessories
    raw=command('accessories',timeout=75)
    chars,metadata,raw_lines=convert_accessories(raw)
    DATA.mkdir(parents=True,exist_ok=True)
    (DATA/'event_characteristics.json').write_text(json.dumps(chars,indent=2,ensure_ascii=False),encoding='utf-8')
    (DATA/'event_accessory_metadata.json').write_text(json.dumps(metadata,indent=2,ensure_ascii=False),encoding='utf-8')
    (DATA/'event_accessories_compact.txt').write_text('\n'.join(raw_lines)+'\n',encoding='utf-8')
    try:
        from logutil import log
        log(f'EVENT SCAN -> {len(chars)} eventfähige Characteristic(s), {len(metadata)} Identifikations-Characteristic(s)')
    except Exception: pass
    return chars

if __name__=='__main__':
    ap=argparse.ArgumentParser(); ap.add_argument('action',choices=['discover','diagnose','probe','pair','accessories']); ap.add_argument('--code',default=''); ap.add_argument('--code-stdin',action='store_true'); ap.add_argument('--host',default=''); ap.add_argument('--port',default=''); a=ap.parse_args()
    if a.code_stdin: a.code=sys.stdin.readline().strip()
    try:
        out=discover(a.host) if a.action=='discover' else diagnostic(a.host) if a.action=='diagnose' else probe(a.host,a.port) if a.action=='probe' else pair(a.code,a.host,a.port) if a.action=='pair' else accessories(); print(json.dumps(out,ensure_ascii=False))
    except Exception as e: print(json.dumps({'error':str(e)},ensure_ascii=False)); sys.exit(1)
