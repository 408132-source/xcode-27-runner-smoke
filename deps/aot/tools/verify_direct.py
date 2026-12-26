#!/usr/bin/env python3
"""Direct iOS CI gates. No app execution. Run from the repository root."""
import hashlib, json, os, re, shlex, struct, subprocess, sys, tempfile, zipfile
from pathlib import Path

ROOT = Path(__file__).resolve().parents[3]
sys.path.insert(0, str(ROOT / 'scripts'))
from minis_bundle_contract import TARGETS, check_source_groups, validate_app
import patch_ish_uname

MODES = {'release-aot': ('Release', 'release', 'false'), 'debug-jit': ('Debug', 'debug', 'true')}
ISH = '8a61cd5d3a6e226d6a56cfd556123b8658225f69'
JIT = 'be2c737e4ecdc9e1e1548af30a93a63296d88972c930bacad50e0430c6fea4e5'
IMAGES = {
    'busybox_1.37.0-r8': ('2f8b429ec88eacccb94c8bb23ec060ab4a028ee8', '/bin/busybox'),
    'musl_1.2.5-r8': ('384940f9110e809da953d6fbabcb31d297c217b5', '/lib/ld-musl-aarch64.so.1'),
}
LIBS = ['libish.a', 'libish_emu.a', 'libfakefs.a', 'libish_aot.a']
HOST_UNAME = Path('deps/ish/kernel/uname.c')


def require(test, message):
    if not test:
        raise ValueError(message)


def digest(path):
    h = hashlib.sha256()
    with Path(path).open('rb') as fp:
        for data in iter(lambda: fp.read(1024*1024), b''):
            h.update(data)
    return h.hexdigest()


def run(*args, cwd=None):
    return subprocess.check_output(args, cwd=cwd, text=True).strip()


def validate_mode(mode, env):
    configuration, build, emit = MODES[mode]
    require((env['CONFIGURATION'], env['BUILD_TYPE'], env['MINIS_JIT_EMIT']) == MODES[mode], 'matrix configuration drift')
    return configuration, build, emit == 'true'


def symbol(key):
    return '_ish_aot_module_' + re.sub('[.-]', '_', key)


def check_images(items, abi):
    require(len(items) == len(IMAGES) and re.fullmatch('[a-f0-9]{8}', abi) and int(abi, 16), 'bad image set or target ABI')
    for key, (ident, module) in IMAGES.items():
        match = [x for x in items if x['file'] == f'aot_{key}.S']
        require(len(match) == 1, 'missing or duplicate: ' + key)
        img = match[0]
        require((img['symbol'], img['build_id'], img['module'], img['abi']) == (symbol(key), ident, module, abi), 'wrong module or iOS ABI: ' + key)
        require(type(img['translations']) is int and img['translations'] > 0, 'empty image')


def check_members(members):
    # Darwin ar can expose the archive index that llvm-ar omits. Only one
    # leading index is metadata; do not silently filter extra objects.
    if members and members[0] in ('__.SYMDEF', '__.SYMDEF SORTED', '__.SYMDEF_64', '__.SYMDEF_64 SORTED'):
        members = members[1:]
    require(sorted(members) == sorted('aot_' + k + '.o' for k in IMAGES), 'unexpected/stub AOT archive')


