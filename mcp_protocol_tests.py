#!/usr/bin/env python3
"""JSON-RPC errors retain IDs and notifications stay silent."""
import json, subprocess, tempfile
from pathlib import Path

HERE=Path(__file__).resolve().parent
UP=HERE/'upstream'
if not UP.exists():UP=HERE.parent/'public-build-validation'/'upstream'
SERVER=(UP/'src/ios/default_mount/usr/local/bin/minis-engineering-mcp').resolve()
with tempfile.TemporaryDirectory(prefix='minis-mcp-protocol-') as td:
    project=Path(td).resolve(); (project/'CMakeLists.txt').write_text('cmake_minimum_required(VERSION 3.16)\nproject(protocol NONE)\n')
    payload='\n'.join([
      json.dumps({'jsonrpc':'2.0','id':1,'method':'initialize','params':{'protocolVersion':'2025-06-18'}}),
      json.dumps({'jsonrpc':'2.0','id':2,'method':'tools/list','params':{}}),
      json.dumps({'jsonrpc':'2.0','id':900,'method':'tools/call','params':{'name':'project_plan','arguments':{'unexpected':1}}}),
      json.dumps({'jsonrpc':'2.0','id':901,'method':'not-a-method','params':{}}),
      json.dumps({'jsonrpc':'2.0','method':'ping','params':{}}),
      json.dumps({'jsonrpc':'2.0','id':902,'method':'ping','params':{}}),
      '{bad json',
    ])+'\n'
    run=subprocess.run(['/usr/bin/python3','-I','-B',str(SERVER),'--project',str(project)],
       input=payload,text=True,capture_output=True,timeout=20)
    assert run.returncode==0, (run.returncode,run.stderr)
    rows=[json.loads(x) for x in run.stdout.splitlines()]
    assert len(rows)==6, rows
    assert [r.get('id') for r in rows]==[1,2,900,901,902,None], rows
    assert rows[2]['error']['code']==-32602, rows[2]
    assert rows[3]['error']['code']==-32601, rows[3]
    assert rows[4]['result']=={}, rows[4]
    assert rows[5]['error']['code']==-32700, rows[5]
    assert 'Internal error' not in run.stdout
print('PASS JSON-RPC IDs, invalid params, unknown method, notification, and parse error')
