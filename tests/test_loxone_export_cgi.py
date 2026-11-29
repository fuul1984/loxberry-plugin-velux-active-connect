"""Simulated download CGI check: whitelist, content types, missing files."""
import os,pathlib,subprocess,tempfile
ROOT=pathlib.Path(__file__).resolve().parents[1]
with tempfile.TemporaryDirectory() as tmp:
    export=pathlib.Path(tmp)/'exports';export.mkdir()
    (export/'loxone_udp_inputs.csv').write_text('label,value\nCO2,412\n',encoding='utf-8')
    env={**os.environ,'LBPDATADIR':tmp,'PERL5LIB':str(ROOT/'tests/perlstub')}
    script=str(ROOT/'webfrontend/htmlauth/export.cgi')
    def run(q):
        return subprocess.run(['perl',script],env={**env,'QUERY_STRING':q,'REQUEST_METHOD':'GET'},stdout=subprocess.PIPE,stderr=subprocess.PIPE,timeout=15)
    data=run('file=loxone_udp_inputs.csv')
    assert data.returncode==0,data.stderr
    assert b'text/csv' in data.stdout and b'CO2,412' in data.stdout
    assert b'filename="loxone_udp_inputs.csv"' in data.stdout
    assert b'400 Bad Request' in run('file=../../config.json').stdout
    assert b'404 Not Found' in run('file=loxone_velux_export.xml').stdout
    print('PASS: Loxone-Export CGI whitelist, CSV content and missing asset responses')
