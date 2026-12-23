#!/usr/bin/env python3
"""R73 isolated CI driver: no device/SSH credentials; all artifacts stay in runner work.
Training fixtures exercise correctness, not complete translation coverage.
"""
import argparse,concurrent.futures,hashlib,importlib.util,json,os,pathlib,re,shutil,signal,stat,subprocess,sys,tarfile,time,urllib.request,zipfile
ROOT=pathlib.Path(__file__).resolve().parents[1]
SCRIPTS=ROOT/'scripts';UP=ROOT/'upstream';ISH_SOURCE=UP/'deps/ish'
CONFIG=json.loads((SCRIPTS/'r73-aot-targets.json').read_text());LOCK=json.loads((SCRIPTS/'r73-apk-lock.json').read_text())
WORK=ROOT/'.r73-aot-work';REC=ISH_SOURCE/'build-record-r73';GUEST=WORK/'guest';SERVER=WORK/'server';EVIDENCE=ROOT/'r73-aot-evidence';AOT=UP/'deps/aot'
CLEAN_ENV=None

def require(ok,message):
 if not ok:raise RuntimeError(message)

def sha(path):
 h=hashlib.sha256()
 with pathlib.Path(path).open('rb') as f:
  for b in iter(lambda:f.read(1024*1024),b''):h.update(b)
 return h.hexdigest()

def run(argv,label,timeout=300,stdin=None,cwd=None,extra=None):
 print('R73_STEP '+label,flush=True)
 env=dict(CLEAN_ENV if CLEAN_ENV is not None else os.environ)
 if extra:env.update(extra)
 out=EVIDENCE/(label+'.log');out.parent.mkdir(parents=True,exist_ok=True)
 # A host process group is owned and always reaped; no retry of builds/fixtures.
 with out.open('wb') as f:
  p=subprocess.Popen(list(map(str,argv)),cwd=cwd or ROOT,env=env,stdin=subprocess.PIPE if stdin is not None else subprocess.DEVNULL,stdout=f,stderr=subprocess.STDOUT,start_new_session=True)
  try:p.communicate(stdin,timeout=timeout)
  except BaseException:
   try:os.killpg(p.pid,signal.SIGKILL)
   except ProcessLookupError:pass
   p.wait();raise
 require(p.returncode==0,f'{label} failed rc={p.returncode}; see {out}')
 return out

def guest(args,label,timeout=300,stdin=None,record=None):
 extra={}
 if record:extra={'ISH_JIT_PIC':'1','ISH_JIT_RECORD':str(record[0]),'ISH_JIT_RECORD_MOD':record[1]}
 return run([REC/'ish','-f',GUEST]+args,label,timeout,stdin,extra=extra)

def fetch(url,path,expected,size=None):
 require(url.startswith('https://dl-cdn.alpinelinux.org/alpine/'),'unapproved asset host')
 require(not path.exists(),'do not overwrite downloaded asset')
 with urllib.request.urlopen(urllib.request.Request(url,headers={'Accept-Encoding':'identity'}),timeout=60) as r:
  require(r.geturl().startswith('https://dl-cdn.alpinelinux.org/alpine/'),'unexpected redirect host')
  cap=48*1024*1024;data=r.read(cap+1)
 require(len(data)<=cap and (size is None or len(data)==size),'asset size mismatch')
 require(hashlib.sha256(data).hexdigest()==expected,'asset hash mismatch '+path.name)
 path.write_bytes(data)

def tar_stage(mapping,path):
 # Mapping is an explicit set of in-repo public fixture files or pinned packages.
 with tarfile.open(path,'w',format=tarfile.USTAR_FORMAT) as t:
  for source,name in mapping:
   require(not source.is_symlink() and source.is_file(),'unsafe staged file')
   require(not name.startswith('/') and '..' not in pathlib.PurePosixPath(name).parts,'unsafe staged name')
   t.add(source,arcname=name,recursive=False)
 return path.read_bytes()

