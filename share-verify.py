"""Exact post-integration source scope/identity verifier; no execution of target code."""
from pathlib import Path
import hashlib,json,plistlib,subprocess,sys

root=Path(sys.argv[1] if len(sys.argv)>1 else 'upstream').resolve()
manifest=json.loads(Path(__file__).with_name('share-final-source-manifest.json').read_text())
actual=subprocess.check_output(['git','diff','--cached','--name-only'],cwd=root,text=True).splitlines()
expected={entry['path'] for entry in manifest['files']}
if set(actual)!=expected:raise SystemExit('EXACT_SOURCE_SCOPE_MISMATCH')
subprocess.run(['git','diff','--cached','--check'],cwd=root,check=True)
for entry in manifest['files']:
 path=root/entry['path']
 if not path.is_file() or path.is_symlink():raise SystemExit('EXPECTED_REGULAR_SOURCE_MISSING')
 if hashlib.sha256(path.read_bytes()).hexdigest()!=entry['sha256']:raise SystemExit('SOURCE_SHA_MISMATCH:'+entry['path'])
for rel in ('Minis.entitlements','ShareExtension/ShareExtension.entitlements','FileProvider/FileProvider.entitlements','AgentWidget/AgentWidget.entitlements'):
 obj=plistlib.loads((root/'src/ios'/rel).read_bytes())
 if obj.get('com.apple.security.application-groups')!=['group.com.openminis.r74']:raise SystemExit('EXISTING_GROUP_IDENTITY_MISMATCH')
info=plistlib.loads((root/'src/ios/Info.plist').read_bytes())
schemes=[s for item in info.get('CFBundleURLTypes',[]) if item.get('CFBundleURLName')=='Minis Share' for s in item.get('CFBundleURLSchemes',[])]
if schemes!=['minis','minis-r73fulltest']:raise SystemExit('ROUTER_SCHEME_MISMATCH')
core=(root/'src/ios/Shared/SharedContainerStore.swift').read_text()
if 'ShareHandoff-v2' not in core or 'group.com.openminis.r74' not in core:raise SystemExit('SHARED_CORE_NOT_INTEGRATED')
project=(root/'src/ios/Minis.xcodeproj/project.pbxproj').read_text()
for name in ('com.openminis.r73fulltest','com.openminis.r73fulltest.ShareExtension','com.openminis.r73fulltest.FileProvider','com.openminis.r73fulltest.AgentWidget'):
 if project.count('PRODUCT_BUNDLE_IDENTIFIER = '+name+';')!=3:raise SystemExit('PRODUCT_IDENTITY_MISMATCH')
print('PASS_EXACT_SHARE_BUILD_INPUTS files='+str(len(actual))+'; source only, not device success')
