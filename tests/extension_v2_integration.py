#!/usr/bin/env python3
import hashlib, json, os, subprocess, sys, tempfile
from pathlib import Path
bin_path = Path(sys.argv[1] if len(sys.argv) > 1 else './harness').resolve()
entry = Path(sys.argv[2] if len(sys.argv) > 2 else './harness-tool-echo').resolve()
with tempfile.TemporaryDirectory(prefix='harness-ext-v2-') as td:
    root = Path(td)
    ws = root/'ws'; ws.mkdir()
    env = os.environ.copy()
    env.update({'HOME': str(root/'home'), 'XDG_CONFIG_HOME': str(root/'config'), 'XDG_STATE_HOME': str(root/'state'), 'XDG_DATA_HOME': str(root/'data')})
    for k in ('home','config','state','data'): (root/k).mkdir()
    manifest = {'id':'tool-echo','version':'1.0.0','api_version':2,'entry_point':'bin/tool-echo','capabilities':['tools'],'permissions':[],'dependencies':[],'sha256':hashlib.sha256(entry.read_bytes()).hexdigest(),'config_schema':{'type':'object','properties':{}}}
    mf = root/'manifest.json'; mf.write_text(json.dumps(manifest))
    def run(*args):
        return subprocess.run([str(bin_path), *args], cwd=ws, env=env, capture_output=True, timeout=30)
    r = run('extension','install',str(mf),str(entry),'--json')
    assert r.returncode == 0, (r.returncode, r.stdout, r.stderr)
    r = run('extension','call','tool-echo','tools','list','{}','--json')
    assert r.returncode == 0, (r.returncode, r.stdout, r.stderr)
    resp = json.loads(r.stdout)
    assert resp['ok'] and json.loads(resp['payload'])[0]['name'] == 'echo_text', resp
    r = run('extension','call','tool-echo','tools','call',json.dumps({'name':'echo_text','arguments':{'text':'hi'}}),'--json')
    assert r.returncode == 0, (r.returncode, r.stdout, r.stderr)
    resp = json.loads(r.stdout)
    assert resp['ok'] and json.loads(resp['payload'])['content'][0]['text'] == 'echo:hi', resp
    r = run('extension','call','tool-echo','tools','call',json.dumps({'name':'missing','arguments':{}}),'--json')
    assert r.returncode != 0, (r.returncode, r.stdout, r.stderr)
    print('ok: extension v2 tools protocol checks')