def verify_guest_modules():
 libspec=importlib.util.spec_from_file_location('r73verify',SCRIPTS/'r73_aot_verify.py');m=importlib.util.module_from_spec(libspec);libspec.loader.exec_module(m)
 # Native files in fakefs data root have file contents even though symlinks have meta storage.
 result=[]
 for row in CONFIG['images']:
  p=GUEST/'data'/row['module'].lstrip('/')
  require(p.is_file() and not p.is_symlink(),'module missing '+row['module'])
  require(sha(p)==row['module_sha256'],'module differs after dependency solve '+row['module'])
  result.append({'module':row['module'],'sha256':sha(p),'build_id':row['build_id']})
 (EVIDENCE/'guest-modules.json').write_text(json.dumps(result,indent=2))

def update_catalog():
 cat=UP/'src/ios/Agent/ISH/AOJITCatalog.swift';data=cat.read_text();require(sha(cat)==CONFIG['catalog_sha256'],'unexpected initial catalog')
 for row in CONFIG['images']:
  before='file: "'+row['old_filename']+'", buildId: "'+row['old_build_id']+'", package: "'+row['old_package']+'"'
  after='file: "'+row['filename']+'", buildId: "'+row['build_id']+'", package: "'+row['package']+' '+row['version']+'"'
  require(data.count(before)==1,'catalog row not unique')
  data=data.replace(before,after,1)
 # The test manifest is derived from this frozen target config. It does not copy stale source expectations.
 cat.write_text(data)
 (EVIDENCE/'catalog-updated.sha256').write_text(sha(cat)+'\n')


def fixture(row):
 name=row['name'];mod=row['module']
 if name in ('musl','BusyBox'):return ['/bin/sh','/tmp/r73/shell.sh','shell'],'shell'
 if name=='Node.js':return ['/usr/bin/node','/tmp/r73/node.js'],'node'
 if name in ('Pillow','libwebp','libjpeg-turbo'):return ['/usr/bin/python3','/tmp/r73/python_packages.py','imaging'],'imaging'
 if name=='NumPy':return ['/usr/bin/python3','/tmp/r73/python_packages.py','numpy'],'numpy'
 if name=='SQLite':return ['/usr/bin/python3','/tmp/r73/python_packages.py','sqlite'],'sqlite'
 if name.startswith('OpenSSL'):return ['/usr/bin/python3','/tmp/r73/python_packages.py','tls'],'tls'
 if name=='PCRE2':return ['/bin/sh','/tmp/r73/shell.sh','pcre'],'pcre'
 if name.startswith('OpenSSH'):return ['/bin/sh','/tmp/r73/shell.sh','ssh'],'ssh'
 return ['/usr/bin/python3','/tmp/r73/python_stdlib.py'],'python'

def check_fixture(log,marker):
 text=log.read_text(errors='replace')
 require('R73_FIXTURE_OK '+marker in text,'fixture success marker absent')
 require(not re.search(r'Traceback|AssertionError|R73 fixture check failed|Segmentation fault|Address already in use|Permission denied|command not found',text),'fixture failure output')


UNAME_BEFORE='775895304b53a71b3898cabe0482c24d4cc3bc732b350551e2b0469284b211ea'
UNAME_AFTER='e7192f06ba8dd63d1c0342f2c174040dd86ebcc04784b1867cfbb0aa18f10390'

def patch_uname_source():
 # Exact public-source fix; reject drift or duplicate application before any build.
 p=ISH_SOURCE/'kernel/uname.c'
 require(p.is_file() and not p.is_symlink(),'uname source is not a regular file')
 before=p.read_bytes()
 require(hashlib.sha256(before).hexdigest()==UNAME_BEFORE,'uname source hash mismatch')
 old=b'    strcpy(uts->hostname, hostname);\n'
 new=b'    snprintf(uts->hostname, sizeof(uts->hostname), "%s", hostname);\n'
 require(before.count(old)==1,'uname copy anchor not unique')
 after=before.replace(old,new,1)
 require(hashlib.sha256(after).hexdigest()==UNAME_AFTER,'uname patched hash mismatch')
 p.write_bytes(after)
 require(sha(p)==UNAME_AFTER,'uname patched readback mismatch')
 receipt={'path':'kernel/uname.c','before_sha256':UNAME_BEFORE,'after_sha256':UNAME_AFTER,'replacements':1}
 (EVIDENCE/'uname-source-fix.json').write_text(json.dumps(receipt,indent=2)+'\n')
 return receipt

