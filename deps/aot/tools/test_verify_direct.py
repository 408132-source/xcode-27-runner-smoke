"""Offline compiler/linker fixtures, not an Apple build. Run from repo root."""
import os, plistlib, shutil, struct, subprocess as sp, tempfile, unittest
from pathlib import Path
import verify_direct as v


class Gates(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.tmp = tempfile.TemporaryDirectory(prefix='direct-fixture-')
        cls.addClassCleanup(cls.tmp.cleanup)
        cls.base = Path(cls.tmp.name)
        cls.vector = struct.pack('<39Q', 10,20,76,16,8,16,24,*range(32))
        cls.abi = v.fingerprint(cls.vector)
        cls.images = [dict(file='aot_'+key+'.S', symbol=v.symbol(key), build_id=ident,
                           module=module, abi=cls.abi, translations=3)
                      for key,(ident,module) in v.IMAGES.items()]
        cls.objs = []
        for img in cls.images:
            # A real ARM64 object containing a synthetic AOT descriptor, without guest code.
            fields = bytearray(144)
            struct.pack_into('<II',fields,48,3,3)
            struct.pack_into('<4I',fields,64,20,76,16,int(cls.abi,16))
            struct.pack_into('<I20s',fields,96,20,bytes.fromhex(img['build_id']))
            asm = '''.section __TEXT,__ish_aot,regular,pure_instructions
.p2align 2
nop
ret
.section __DATA,__const
.p2align 3
.globl {symbol}
{symbol}:
.byte {data}
.text
Linit:
ret
.section __DATA,__mod_init_func,mod_init_funcs
.p2align 3
.quad Linit
'''.format(symbol=img['symbol'],data=','.join(map(str,fields)))
            obj=cls.base/(img['file'][:-2]+'.o')
            sp.run(['clang','-target','arm64-apple-ios16.0','-x','assembler','-c','-','-o',obj],input=asm,text=True,check=True)
            img['text_size']=v.inspect_aot_object(obj.read_bytes(),img)
            cls.objs.append(obj)
        cls.archive=cls.base/'libish_aot.a'
        sp.run(['llvm-ar','rcs',cls.archive,*cls.objs],check=True)
        main=cls.base/'main.o'
        sp.run(['clang','-target','arm64-apple-ios16.0','-x','c','-c','-','-o',main],
               input='int jit_describe(void){return 0;} int main(void){return jit_describe();}',text=True,check=True)
        # Build the guest with the actual pinned sources and Meson flags. Embed
        # it like kernel/vdso.c in a tiny iOS archive. Neither target is run.
        cls.guest = cls.base/'libvdso.so.elf'
        cls.copied = cls.base/'copy.elf'
        cls.libish = cls.base/'libish.a'
        sp.run([os.environ.get('GUEST_CLANG', 'clang'), '-target', 'aarch64-linux-gnu',
                '-fuse-ld=lld', '-o', cls.guest.resolve(), 'vdso.S', 'vdso.c', '-nostdlib',
                '-Wl,-T,vdso.lds', '-Wl,--hash-style,sysv', '-shared', '-fPIC', '-ffreestanding'],
               cwd='deps/ish/vdso/arm64', check=True)
        shutil.copyfile(cls.guest, cls.copied)
        embed = '''.data
.globl vdso_data
vdso_data:
.incbin "libvdso.so.elf"
.skip 2 * (1 << 12) - (. - vdso_data)
'''
        sp.run(['clang', '-target', 'arm64-apple-ios16.0', '-x', 'assembler', '-c', '-',
                '-o', 'kernel_vdso.c.o'], cwd=cls.base, input=embed, text=True, check=True)
        sp.run(['llvm-ar', 'rcs', cls.libish, cls.base/'kernel_vdso.c.o'], check=True)
        cls.bundle=cls.base/'Minis.app'
        # Build positive fixtures from the shipping plists, not the verifier's
        # expected values: a typo in either must break the test.
        source_dirs = {'MinisShare': 'ShareExtension', 'MinisFileProvider': 'FileProvider',
                       'AgentWidgetExtension': 'AgentWidget'}
        for path,(exe,suffix,minimum,_) in v.TARGETS.items():
            folder=cls.bundle/path
            folder.mkdir(parents=True,exist_ok=True)
            plist=dict(CFBundleExecutable=exe, CFBundleIdentifier='com.openminis.app'+suffix,
                       CFBundleShortVersionString='1.16', CFBundleVersion='1')
            source = Path('src/ios') / source_dirs.get(exe, '') / 'Info.plist'
            config = plistlib.loads(source.read_bytes())
            if path == '.':
                plist['CFBundleURLTypes'] = config['CFBundleURLTypes']
            else:
                ext = plist['NSExtension'] = config['NSExtension']
                if exe == 'MinisFileProvider':
                    ext['NSExtensionPrincipalClass'] = ext['NSExtensionPrincipalClass'].replace(
                        '$(PRODUCT_MODULE_NAME)', exe)
                if exe == 'MinisShare':
                    # Synthetic resource layout only. No ibtool or UIKit on Linux.
                    cls.storyboard = folder/'MainInterface.storyboardc'
                    cls.storyboard.mkdir()
                    (cls.storyboard/'Info.plist').write_bytes(plistlib.dumps({'fixture': True}))
                    (cls.storyboard/'View.nib').write_bytes(b'fixture only')
            (folder/'Info.plist').write_bytes(plistlib.dumps(plist))
            args=['ld64.lld','-arch','arm64','-platform_version','ios','16.2' if minimum==0x100200 else '16.0',
                  '26.5','-no_adhoc_codesign','-o',folder/exe,main]
            if path=='.':
                args += ['-force_load', cls.archive, '-force_load', cls.libish, '-map', cls.base/'map.txt']
            sp.run(args,check=True)
        cls.map=(cls.base/'map.txt').read_text()
        root=cls.bundle/'alpine-rootfs.zip'
        root.write_bytes(b'fixture only')
        cls.report = {'sdk': '26.5', 'images': cls.images,
                      'vdso': v.vdso_receipt(cls.guest, cls.copied, cls.libish),
                      'inputs': {'deps/resources/alpine-rootfs.zip': v.digest(root),
                                 str(v.VDSO): v.digest(cls.guest), str(v.VDSO_COPY): v.digest(cls.copied)}}

    def test_sdk_and_deployment(self):
        targets = v.check_bundle(self.bundle, self.report, self.map)
        for path, (exe, _, minimum, _) in v.TARGETS.items():
            self.assertEqual(targets[exe]['version'], (2, minimum, 0x1a0500))
            binary = self.bundle/path/exe
            original = binary.read_bytes()
            # Mutate only LC_BUILD_VERSION on one fixture at a time.
            start = 32
            for _ in range(struct.unpack_from('<I', original, 16)[0]):
                cmd, size = struct.unpack_from('<II', original, start)
                if cmd == 0x32:
                    break
                start += size
            self.assertEqual(cmd, 0x32)
            try:
                for field, value in [(12, minimum + 0x100), (16, 0x1b0100)]:
                    changed = bytearray(original)
                    struct.pack_into('<I', changed, start + field, value)
                    binary.write_bytes(changed)
                    with self.subTest(exe=exe, field=field), self.assertRaisesRegex(ValueError, 'deployment/SDK drift: '+exe):
                        v.check_bundle(self.bundle, self.report, self.map)
            finally:
                binary.write_bytes(original)
        for sdk, reason in [(None, 'unsupported SDK'), ('26.6', 'unsupported SDK'), ('27.1', 'deployment/SDK drift')]:
            report = dict(self.report, sdk=sdk)
            if sdk is None:
                del report['sdk']
            with self.subTest(sdk=sdk), self.assertRaisesRegex(ValueError, reason):
                v.check_bundle(self.bundle, report, self.map)

    def test_runtime_link_symbol(self):
        row, = [s for s in self.map.splitlines() if s.rstrip().endswith(' _jit_describe')]
        for replacement in [row+'_other', row+'\n'+row, '# Dead Stripped Symbols:\n'+row]:
            text = self.map.replace(row, replacement)
            if replacement.startswith('#'):
                text = self.map.replace(row, '') + '\n' + replacement
            with self.subTest(row=replacement), self.assertRaisesRegex(ValueError, 'runtime in link map'):
                v.check_map(text, self.images)

    def test_mode(self):
        for mode, values in v.MODES.items():
            env=dict(zip(('CONFIGURATION','BUILD_TYPE','MINIS_JIT_EMIT'), values))
            v.validate_mode(mode,env)
            for k in env:
                with self.assertRaises(ValueError): v.validate_mode(mode,dict(env,**{k:'bad'}))

    def test_probe(self):
        jit=Path('deps/ish/asbestos/guest-arm64/jit.c')
        self.assertEqual(v.digest(jit),v.JIT)
        src=v.probe_source(jit.read_text())
        self.assertNotIn('entry_off()',src)
        self.assertIn('sizeof(struct aot_trans)',src)
        for emit in (False,True):
            row=dict(directory=str(Path.cwd()),file=str(jit),arguments=['clang','-arch','arm64','-DISH_JIT=1']+
                     ([] if emit else ['-DISH_JIT_NO_EMIT=1'])+['-MD','-MF','a.d','-o','a.o','-c',str(jit)])
            self.assertNotIn('a.o',v.jit_flags([row],emit,jit)[1])
            with self.assertRaises(ValueError): v.jit_flags([row],not emit,jit)
        with self.assertRaises(ValueError): v.fingerprint(self.vector[:-1])
        with self.assertRaises(ValueError): v.fingerprint(bytes(len(self.vector)))

    def test_archive(self):
        entries=v.run('llvm-ar','t',self.archive).splitlines()
        v.check_members(entries)
        for index in ('__.SYMDEF', '__.SYMDEF SORTED', '__.SYMDEF_64', '__.SYMDEF_64 SORTED'):
            with self.subTest(index=index):
                v.check_members([index] + entries)
                for invalid in ([index, index] + entries, entries + [index], [index] + entries[:1]):
                    with self.assertRaisesRegex(ValueError, 'unexpected/stub AOT archive'):
                        v.check_members(invalid)
        for invalid in ([], ['aot_none.o'], entries[:1], entries*2, ['__.SYMDEF.old'] + entries):
            with self.assertRaises(ValueError): v.check_members(invalid)
        for obj in self.objs:
            self.assertEqual(sp.check_output(['llvm-ar','p',self.archive,obj.name]),obj.read_bytes())
        v.check_images(self.images,self.abi)
        for k,val in [('abi','00000000'),('symbol','wrong'),('build_id','wrong'),('translations',0),('file','aot_none.S')]:
            with self.assertRaises(ValueError): v.check_images([dict(self.images[0],**{k:val}),self.images[1]],self.abi)

    def test_aot_link_owners(self):
        owners = [line for line in self.map.splitlines() if 'libish_aot.a(' in line]
        self.assertEqual(len(owners), len(self.images))
        first, second = owners
        symbol = self.images[0]['symbol']
        row, = [line for line in self.map.splitlines() if line.rstrip().endswith(' '+symbol)]
        indexed = self.map.replace('libish_aot.a(', 'libish_aot.a[3](')
        self.assertEqual(v.check_bundle(self.bundle, self.report, indexed),
                         v.check_bundle(self.bundle, self.report, self.map))
        conflict = first.split(']', 1)[0] + '] other.o'
        swapped = first.split(']', 1)[0] + ']' + second.split(']', 1)[1]
        swapped2 = second.split(']', 1)[0] + ']' + first.split(']', 1)[1]
        for case, text, reason in [
            ('prefix', self.map.replace('libish_aot.a(', 'old-libish_aot.a('), 'AOT input'),
            ('indexed prefix', indexed.replace('libish_aot.a', 'old-libish_aot.a'), 'AOT input'),
            ('duplicate input', self.map.replace(first, first+'\n'+first), 'AOT input'),
            ('owner reused', self.map.replace(first, first+'\n'+conflict), 'AOT owner'),
            ('swapped', self.map.replace(first, swapped).replace(second, swapped2), 'AOT symbol'),
            ('duplicate symbol', self.map.replace(row, row+'\n'+row), 'AOT symbol'),
            ('stripped', self.map.replace(row, '')+'\n# Dead Stripped Symbols:\n'+row, 'AOT symbol')]:
            with self.subTest(case=case), self.assertRaisesRegex(ValueError, reason):
                v.check_bundle(self.bundle, self.report, text)

    def test_bundle(self):
        result=v.check_bundle(self.bundle,self.report,self.map)
        self.assertEqual(len(result),4)
        self.assertEqual(len(result['Minis']['aot']['addresses']),2)
        for invalid in (self.map.replace('arm64','arm64e'), self.map.replace('libish_aot.a','stub.a'),
                        self.map.replace(self.images[0]['symbol'],'_missing'), self.map+'\naot_none.o'):
            with self.assertRaises(ValueError): v.check_bundle(self.bundle,self.report,invalid)
        self.assertEqual(result['Minis']['vdso']['sha256'], v.digest(self.guest))
        self.assertTrue(all('vdso' not in value for key, value in result.items() if key != 'Minis'))
        bad_inputs = {**self.report['inputs'], 'deps/resources/alpine-rootfs.zip': 'bad'}
        with self.assertRaisesRegex(ValueError, 'bundled rootfs drift'):
            v.check_bundle(self.bundle, dict(self.report, inputs=bad_inputs), self.map)
        for field,val in [('abi','00000000'),('build_id','0'*40),('translations',1)]:
            bad=[dict(self.images[0],**{field:val}),self.images[1]]
            with self.assertRaises(ValueError): v.check_bundle(self.bundle,dict(self.report,images=bad),self.map)
        target=self.base/'out.zip'
        self.assertEqual(v.archive_app(self.bundle,target)['count'],11)  # Includes storyboard metadata and nib.
        with self.assertRaises(FileExistsError): v.archive_app(self.bundle,target)

    def test_share_contract(self):
        self.assertEqual(v.check_source_groups(Path('src/ios')), 'group.com.openminis.app')
        for component, keys, value, reason in [
            ('.', 'CFBundleURLTypes', [], 'minis URL scheme'),
            ('PlugIns/MinisShare.appex', 'NSExtension.NSExtensionAttributes.NSExtensionActivationRule.NSExtensionActivationSupportsFileWithMaxCount', 0, 'wrong share limit: File'),
            ('PlugIns/MinisFileProvider.appex', 'NSExtension.NSExtensionFileProviderDocumentGroup', 'other', 'wrong File Provider group'),
            ('PlugIns/AgentWidgetExtension.appex', 'CFBundleVersion', '2', 'bundle version mismatch')]:
            with self.subTest(component=component):
                path = self.bundle/component/'Info.plist'
                original = path.read_bytes()
                info = node = plistlib.loads(original)
                *parents, key = keys.split('.')
                for parent in parents:
                    node = node[parent]
                node[key] = value
                try:
                    path.write_bytes(plistlib.dumps(info))
                    with self.assertRaisesRegex(ValueError, reason):
                        v.check_bundle(self.bundle, self.report, self.map)
                finally:
                    path.write_bytes(original)

    def test_vdso_image(self):
        image = self.guest.read_bytes()
        self.assertIn('#define VDSO_PAGES 2', Path('deps/ish/tools/ptraceomatic-config.h').read_text())
        self.assertEqual(self.report['vdso']['bytes'], len(image))
        self.assertGreater(self.report['vdso']['sigreturn'], 0)
        for label, data, reason in [
            ('empty', b'', 'size or format'), ('oversize', image.ljust(v.VDSO_SIZE+1, b'\0'), 'size or format'),
            ('wrong arch', image[:18]+b'\x3e\0'+image[20:], 'not an AArch64'),
            ('truncated', image[:64], 'program headers'),
            ('missing export', image.replace(b'__kernel_rt_sigreturn', b'__kernel_rt_sigreturX'), 'sigreturn')]:
            with self.subTest(case=label), self.assertRaisesRegex(ValueError, reason):
                v.inspect_vdso(data)

    def test_vdso_receipt(self):
        stale = self.base/'stale.elf'
        stale.write_bytes(self.guest.read_bytes()[:-1])
        with self.assertRaisesRegex(ValueError, 'stale VDSO resource copy'):
            v.vdso_receipt(self.guest, stale, self.libish)
        doubled = self.base/'duplicate.a'
        doubled.write_bytes(self.libish.read_bytes() * 2)
        for lib in (self.archive, doubled):
            with self.subTest(library=lib.name), self.assertRaisesRegex(ValueError, 'ambiguous VDSO in libish'):
                v.vdso_receipt(self.guest, self.copied, lib)
        for key in (v.VDSO, v.VDSO_COPY):
            inputs = {**self.report['inputs'], str(key): 'bad'}
            with self.subTest(input=key), self.assertRaisesRegex(ValueError, 'inconsistent VDSO receipt'):
                v.check_bundle(self.bundle, dict(self.report, inputs=inputs), self.map)

    def test_vdso_linkage(self):
        blob = (self.bundle/'Minis').read_bytes()
        _, sections = v.macho(blob)
        receipt = self.report['vdso']
        row, = [line for line in self.map.splitlines() if line.rstrip().endswith(' vdso_data')]
        owner, = [line for line in self.map.splitlines() if 'libish.a(' in line]
        for label, linkmap, reason in [
            ('dead', self.map.replace(row, '')+'\n# Dead Stripped Symbols:\n'+row, 'live vdso_data'),
            ('duplicate', self.map.replace(row, row+'\n'+row), 'live vdso_data'),
            ('other library', self.map.replace('libish.a(', 'old-libish.a('), 'link input'),
            ('ambiguous owner', self.map.replace(owner, owner+'\n'+owner), 'link input'),
            ('bad address', self.map.replace(row, row.replace(row.split()[0], '0x0', 1)), 'outside linked data')]:
            with self.subTest(case=label), self.assertRaisesRegex(ValueError, reason):
                v.check_bundle(self.bundle, self.report, linkmap)
        indexed = self.map.replace('libish.a(', 'libish.a[3](')
        result = v.linked_vdso(blob, sections, indexed, receipt)
        self.assertEqual(result['address'], int(row.split()[0], 16))
        start, _, off = sections[b'__DATA', b'__data']
        for offset in (receipt['sigreturn'], v.VDSO_SIZE-1):
            altered = bytearray(blob)
            altered[off + result['address'] - start + offset] ^= 1
            with self.subTest(offset=offset), self.assertRaisesRegex(ValueError, 'linked VDSO drift'):
                v.linked_vdso(altered, sections, self.map, receipt)

    def test_extension_points(self):
        # Change only the temporary built product. Each extension must reject
        # another extension's valid identifier as well as malformed metadata.
        plugins = sorted((self.bundle/'PlugIns').glob('*.appex'))
        self.assertEqual(len(plugins), 3)
        for i, plugin in enumerate(plugins):
            path = plugin/'Info.plist'
            original = path.read_bytes()
            other = plistlib.loads((plugins[i-1]/'Info.plist').read_bytes())['NSExtension']
            try:
                for case, value in [('absent', None), ('wrong type', []), ('missing ID', {}),
                                    ('swapped ID', other)]:
                    with self.subTest(plugin=plugin.name, case=case):
                        info = plistlib.loads(original)
                        if value is None:
                            del info['NSExtension']
                        else:
                            info['NSExtension'] = value
                        path.write_bytes(plistlib.dumps(info))
                        with self.assertRaisesRegex(ValueError, 'wrong extension point: '+plugin.stem):
                            v.check_bundle(self.bundle, self.report, self.map)
            finally:
                path.write_bytes(original)
        self.assertEqual(len(v.check_bundle(self.bundle, self.report, self.map)), 4)

    def test_macho(self):
        raw=(self.bundle/'Minis').read_bytes()
        for offset, value in [(0,0),(4,7),(8,2),(12,1),(32,0x1d),(36,0)]:
            data=bytearray(raw)
            struct.pack_into('<I',data,offset,value)
            with self.assertRaises(ValueError): v.macho(data)
        with self.assertRaises(ValueError): v.macho(raw[:16])


if __name__ == '__main__':
    unittest.main(verbosity=2)
