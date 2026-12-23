#!/usr/bin/env python3
"""Bounded local HTTP, SQLite, image, numpy and verified TLS fixtures."""
import io,json,os,pathlib,ssl,sqlite3,subprocess,sys,threading
from http.server import BaseHTTPRequestHandler,HTTPServer
MODE=sys.argv[1]
def require(v):
 if not v:raise RuntimeError('R73 fixture check failed: '+MODE)
if MODE=='imaging':
 from PIL import Image,ImageFilter,ImageOps
 import numpy as np
 rng=np.random.default_rng(7301);a=rng.integers(0,256,(384,512,3),dtype=np.uint8)
 for n in range(10):
  im=Image.fromarray(a,'RGB').rotate(n*3).filter(ImageFilter.GaussianBlur(1.5))
  im=ImageOps.mirror(im).resize((256,192))
  for fmt in ['PNG','JPEG','WEBP']:
   stream=io.BytesIO();im.save(stream,format=fmt);stream.seek(0)
   out=Image.open(stream);out.load();require(out.size==(256,192))
elif MODE=='numpy':
 import numpy as np
 a=np.arange(20000,dtype=np.int64).reshape(200,100)
 for n in range(30):
  require(int(a.sum())==199990000);require(np.array_equal(np.sort(a[::-1],axis=0),a))
  require(np.all((a*3-a*2)==a))
  stream=io.BytesIO();np.save(stream,a);stream.seek(0);require(np.array_equal(np.load(stream),a))
  require(np.allclose(np.mean(a,axis=1),np.arange(200)*100+49.5))
elif MODE=='sqlite':
 c=sqlite3.connect(':memory:');c.execute('create table row(k integer primary key,v text)')
 c.executemany('insert into row values (?,?)',[(i,json.dumps({'i':i})) for i in range(5000)])
 for n in range(20):require(c.execute('select sum(k) from row').fetchone()[0]==12497500)
 require(c.execute("select json_extract(v,'$.i') from row where k=123").fetchone()[0]==123)
 c.execute('create index row_v on row(v)');c.commit();c.close()
elif MODE=='tls':
 class Handler(BaseHTTPRequestHandler):
  def do_GET(self):
   data=b'{"r73":true}';self.send_response(200);self.send_header('Content-Length',str(len(data)));self.end_headers();self.wfile.write(data)
  def log_message(self,*args):pass
 base=pathlib.Path('/tmp/r73/certs');http=HTTPServer(('127.0.0.1',0),Handler)
 server=ssl.SSLContext(ssl.PROTOCOL_TLS_SERVER);server.load_cert_chain(str(base/'server.crt'),str(base/'server.key'))
 http.socket=server.wrap_socket(http.socket,server_side=True);worker=threading.Thread(target=http.serve_forever,daemon=True);worker.start()
 ctx=ssl.create_default_context(cafile=str(base/'server.crt'))
 import urllib.request,hashlib,hmac
 try:
  for i in range(24):
   with urllib.request.urlopen('https://localhost:'+str(http.server_port)+'/',context=ctx,timeout=8) as r:require(json.load(r)=={'r73':True})
   require(len(hmac.new(b'key',b'data','sha256').digest())==32)
 finally:http.shutdown();worker.join(3);http.server_close()
else:raise SystemExit('unknown fixture mode')
print('R73_FIXTURE_OK '+MODE,flush=True)