def prepare():
 require(sys.platform=='darwin' and os.uname().machine=='arm64','recording requires native Apple ARM64 runner')
 require(not WORK.exists() and not EVIDENCE.exists(),'unique recording attempt already exists')
 WORK.mkdir();EVIDENCE.mkdir()
 require(subprocess.check_output(['git','-C',str(ISH_SOURCE),'rev-parse','HEAD'],text=True).strip()==CONFIG['ish_commit'],'iSH commit mismatch')
 require(subprocess.check_output(['git','-C',str(UP),'rev-parse','HEAD'],text=True).strip()==CONFIG['upstream_commit'],'upstream commit mismatch')
 patch_uname_source()
 run([sys.executable,SCRIPTS/'test_r73_uname_bounds.py','--source',ISH_SOURCE/'kernel/uname.c','--header',ISH_SOURCE/'kernel/calls.h'],'uname-bounds-regression',180)
 run(['meson','setup',REC,ISH_SOURCE,'-Dguest_arch=arm64','-Dengine=asbestos','-Dkernel=ish','-Djit=true','-Djit_emit=true','-Db_ndebug=true','--buildtype=release'],'configure-recorder',180)
 run(['ninja','-C',REC,'ish','tools/fakefsify'],'build-recorder',1800)
 # A locally-built CLI recording tool may need standard macOS MAP_JIT entitlement. No iOS App is signed here.
 entitlement=WORK/'recorder-entitlements.plist';entitlement.write_text('<?xml version="1.0"?><!DOCTYPE plist PUBLIC "-//Apple//DTD PLIST 1.0//EN" "http://www.apple.com/DTDs/PropertyList-1.0.dtd"><plist version="1.0"><dict><key>com.apple.security.cs.allow-jit</key><true/></dict></plist>')
 run(['codesign','--sign','-','--entitlements',entitlement,REC/'ish'],'sign-local-mac-recorder',60)
 base=WORK/'base.tar.gz';fetch(CONFIG['base_archive']['url'],base,CONFIG['base_archive']['sha256'])
 run([REC/'tools/fakefsify',base,GUEST],'create-recording-guest',120)
 guest(['/bin/sh','-c','printf "nameserver 8.8.8.8\\n" > /etc/resolv.conf; mkdir -p /tmp/r73 /tmp/r73-apks'],'init-guest')
 packages=WORK/'apks';packages.mkdir()
 def download(p):fetch(p['url'],packages/p['filename'],p['sha256'],p['size'])
 with concurrent.futures.ThreadPoolExecutor(max_workers=4) as pool:list(pool.map(download,LOCK['packages']))
 staged=tar_stage([(packages/p['filename'],p['filename']) for p in LOCK['packages']],WORK/'packages.tar')
 guest(['/bin/sh','-c','set -e;tar xf - -C /tmp/r73-apks;apk verify /tmp/r73-apks/*.apk;apk add --no-network /tmp/r73-apks/*.apk'],'install-recording-packages',600,staged)
 verify_guest_modules()
 # Built-in rootfs remains minimal; only matched core packages are updated in a separate fresh rootfs later.
 cert=WORK/'certs';cert.mkdir()
 run(['openssl','req','-x509','-newkey','rsa:2048','-nodes','-keyout',cert/'server.key','-out',cert/'server.crt','-days','2','-subj','/CN=localhost','-addext','subjectAltName=DNS:localhost,IP:127.0.0.1'],'fixture-certificate',90)
 fixtures=[(p,p.name) for p in (SCRIPTS/'aot_fixtures').iterdir() if p.is_file() and p.suffix in ('.py','.sh','.js')]+[(cert/'server.crt','certs/server.crt'),(cert/'server.key','certs/server.key')]
 guest(['/bin/sh','-c','set -e;tar xf - -C /tmp/r73;chmod 600 /tmp/r73/certs/server.key'],'stage-fixtures',120,tar_stage(fixtures,WORK/'fixtures.tar'))
 # Generate ephemeral client keys in the recording guest only. Never persist keys in public artifacts.
 guest(['/bin/sh','-c','set -e;mkdir -p /root/.ssh;chmod 700 /root/.ssh;ssh-keygen -q -t ed25519 -N "" -f /root/.ssh/id_ed25519;ssh-keygen -q -t rsa -b 2048 -N "" -f /root/.ssh/id_rsa;cat /root/.ssh/*.pub > /root/.ssh/authorized_keys;chmod 600 /root/.ssh/authorized_keys;ssh-keygen -A;mkdir -p /var/empty;chmod 755 /var/empty;chown 0:0 /var/empty'],'create-ephemeral-fixture-keys',120)
 shutil.copytree(GUEST,SERVER,symlinks=True)
 guest(['/bin/sh','-c','set -e;printf "[127.0.0.1]:42373 " > /root/.ssh/known_hosts;cut -d" " -f1,2 /etc/ssh/ssh_host_ed25519_key.pub >> /root/.ssh/known_hosts;chmod 600 /root/.ssh/known_hosts'],'pin-fixture-host-key')
 return start_server()


