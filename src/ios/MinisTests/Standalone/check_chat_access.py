"""Extract production policy and filesystem primitives, never a shadow implementation."""
from pathlib import Path
import argparse, subprocess, tempfile, shutil
s = Path(__file__).resolve().parent
chat = s.parents[1] / 'Agent/Chat'
def block(file, title):
    v=(chat/file).read_text()
    return '\n'+v.split('// BEGIN '+title,1)[1].split('// END '+title,1)[0]+'\n'
policy=block('ChatModels.swift','SessionPermissionProfile')
io=block('AIChatViewModel+FileTools.swift','ScopedWorkspace')
dispatch=(chat/'AIChatViewModel+ConcurrentTools.swift').read_text()
assert dispatch.index('guard sessionPermissionProfile.allows(')<dispatch.index('let loopPreCheck')<dispatch.index('guard await authorizeTool(')<dispatch.index('ScopedWorkspace.shared.perform(')<dispatch.index('switch dispatchName')
for fn, marker in [('AIChatViewModel+Persistence.swift','.promote(chatAccess,'),('ChatStore+SessionCRUD.swift','.seed(session.id,'),('AIChatViewModel+SystemPrompt.swift','+ chatAccess.prompt'),('AIChatViewModel+ToolDefinitions.swift','sessionPermissionProfile.allows(')]:
    assert marker in (chat/fn).read_text(), fn
arg=argparse.ArgumentParser()
arg.add_argument('--minis-linux',action='store_true')
linux=arg.parse_args().minis_linux
root=Path('/opt/minis-swift-linux/6.0.3-focal/rootfs')
with tempfile.TemporaryDirectory(dir=root/'work' if linux else None,prefix='chat-access-') as tmp:
    real=Path(tmp)
    dest='/work/'+real.name if linux else tmp
    (real/'Policy.swift').write_text('import Foundation\n#if canImport(Darwin)\nimport Darwin\n#else\nimport Glibc\n#endif\n'+policy+io)
    shutil.copyfile(s/'ChatAccessRuntimeTests.swift',real/'Tests.swift')
    cmd=['minis-swift-linux'] if linux else ['swiftc']
    subprocess.run(cmd+['-parse-as-library',dest+'/Policy.swift',dest+'/Tests.swift','-o',dest+'/tests'],check=True)
    run=['chroot',str(root),'/usr/bin/env','-i','HOME='+dest,'TMPDIR='+dest,'LD_LIBRARY_PATH=/usr/lib/swift/linux:/usr/lib/swift/host:/usr/lib'] if linux else []
    subprocess.run(run+[dest+'/tests'],check=True)
