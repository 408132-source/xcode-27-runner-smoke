#!/usr/bin/env python3
"""Deterministic standard-library correctness fixture for R73 recordings."""
import array, base64, binascii, collections, datetime as dt, hashlib, io
import json, math, os, pathlib, queue, re, select, socket, statistics
import struct, tempfile, threading, zlib
checks=0
def ok(value):
 global checks
 if not value:raise RuntimeError('fixture assertion '+str(checks))
 checks+=1
for k in range(40):
 data={'unicode':'中文🙂','items':list(range(100)), 'nested':{'n':k,'v':None,'bool':True}}
 encoded=json.dumps(data,ensure_ascii=False,sort_keys=True)
 ok(json.loads(encoded)==data)
 raw=encoded.encode();ok(base64.b64decode(base64.b64encode(raw))==raw)
 ok(binascii.unhexlify(binascii.hexlify(raw))==raw)
 ok(zlib.decompress(zlib.compress(raw,k%10))==raw)
 chunk=struct.pack('<qI?d',-1234567,k,True,math.pi)
 vals=struct.unpack('<qI?d',chunk);ok(vals[:3]==(-1234567,k,True));ok(vals[3]==math.pi)
 value=dt.datetime(2026,1,2,3,4,5,tzinfo=dt.timezone.utc)+dt.timedelta(days=k,seconds=k)
 ok(dt.datetime.fromisoformat(value.isoformat())==value)
 ok(len(hashlib.blake2b(raw).digest())==64)
 ok(len(hashlib.blake2s(raw).digest())==32)
 ok(math.isclose(math.hypot(3,4),5));ok(statistics.mean(range(11))==5)
 ok(re.findall(r'\d+',f'item{k}-tail')==[str(k)])
 a=array.array('i',range(256));ok(list(array.array('i',a.tobytes()))==list(a))
 ok(collections.Counter('abacaba')['a']==4)
ok(hashlib.sha256(b'abc').hexdigest()=='ba7816bf8f01cfea414140de5dae2223b00361a396177a9cb410ff61f20015ad')
with tempfile.TemporaryDirectory(prefix='r73-python-') as directory:
 p=pathlib.Path(directory)/'fixture.json';p.write_text(encoded);ok(json.loads(p.read_text())==data)
 p.rename(p.with_suffix('.new'));ok(not p.exists())
a,b=socket.socketpair()
try:
 a.sendall(b'R73');ready,_,_=select.select([b],[],[],3);ok(ready==[b]);ok(b.recv(3)==b'R73')
finally:a.close();b.close()
q=queue.Queue();t=threading.Thread(target=lambda:q.put(sum(range(1000))))
t.start();ok(q.get(timeout=5)==499500);t.join(5);ok(not t.is_alive())
print('R73_FIXTURE_OK python',checks,flush=True)