def start_server():
 server_log=WORK/'fixture-sshd.log';stream=server_log.open('wb')
 argv=[str(REC/'ish'),'-f',str(SERVER),'/usr/sbin/sshd','-f','/dev/null','-D','-e','-p','42373','-o','ListenAddress=127.0.0.1','-o','PermitRootLogin=prohibit-password','-o','PasswordAuthentication=no','-o','KbdInteractiveAuthentication=no','-o','UseDNS=no','-o','Subsystem=sftp /usr/lib/ssh/sftp-server']
 p=subprocess.Popen(argv,cwd=ROOT,env=CLEAN_ENV,stdin=subprocess.DEVNULL,stdout=stream,stderr=subprocess.STDOUT,start_new_session=True)
 try:
  # Bounded initial readiness gate. Retrying idempotent fixture probes is not retrying a recording.
  ready=False
  for i in range(12):
   require(p.poll() is None,'fixture sshd exited; '+server_log.read_text(errors='replace')[-1000:])
   try:
    probe=guest(['/bin/sh','-c','ssh -p 42373 -o BatchMode=yes -o StrictHostKeyChecking=yes -o UserKnownHostsFile=/root/.ssh/known_hosts -o ConnectTimeout=2 root@127.0.0.1 "printf R73_READY"'],'fixture-ready-'+str(i),8)
    if 'R73_READY' in probe.read_text():ready=True;break
   except RuntimeError:
    pass
   time.sleep(.5)
  require(ready,'fixture sshd readiness deadline')
  return p,stream
 except BaseException:
  try:os.killpg(p.pid,signal.SIGKILL)
  except ProcessLookupError:pass
  p.wait();stream.close();raise


def record_all():
 recordings=WORK/'recordings';recordings.mkdir();require(not list(AOT.glob('aot_*.S')),'unexpected existing AOT sources')
 for idx,row in enumerate(CONFIG['images']):
  argv,marker=fixture(row);label=f'{idx:02d}-{row["symbol"]}';record=recordings/(row['symbol']+'.jsonl')
  check_fixture(guest(argv,'dry-'+label,240),marker)
  # Record each module in a fresh isolated host process, serially; no masked pipe/wait errors.
  check_fixture(guest(argv,'record-'+label,360,record=(record,row['module'])),marker)
  require(record.is_file() and record.stat().st_size>0,'empty raw recording')
  run(['python3',ISH_SOURCE/'tools/jit_aot/gen.py',record,REC/'ish',GUEST/'data',AOT/row['filename'],'--name',row['symbol']],'generate-'+label,300)
 run(['python3',SCRIPTS/'r73_aot_verify.py','verify-images','--aot-dir',AOT,'--targets',SCRIPTS/'r73-aot-targets.json','--recordings-dir',recordings,'--out',EVIDENCE/'aot-manifest.json'],'validate-25-images',300)
 # Save only the harmless header of a recording for iOS ABI proof; don't publish raw test recordings.
 with (recordings/(CONFIG['images'][0]['symbol']+'.jsonl')).open('rb') as f:first=f.readline(128*1024+1)
 require(0<len(first)<=128*1024,'record header bounds')
 (EVIDENCE/'recording-header.jsonl').write_bytes(first)
 update_catalog()
 run(['python3',SCRIPTS/'r73-aot-preflight.py','--catalog',UP/'src/ios/Agent/ISH/AOJITCatalog.swift','--aot-dir',AOT,'--manifest',EVIDENCE/'aot-manifest.json','--manifest-sha256',sha(EVIDENCE/'aot-manifest.json'),'--report',EVIDENCE/'inventory.json'],'inventory-preflight',300)
 # Package .S + manifest only, never the fixture root, client keys, test certificate key, or raw recordings.
 with tarfile.open(EVIDENCE/'aot-sources.tar.gz','w:gz',format=tarfile.PAX_FORMAT) as t:
  for row in CONFIG['images']:t.add(AOT/row['filename'],arcname=row['filename'],recursive=False)
  t.add(EVIDENCE/'aot-manifest.json',arcname='manifest.json',recursive=False)


