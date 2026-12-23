"""Validate unsigned Apple app + share extension artifacts; signatures/runtime not claimed."""
from pathlib import Path
import hashlib,json,plistlib,struct,sys,uuid

def macho(path):
 size=path.stat().st_size
 with path.open('rb') as f:
  h=f.read(32)
  if len(h)!=32 or struct.unpack_from('<I',h)[0]!=0xfeedfacf:raise ValueError('expected thin little-endian Mach-O 64')
  _,cpu,sub,kind,ncmds,cmdbytes,_,_=struct.unpack('<IiiIIIII',h)
  if cpu!=0x100000c or ncmds>4096 or cmdbytes>16*1024*1024 or 32+cmdbytes>size:raise ValueError('Mach-O layout or architecture invalid')
  cmds=f.read(cmdbytes);off=0;uid=None;platform=None;minimum=None;sdk=None
  for _ in range(ncmds):
   if off+8>len(cmds):raise ValueError('truncated load command')
   cmd,length=struct.unpack_from('<II',cmds,off)
   if length<8 or off+length>len(cmds):raise ValueError('invalid load command size')
   if cmd==0x1b:
    if length<24:raise ValueError('invalid UUID command')
    uid=str(uuid.UUID(bytes=cmds[off+8:off+24])).upper()
   if cmd==0x32:
    if length<24:raise ValueError('invalid build command')
    platform,minimum,sdk=struct.unpack_from('<III',cmds,off+8)
   off+=length
  if off!=len(cmds) or not uid:raise ValueError('command count or UUID missing')
  if kind!=2:raise ValueError('expected application/extension executable')
  f.seek(0);digest=hashlib.sha256()
  for block in iter(lambda:f.read(1048576),b''):digest.update(block)
 return {'bytes':size,'sha256':digest.hexdigest(),'uuid':uid,'cputype':cpu,'cpusubtype':sub,'filetype':kind,'platform':platform,'minimum_version_raw':minimum,'sdk_version_raw':sdk}

def main():
 app=Path(sys.argv[1]).resolve();out=Path(sys.argv[2]);source=Path(sys.argv[3]).resolve()
 if out.exists():raise SystemExit('receipt output already exists')
 manifests=[]
 for relative,ident in [('', 'com.openminis.r73fulltest'),('PlugIns/MinisShare.appex','com.openminis.r73fulltest.ShareExtension')]:
  bundle=app/relative
  info=plistlib.loads((bundle/'Info.plist').read_bytes())
  if info.get('CFBundleIdentifier')!=ident:raise SystemExit('BUILT_PRODUCT_IDENTITY_MISMATCH')
  name=info.get('CFBundleExecutable')
  if not isinstance(name,str) or Path(name).name!=name:raise SystemExit('BUILT_EXECUTABLE_NAME_INVALID')
  meta=macho(bundle/name)
  if meta['platform']!=2:raise SystemExit('EXPECTED_IOS_ARTIFACT')
  if relative and info.get('NSExtension',{}).get('NSExtensionPointIdentifier')!='com.apple.share-services':raise SystemExit('SHARE_EXTENSION_POINT_MISSING')
  if not relative:
   schemes=[s for t in info.get('CFBundleURLTypes',[]) for s in t.get('CFBundleURLSchemes',[])]
   if not {'minis','minis-r73fulltest'}.issubset(schemes):raise SystemExit('ROUTER_SCHEME_NOT_IN_APP')
  manifests.append({'relative_bundle':relative or '.', 'bundle_id':ident,'version':info.get('CFBundleShortVersionString'),'build':info.get('CFBundleVersion'),'macho':meta})
 for name in ['MinisFileProvider.appex','AgentWidgetExtension.appex']:
  if not (app/'PlugIns'/name/'Info.plist').is_file():raise SystemExit('PREEXISTING_EMBEDDED_PRODUCT_MISSING')
 source_pin=Path(__file__).with_name('share-final-source-manifest.json').read_bytes()
 result={'status':'APPLE_BUILD_AND_UNSIGNED_PACKAGE_STRUCTURE_ONLY','products':manifests,
 'source_manifest_sha256':hashlib.sha256(source_pin).hexdigest(),'signing':'DISABLED_NOT_VERIFIED','device_runtime':'NOT_RUN','current_chat_delivery':'NOT_VERIFIED'}
 out.write_text(json.dumps(result,sort_keys=True,indent=2));print(json.dumps(result,sort_keys=True))
if __name__=='__main__':main()