def macho(blob, kind=2):
    require(len(blob) >= 32, 'truncated Mach-O')
    magic, cpu, subtype, ft, count, size, _, _ = struct.unpack_from('<8I', blob)
    require((magic, cpu, ft) == (0xfeedfacf, 0x100000c, kind) and subtype & 0xffffff == 0, 'not thin arm64 Mach-O of requested type')
    end = 32 + size
    require(end <= len(blob) and count <= size//8, 'load commands')
    p, versions, sections = 32, [], {}
    for _ in range(count):
        cmd, n = struct.unpack_from('<II', blob, p)
        require(n >= 8 and p+n <= end, 'invalid command length')
        require(cmd != 0x1d, 'unexpected code signature')
        if cmd == 0x32:
            require(n >= 24, 'short deployment command')
            versions.append(struct.unpack_from('<III', blob, p+8))
        if cmd == 0x19:
            require(n >= 72, 'short segment')
            nsects = struct.unpack_from('<I', blob, p+64)[0]
            require(72 + 80*nsects <= n, 'section bounds')
            for i in range(nsects):
                name, seg, addr, length, offset = struct.unpack_from('<16s16sQQI', blob, p+72+i*80)
                key = (seg.rstrip(b'\0'), name.rstrip(b'\0'))
                require(key not in sections, 'duplicate section')
                sections[key] = (addr, length, offset)
        p += n
    require(p == end and len(versions) == 1 and versions[0][0] == 2, 'expected iOS device slice')
    return versions[0], sections


def section(blob, sections, key):
    addr, length, off = sections[key]
    require(off >= 32 and length > 0 and off + length <= len(blob), 'missing/truncated section')
    return addr, blob[off:off+length]


def fingerprint(data):
    # Pinned jit.c: jit_abi() iterates the in-memory bytes of its uint64_t vector.
    require(len(data) == 39 * 8, 'unexpected JIT layout vector size')
    require(struct.unpack_from('<7Q', data) == (10, 20, 76, 16, 8, 16, 24), 'wrong JIT calling convention')
    h = 2166136261
    for b in data:
        h = ((h ^ b)*16777619) & 0xffffffff
    return '%08x' % (h or 1)


def jit_flags(db, emit, source):
    rows = [r for r in db if (Path(r['directory']) / r['file']).resolve() == source.resolve()]
    require(len(rows) == 1, 'jit.c compile command missing or ambiguous')
    row = rows[0]
    words = row.get('arguments') or shlex.split(row['command'])
    require(Path(words[0]).name == 'clang', 'unexpected cross compiler')
    args = []
    it = iter(words[1:])
    for word in it:
        if word in ('-o', '-MF', '-MQ', '-MT', '-MJ'):
            next(it)
        elif word in ('-c', '-MD', '-MMD', '-MP') or word == row['file']:
            continue
        else:
            require(not word.startswith('@'), 'unexpected response file')
            args.append(word)
    defs = [x for x in args if re.match(r'-[DU]ISH_JIT(?:=|_NO_EMIT|$)', x)]
    require(sorted(defs) == sorted(['-DISH_JIT=1'] + ([] if emit else ['-DISH_JIT_NO_EMIT=1'])), 'JIT flags drift')
    return row['directory'], args


def probe_source(src):
    # Use the production translation unit, generated cpu-offsets and target
    # compiler to materialise the ABI vector. Never execute an iOS object.
    vector = src.split('static uint32_t jit_abi(void) {', 1)[1].split('const uint64_t v[] = {', 1)[1].split('};', 1)[0]
    # Pinned implementation, pin_init(true), PIC on when AOT images are linked.
    vector = vector.replace('(uint64_t) prologue_words', 'sizeof(pin_guest) + 4').replace(
        'entry_off()', '4 * (sizeof(pin_guest) + 3)').replace('(uint64_t) n_pinned', 'sizeof(pin_guest)')
    return ('#include "asbestos/guest-arm64/jit.c"\n'
            '#if !TARGET_OS_IOS || TARGET_OS_SIMULATOR || !defined(__arm64__)\n#error device target required\n#endif\n'
            '__attribute__((used,section("__DATA,__minis_abi")))\n'
            'const uint64_t minis_target_layout[] = {' + vector + '};\n')


def ios_abi(build, emit):
    source = Path('deps/ish/asbestos/guest-arm64/jit.c')
    require(digest(source) == JIT, 'unexpected JIT translation unit')
    cwd, flags = jit_flags(json.loads((build/'compile_commands.json').read_text()), emit, source)
    with tempfile.TemporaryDirectory() as scratch:
        c = Path(scratch).resolve()/'layout.c'
        obj = c.with_suffix('.o')
        c.write_text(probe_source(source.read_text()))
        run('xcrun', '--sdk', 'iphoneos', 'clang', *flags, '-I'+str(Path('deps/ish').resolve()),
            '-c', c, '-o', obj, cwd=cwd)
        blob = obj.read_bytes()
        version, sections = macho(blob, 1)
        data = section(blob, sections, (b'__DATA', b'__minis_abi'))[1]
        return fingerprint(data), data.hex()


def common(mode):
    config, build, emit = validate_mode(mode, os.environ)
    revision = run('git', 'rev-parse', 'HEAD')
    require(revision == os.environ['GITHUB_SHA'] and run('git', '-C', 'deps/ish', 'rev-parse', 'HEAD') == ISH,
            'source revision changed')
    # The pinned iSH submodule has one explicit, reviewable host-name bounds fix.
    # Accept no other dirty input and bind the actual patched bytes into receipts.
    uname_sha = patch_ish_uname.validate(HOST_UNAME)
    outer = run('git', 'diff', '--name-only', 'HEAD', '--', 'deps/ish', 'src/ios/Agent', 'deps/aot/tools').splitlines()
    nested = run('git', '-C', 'deps/ish', 'diff', '--name-only', 'HEAD').splitlines()
    require(outer == ['deps/ish'] and nested == [str(HOST_UNAME).removeprefix('deps/ish/')],
            'unexpected tracked build input change')
    group = check_source_groups(ROOT / 'src/ios')
    return dict(source_app_group=group, revision=revision, ish=ISH, uname_patch_sha256=uname_sha, mode=mode, configuration=config, buildtype=build, jit_emit=emit,
                sdk=run('xcrun', '--sdk', 'iphoneos', '--show-sdk-version'), xcode=run('xcodebuild', '-version'))


# iSH kernel/vdso.c includes this guest ELF as bytes, padded to VDSO_PAGES.
# It is not a separate resource inside Minis.app.
VDSO = Path('deps/ish/build-ios/vdso/arm64/libvdso.so.elf')
VDSO_COPY = Path('deps/resources/libvdso.so.elf')
VDSO_SIZE = 2 * 4096  # pinned deps/ish/tools/ptraceomatic-config.h


def inspect_vdso(data):
    """Check the ARM64 guest layout read by iSH's vdso_symbol(), without running it."""
    require(64 <= len(data) <= VDSO_SIZE and data[:7] == b'\x7fELF\x02\x01\x01', 'bad VDSO size or format')
    require(struct.unpack_from('<HHI', data, 16) == (3, 183, 1), 'not an AArch64 shared VDSO')
    phoff, = struct.unpack_from('<Q', data, 32)
    stride, count = struct.unpack_from('<HH', data, 54)
    require(stride == 56 and 64 <= phoff <= len(data) - stride*count, 'bad VDSO program headers')
    headers = [struct.unpack_from('<IIQQQQQQ', data, phoff+i*stride) for i in range(count)]
    loads = [h for h in headers if h[0] == 1]
    dynamic = [h for h in headers if h[0] == 2]
    require(len(loads) == len(dynamic) == 1, 'expected one VDSO load and dynamic segment')
    _, flags, off, addr, _, limit, mem, _ = loads[0]
    require(flags == 5 and off == addr == 0 and phoff+stride*count <= limit <= len(data)
            and limit <= mem <= VDSO_SIZE, 'invalid VDSO load layout')
    _, _, start, va, _, size, _, _ = dynamic[0]
    require(va == start and size % 16 == 0 and start+size <= limit, 'bad VDSO dynamic bounds')
    tags = {}
    for tag, val in struct.iter_unpack('<QQ', data[start:start+size]):
        if tag == 0:
            break
        if tag in (4, 5, 6, 10, 11):
            require(tag not in tags, 'duplicate VDSO table')
            tags[tag] = val
    else:
        raise ValueError('unterminated VDSO dynamic table')
    # DT_HASH, DT_STRTAB, DT_SYMTAB, DT_STRSZ, DT_SYMENT. The guest uses
    # file-relative offsets, and takes its symbol count from the SysV hash.
    require(set(tags) == {4, 5, 6, 10, 11} and tags[11] == 24, 'missing or invalid VDSO tables')
    h, strings, symbols = tags[4], tags[5], tags[6]
    require(min(h, strings, symbols) > 0 and h+8 <= limit and strings+tags[10] <= limit,
            'bad VDSO table offset')
    buckets, n = struct.unpack_from('<II', data, h)
    require(buckets and n and h+8+4*(buckets+n) <= limit and symbols+24*n <= limit,
            'bad VDSO symbol count')
    names = data[strings:strings+tags[10]]
    matches = []
    for i in range(n):
        name, info, _, index, value, length = struct.unpack_from('<IBBHQQ', data, symbols+24*i)
        end = names.find(b'\0', name)
        require(end >= 0, 'bad VDSO symbol name')
        if names[name:end] == b'__kernel_rt_sigreturn':
            require(index and info & 15 == 2 and value > 0 and length > 0 and value+length <= limit,
                    'invalid VDSO sigreturn')
            matches.append(value)
    require(len(matches) == 1, 'missing or duplicate VDSO sigreturn')
    return dict(bytes=len(data), sha256=hashlib.sha256(data).hexdigest(), sigreturn=matches[0])


def vdso_receipt(source, copied, library):
    # Compare all three build outputs, not just the copy in deps/resources.
    for path in (source, copied):
        require(not path.is_symlink() and path.is_file() and 0 < path.stat().st_size <= VDSO_SIZE,
                'missing or oversized VDSO: '+str(path))
    data = source.read_bytes()
    receipt = inspect_vdso(data)
    require(copied.read_bytes() == data, 'stale VDSO resource copy')
    require(not library.is_symlink() and library.is_file(), 'missing libish archive')
    require(library.read_bytes().count(data.ljust(VDSO_SIZE, b'\0')) == 1,
            'missing or ambiguous VDSO in libish')
    return receipt


def linked_vdso(blob, sections, linkmap, receipt):
    # kernel/vdso.c uses .incbin in .data and an explicit asm name (no C prefix).
    live = linkmap.partition('# Dead Stripped Symbols:')[0]
    rows = re.findall(r'^(0x[\da-fA-F]+)\s+0x[\da-fA-F]+\s+\[\s*(\d+)\]\s+vdso_data\s*$', live, re.M)
    require(len(rows) == 1, 'missing or ambiguous live vdso_data')
    address, owner = rows[0]
    # Resolve a unique object-file row by index. A basename ending in
    # 'libish.a' (e.g. 'old-libish.a') is not the requested archive.
    owners = re.findall(r'^\[[ \t]*'+owner+r'\][ \t]+([^\r\n]+)$', live, re.M)
    require(len(owners) == 1 and re.fullmatch(r'(?:.*/)?libish\.a(?:\[\d+\])?\([^)]+\.o\)',
                                             owners[0].strip()), 'wrong vdso_data link input')
    key = (b'__DATA', b'__data')
    require(key in sections, 'missing VDSO data section')
    start, data = section(blob, sections, key)
    offset = int(address, 16) - start
    require(0 <= offset <= len(data)-VDSO_SIZE, 'VDSO outside linked data')
    image = data[offset:offset+VDSO_SIZE]
    size = receipt['bytes']
    require(type(size) is int and 64 <= size <= VDSO_SIZE, 'bad VDSO receipt size')
    require(inspect_vdso(image[:size]) == receipt and not any(image[size:]), 'linked VDSO drift')
    return dict(receipt, address=int(address, 16))


def inputs():
    paths = [Path('deps/libs')/n for n in LIBS] + [VDSO, VDSO_COPY, HOST_UNAME, Path('deps/resources/alpine-rootfs.zip'),
             Path('deps/ish/build-ios/compile_commands.json')] + sorted(Path('deps/aot').glob('aot_*.S'))
    require(all(p.is_file() and p.stat().st_size for p in paths), 'missing build input')
    return {str(p): digest(p) for p in paths}


def save(path, value):
    with path.open('x') as fp:
        json.dump(value, fp, indent=2, sort_keys=True)
        fp.write('\n')


def inspect_header(data, image):
    require(len(data) >= 144, 'truncated AOT module')
    require(struct.unpack_from('<I', data, 48)[0] == image['translations'], 'translation count drift')
    require(struct.unpack_from('<4I', data, 64) == (20, 76, 16, int(image['abi'], 16)), 'image convention/ABI drift')
    require(struct.unpack_from('<I', data, 96)[0] == 20 and data[100:120].hex() == image['build_id'], 'image build ID drift')


def inspect_aot_object(blob, image):
    _, sections = macho(blob, 1)
    _, text = section(blob, sections, (b'__TEXT', b'__ish_aot'))
    _, const = section(blob, sections, (b'__DATA', b'__const'))
    _, init = section(blob, sections, (b'__DATA', b'__mod_init_func'))
    require(len(text) >= 4 and len(init) == 8, 'no AOT code or constructor')
    # Each gen.py object ends its const section in one struct aot_module.
    inspect_header(const[-144:], image)
    return len(text)


def libs(mode, out):
    report = common(mode)
    build = Path('deps/ish/build-ios')
    options = {row['name']: row['value'] for row in json.loads((build/'meson-info/intro-buildoptions.json').read_text())}
    require(options['jit'] is True and options['jit_emit'] is report['jit_emit'] and
            options['buildtype'] == report['buildtype'] and options['guest_arch'] == 'arm64', 'Meson mode drift')
    abi, vector = ios_abi(build, report['jit_emit'])
    images = json.loads(run(sys.executable, '-B', 'deps/aot/tools/image_info.py', '--json', 'deps/aot'))
    check_images(images, abi)
    require(images == json.loads(Path('deps/aot/direct-images.json').read_text()), 'recorder inputs changed')
    archive = Path('deps/libs/libish_aot.a')
    members = run('xcrun', 'ar', '-t', archive).splitlines()
    check_members(members)
    for image in images:
        member = image['file'][:-2]+'.o'
        blob = subprocess.check_output(['xcrun', 'ar', '-p', archive, member])
        require(blob == (Path('deps/aot/.build')/member).read_bytes(), 'stale archive member')
        image['text_size'] = inspect_aot_object(blob, image)
        image['object_sha256'] = hashlib.sha256(blob).hexdigest()
        symbols = run('xcrun', 'nm', '-gU', Path('deps/aot/.build')/member)
        require(re.findall(r'\b_ish_aot_module_\w+', symbols) == [image['symbol']], 'wrong object symbol')
    emu = run('xcrun', 'nm', '-gU', 'deps/libs/libish_emu.a')
    for name in ['_jit_describe', '_jit_control', '_ish_aot_register']:
        require(re.search(r'\bT\s+'+name+r'$', emu, re.M), 'missing runtime: '+name)
    vdso = vdso_receipt(VDSO, VDSO_COPY, Path('deps/libs/libish.a'))
    report.update(abi=abi, vector=vector, images=images, inputs=inputs(), members=members, vdso=vdso)
    require(report['inputs'][str(VDSO)] == report['inputs'][str(VDSO_COPY)] == vdso['sha256'],
            'VDSO changed during library validation')
    out.mkdir(parents=True, exist_ok=False)
    save(out/'libs.json', report)
    print('PASS iOS library checks:', mode, abi, members)


def check_map(text, images):
    live = text.partition('# Dead Stripped Symbols:')[0]
    require(re.search(r'^# Arch:\s+arm64\s*$', live, re.M), 'wrong link architecture')
    objects = re.findall(r'^\[[ \t]*([0-9]+)\][ \t]+([^\r\n]+)$', live, re.M)
    addresses = {}
    for image in images:
        member = image['file'][:-2]+'.o'
        # Match the entire basename, not a suffix such as old-libish_aot.a.
        # Apple's optional archive index is distinct from the LinkMap owner.
        pattern = r'(?:.*/)?libish_aot\.a(?:\[[0-9]+\])?\(' + re.escape(member) + r'\)'
        matches = [int(i) for i, path in objects if re.fullmatch(pattern, path.strip())]
        require(len(matches) == 1, 'missing or ambiguous AOT input: '+member)
        owner = matches[0]
        require(sum(int(i) == owner for i, _ in objects) == 1, 'ambiguous AOT owner: '+member)
        rows = re.findall(r'^(0x[0-9a-fA-F]+)[ \t]+0x[0-9a-fA-F]+[ \t]+\[[ \t]*([0-9]+)\][ \t]+'
                          + re.escape(image['symbol']) + r'[ \t]*$', live, re.M)
        require(len(rows) == 1 and int(rows[0][1]) == owner, 'missing or misattributed AOT symbol: '+member)
        addresses[image['symbol']] = int(rows[0][0], 16)
    runtime = re.findall(r'^0x[0-9a-fA-F]+[ \t]+0x[0-9a-fA-F]+[ \t]+\[[ \t]*[0-9]+\][ \t]+_jit_describe[ \t]*$', live, re.M)
    require('aot_none.o' not in live and len(runtime) == 1, 'stub or missing/ambiguous runtime in link map')
    return addresses


def linked_images(blob, sections, linkmap, images):
    verified_addresses = check_map(linkmap, images)
    _, code = section(blob, sections, (b'__TEXT', b'__ish_aot'))
    require(len(code) >= sum(x['text_size'] for x in images), 'missing AOT text')
    addresses = []
    for img in images:
        addr = verified_addresses[img['symbol']]
        candidates = [k for k, (start, size, _) in sections.items()
                      if k[0] in (b'__DATA', b'__DATA_CONST') and k[1] == b'__const'
                      and start <= addr and addr + 144 <= start + size]
        require(len(candidates) == 1 and addr not in addresses, 'invalid linked module address')
        start, data = section(blob, sections, candidates[0])
        inspect_header(data[addr-start:addr-start+144], img)
        addresses.append(addr)
    return {'bytes': len(code), 'addresses': addresses, 'sha256': hashlib.sha256(code).hexdigest()}


def check_bundle(app, report, linkmap):
    # Match the SDK recorded by xcrun at both stages, not the deployment
    # target. Only the two explicitly supported build SDKs are accepted.
    sdk = {'26.5': 0x1a0500, '27.1': 0x1b0100}.get(report.get('sdk'))
    require(sdk is not None, 'missing or unsupported SDK receipt')
    metadata = validate_app(app)
    receipts = {}
    for path, (exe, suffix, minimum, _) in TARGETS.items():
        binary = app/path/exe
        blob = binary.read_bytes()
        version, sections = macho(blob)
        require(version == (2, minimum, sdk), 'deployment/SDK drift: '+exe+' '+str(version))
        section(blob, sections, (b'__TEXT', b'__text'))
        entry = dict(id=metadata['bundle_id'] + suffix, version=version,
                     bundle_version=metadata['version'], build=metadata['build'],
                     sha256=hashlib.sha256(blob).hexdigest(), bytes=len(blob))
        if path == '.':
            entry['aot'] = linked_images(blob, sections, linkmap, report['images'])
            vdso = report.get('vdso')
            require(isinstance(vdso, dict) and vdso.get('sha256') and
                    vdso['sha256'] == report['inputs'].get(str(VDSO)) == report['inputs'].get(str(VDSO_COPY)),
                    'missing or inconsistent VDSO receipt')
            entry['vdso'] = linked_vdso(blob, sections, linkmap, vdso)
        receipts[exe] = entry
    require(digest(app/'alpine-rootfs.zip') == report['inputs']['deps/resources/alpine-rootfs.zip'], 'bundled rootfs drift')
    return receipts


def archive_app(app, target):
    # Keep the bundle, Unix modes, and receipts only, never DerivedData or build logs.
    expected = {}
    with zipfile.ZipFile(target, 'x', compression=zipfile.ZIP_DEFLATED, compresslevel=4) as archive:
        for f in sorted(app.rglob('*')):
            require(not f.is_symlink(), 'unexpected bundle symlink: '+f.name)
            if f.is_dir():
                continue
            require(f.is_file(), 'unexpected bundle file')
            name = 'Payload/Minis.app/'+f.relative_to(app).as_posix()
            expected[name] = digest(f)
            archive.write(f, name)
    with zipfile.ZipFile(target) as archive:
        require(len(archive.infolist()) == len(expected), 'ZIP count mismatch')
        for name, checksum in expected.items():
            with archive.open(name) as src:
                h = hashlib.sha256()
                for data in iter(lambda: src.read(1024*1024), b''):
                    h.update(data)
                require(h.hexdigest() == checksum, 'ZIP readback mismatch')
    return dict(sha256=digest(target), bytes=target.stat().st_size, count=len(expected))


def app(mode, out, bundle, derived):
    info = common(mode)
    stage = out/'libs.json'
    report = json.loads(stage.read_text())
    require(all(report[k] == v for k, v in info.items()), 'build stage mismatch')
    require(report['inputs'] == inputs(), 'native inputs changed after validation')
    require(fingerprint(bytes.fromhex(report['vector'])) == report['abi'], 'target ABI drift')
    check_images(report['images'], report['abi'])
    check_members(report['members'])
    maps = [f for f in derived.rglob('Minis-LinkMap.txt')
            if info['configuration']+'-iphoneos' in f.parts and f.is_file() and not f.is_symlink()]
    require(len(maps) == 1, 'missing or ambiguous configuration-specific link map')
    linkmap = maps[0].read_text()
    require(re.search(r'^# Path:\s+.*Minis\.app/Minis\s*$', linkmap, re.M), 'not the main executable link map')
    executables = check_bundle(bundle, report, linkmap)
    result = archive_app(bundle, out/('Minis-'+mode+'-unsigned.zip'))
    info.update(libraries_sha256=digest(stage), map_sha256=digest(maps[0]), targets=executables,
                archive=result, status='UNSIGNED_STATIC_ONLY', device_runtime='NOT_RUN',
                aot_scope='musl + busybox only', signing_allowed=False)
    save(out/'app.json', info)
    print('PASS unsigned static bundle checks:', mode, result)


if __name__ == '__main__':
    phase, mode, out, *paths = sys.argv[1:]
    require(mode in MODES and os.environ['MODE'] == mode, 'unknown or mismatched mode')
    if phase == 'libs' and not paths:
        libs(mode, Path(out))
    elif phase == 'app' and len(paths) == 2:
        app(mode, Path(out), Path(paths[0]), Path(paths[1]))
    else:
        raise SystemExit('expected libs MODE OUT or app MODE OUT APP DERIVED')