def bundle_root():
 # Create a NEW minimal bundled root, not the recording root with test keys and SSH server.
 bundled=UP/'deps/resources/alpine-rootfs'
 require(not bundled.exists(),'bundled root unexpectedly exists before creation')
 cache=UP/'deps/.cache';cache.mkdir(parents=True,exist_ok=True)
 pinned_base=cache/'alpine-minirootfs-3.21.0-aarch64.tar.gz'
 require(not pinned_base.exists(),'unexpected unverified cached base')
 shutil.copyfile(WORK/'base.tar.gz',pinned_base)
 require(sha(pinned_base)==CONFIG['base_archive']['sha256'],'bundled base pin mismatch')
 run(['bash',UP/'deps/prepare_alpine_rootfs.sh','3.21'],'prepare-minimal-bundle',600)
 cores=[p for p in LOCK['packages'] if p['name'] in ('musl','libcrypto3','libssl3')]
 require(len(cores)==3,'exact three current core APKs')
 archive=tar_stage([(WORK/'apks'/p['filename'],p['filename']) for p in cores],WORK/'core-apks.tar')
 run([REC/'ish','-f',bundled,'/bin/sh','-c','set -e;mkdir -p /tmp/r73-core;tar xf - -C /tmp/r73-core;apk verify /tmp/r73-core/*.apk;apk add --no-network /tmp/r73-core/*.apk;rm -rf /tmp/r73-core'],'update-minimal-core-only',180,archive)
 # Files read via fakefs real data are exact pinned core payloads.
 for row in CONFIG['images']:
  if row['package'] in ('musl','libcrypto3','libssl3','busybox','zlib'):
   require(sha(bundled/'data'/row['module'].lstrip('/'))==row['module_sha256'],'bundled core changed '+row['module'])
 zip_path=UP/'deps/resources/alpine-rootfs.zip'
 with zipfile.ZipFile(zip_path,'w',compression=zipfile.ZIP_DEFLATED,compresslevel=6) as z:
  for p in sorted(bundled.rglob('*')):
   if p.name.endswith(('.db-wal','.db-shm')):continue
   require(not p.is_symlink(),'unexpected native symlink in new fakefs bundle')
   z.write(p,p.relative_to(bundled.parent).as_posix())
 (EVIDENCE/'bundled-rootfs.json').write_text(json.dumps({'sha256':sha(zip_path),'size':zip_path.stat().st_size,'fixture_private_keys_in_bundle':False,'core_target_count':5},indent=2))


def main():
 global CLEAN_ENV
 parser=argparse.ArgumentParser();parser.add_argument('--phase',choices=('record','abi'),required=True);args=parser.parse_args()
 # No inherited host JIT toggles/credentials should leak into recorder or guest commands.
 CLEAN_ENV={k:v for k,v in os.environ.items() if not k.startswith(('ISH_','GITHUB_','GH_','ACTIONS_RUNTIME_'))}
 if args.phase=='record':
  p,stream=prepare()
  try:record_all();bundle_root()
  finally:
   try:os.killpg(p.pid,signal.SIGTERM)
   except ProcessLookupError:pass
   try:p.wait(timeout=10)
   except subprocess.TimeoutExpired:os.killpg(p.pid,signal.SIGKILL);p.wait()
   stream.close()
 elif args.phase=='abi':
  require(sys.platform=='darwin','iOS ABI proof requires Apple build')
  run(['python3',SCRIPTS/'r73_aot_verify.py','abi','--ish-source',ISH_SOURCE,'--recording',EVIDENCE/'recording-header.jsonl','--compile-db',ISH_SOURCE/'build-ios/compile_commands.json','--out',EVIDENCE/'abi'],'verify-ios-abi',300)
 print('R73_PHASE_OK '+args.phase,flush=True)

if __name__=='__main__':main()
