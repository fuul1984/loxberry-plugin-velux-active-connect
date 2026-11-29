"""Static, offline release-candidate contract: no accidental public version/updates.

Hardware checks are separately performed on KIX/KIG. These assertions protect
consistency and recurring mobile/metadata regressions across future changes.
"""
from pathlib import Path
import configparser, re
ROOT=Path(__file__).resolve().parents[1]

cfg=configparser.ConfigParser(interpolation=None)
cfg.read(ROOT/'plugin.cfg',encoding='utf-8')
assert cfg['PLUGIN']['VERSION']=='2.0.0', 'Final build version must be 2.0.0'
assert tuple(int(n) for n in cfg['PLUGIN']['VERSION'].split('.')) == (2, 0, 0)
assert cfg['PLUGIN']['FOLDER']=='veluxactive'
assert cfg['PLUGIN']['NAME']=='velux_active_connect'
assert cfg['AUTOUPDATE']['AUTOMATIC_UPDATES']=='true'
assert cfg['AUTOUPDATE']['RELEASECFG'].endswith('/main/release.cfg')
for name in ('release.cfg','prerelease.cfg'):
    assert 'VERSION=2.0.0' in (ROOT/name).read_text(), 'Final feed version mismatch'
    assert '/releases/download/v2.0.0/VELUX_Active_Connect_v2.0.0.zip' in (ROOT/name).read_text(), 'Final release URL mismatch'

for name in ('postinstall.sh','preupgrade.sh','postupgrade.sh','bin/event_watchdog.sh','bin/control_watchdog.sh'):
    assert (ROOT/name).is_file()
assert (ROOT/'bin/hap_migration_worker.py').is_file()
assert 'runuser -u loxberry' in (ROOT/'bin/event_watchdog.sh').read_text()
assert 'runuser -u loxberry' in (ROOT/'bin/control_watchdog.sh').read_text()
assert 'hap_migration_worker.py' in (ROOT/'bin/event_watchdog.sh').read_text()
assert 'existing_new_pairing' in (ROOT/'bin/hap_migration_worker.py').read_text()
assert 'safe_identity(OLD)!=safe_identity(NEW)' in (ROOT/'bin/hap_migration_worker.py').read_text()
assert 'Pair-Setup' not in (ROOT/'bin/event_setup.py').read_text().split('def diagnostic(')[1].split('def discover(')[0].replace('Never start Pair-Setup',''), 'Diagnostic unexpectedly triggers Pair-Setup'

code=(ROOT/'bin/webui.py').read_text()
assert 'class="udp-checkbox" data-role="none"' in code
assert 'grid-row:4!important' in code
assert 'td:nth-child(5)' in code
assert 'content:attr(data-label)!important' in code
assert not re.search(r'VERSION\s*=\s*2\.0\.0',code)

wiki=(ROOT/'wiki/velux_active_connect.txt').read_bytes()
assert wiki==(ROOT/'wiki/velux_active_connect.dokuwiki.txt').read_bytes(), 'DokuWiki copies diverged'
assert wiki.count(b'\n')>400 and b'\\n' not in wiki, 'Malformed escaped newlines in Wiki'
for token in (b'mDNS',b'Eventstream',b'KIG300',b'KIX300',b'UDP',b'Automatik',b'HomeKit'):
    assert token in wiki, f'Missing wiki section {token}'
assert (ROOT/'RELEASE_v2.0.0.md').is_file()
assert b'2.0.0' in (ROOT/'README.md').read_bytes()
assert b'2.0.0' in (ROOT/'wiki/velux_active_connect.txt').read_bytes()
print('PASS: 2.0.0 final contract, KIG/KIX merge, release metadata, DokuWiki and mobile style')
