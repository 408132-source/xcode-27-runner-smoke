#!/usr/bin/env python3
"""R73 static-only AOT gates. No target execution, linking, signing or installation.

abi requires macOS and a trusted build-ios compilation database. It compiles an
isolated full pinned jit.c with the original command, not a substitute ABI model.
verify-app consumes that gate's saved evidence; neither gate proves runtime use.
All parsers are bounded; validation deliberately does not use Python assertions.
"""
import argparse
import hashlib
import json
import os
from pathlib import Path, PurePosixPath
import re
import shlex
import struct
import subprocess
import sys

PINNED_COMMIT = "8a61cd5d3a6e226d6a56cfd556123b8658225f69"
# Source identity after the exact R4 JIT patch applied by the pinned workflow.
# ABI-vector extraction and real Apple object/layout checks remain unchanged.
PINNED_SHA256 = "90cbcc4d8e7cff115ffeb01586e7e5261e395fdb749f38cf8ce80e3cacd7c8bd"
MAX_HEADER = 128 * 1024
MAX_JSON = 8 * 1024 * 1024
MAX_TAIL = 300000
MAX_MACHO = 4 * 1024**3
MAX_READ = 4 * 1024**2
ABI_FIELDS = ("prologue_words", "entry_off", "n_pinned", "abi")


class Invalid(ValueError):
    pass


def require(ok, message):
    if not ok:
        raise Invalid(message)


def uint(value, bits=32, name="integer"):
    require(type(value) is int and 0 <= value < 1 << bits, f"invalid {name}")
    return value


def regular(path):
    path = Path(path)
    require(not path.is_symlink() and path.is_file(), f"not a regular nonsymlink file: {path}")
    return path


def sha256(path):
    h = hashlib.sha256()
    with regular(path).open("rb") as f:
        for block in iter(lambda: f.read(1024 * 1024), b""):
            h.update(block)
    return h.hexdigest()


def bounded(path, limit):
    with regular(path).open("rb") as f:
        data = f.read(limit + 1)
    require(len(data) <= limit, f"file exceeds {limit} bytes: {path}")
    return data


def unique_json(pairs):
    result = {}
    for k, v in pairs:
        require(k not in result, f"duplicate JSON key: {k}")
        result[k] = v
    return result


def parse_json(data):
    return json.loads(data, object_pairs_hook=unique_json)


def load_json(path):
    return parse_json(bounded(path, MAX_JSON))


def write_json(path, value):
    path = Path(path)
    path.parent.mkdir(parents=True, exist_ok=True)
    require(not path.is_symlink(), f"refuse symlink output: {path}")
    path.write_text(json.dumps(value, sort_keys=True, indent=2) + "\n")


def header(path):
    with regular(path).open("rb") as f:
        line = f.readline(MAX_HEADER + 1)
    require(0 < len(line) <= MAX_HEADER, "recording first line missing/too large")
    obj = parse_json(line)
    require(isinstance(obj, dict) and isinstance(obj.get("header"), dict), "first record must be header")
    h = obj["header"]
    for key in ABI_FIELDS:
        uint(h.get(key), name=key)
    require(h["abi"] != 0, "zero ABI")
    require(h.get("region_full") is False, "recording region_full must explicitly be false")
    require(h["n_pinned"] <= 32 and 0 < h["prologue_words"] <= 128, "invalid recording conventions")
    # R73 PIC entry keeps the final prologue word; do not accept a non-PIC recording.
    require(h["entry_off"] == 4 * (h["prologue_words"] - 1), "recording is not R73 PIC")
    return h


def fnv1a32(data):
    h = 2166136261
    for b in data:
        h = ((h ^ b) * 16777619) & 0xffffffff
    return h or 1


def abi_initializer(source, h):
    """Copy the initializer verbatim except its three runtime expressions."""
    pattern = r"static\s+uint32_t\s+jit_abi\(void\)\s*\{\s*const\s+uint64_t\s+v\[\]\s*=\s*\{(?P<body>.*?)\};"
    matches = list(re.finditer(pattern, source, re.S))
    require(len(matches) == 1, "expected exactly one static jit_abi v[] initializer")
    body = matches[0].group("body")
    for expr, key in ((r"\(uint64_t\) prologue_words", "prologue_words"),
                      (r"entry_off\(\)", "entry_off"),
                      (r"\(uint64_t\) n_pinned", "n_pinned")):
        body, n = re.subn(expr, str(uint(h[key], name=key)), body)
        require(n == 1, f"expected exactly one runtime expression: {key}")
    require("JIT_CODE_VERSION" in body and "sizeof(struct aot_module)" in body,
            "incomplete ABI initializer")
    return body


def appended_source(source, h):
    return source + '\n\n__attribute__((used, section("__TEXT,__r73_abi")))\nconst uint64_t r73_aot_abi_vector[] = {' + abi_initializer(source, h) + '};\n'


def compile_command(db, source, temporary, obj):
    """No shell, response files, dependency writes, linker or live jit.c output."""
    source = Path(source).resolve()
    require(isinstance(db, list), "compile database must be an array")
    candidates = []
    for row in db:
        require(isinstance(row, dict), "invalid compile database row")
        cwd = Path(row.get("directory", ""))
        require(cwd.is_absolute(), "compile directory must be absolute")
        file = Path(row.get("file", ""))
        file = file if file.is_absolute() else cwd / file
        if file.resolve() == source:
            candidates.append((row, cwd))
    require(len(candidates) == 1, "need exactly one asbestos/guest-arm64/jit.c compile entry")
    row, cwd = candidates[0]
    require("build-ios" in cwd.parts, "jit.c entry is not from build-ios")
    args = row.get("arguments")
    if args is None:
        require(isinstance(row.get("command"), str), "compile command missing")
        args = shlex.split(row["command"])
    require(isinstance(args, list) and args and all(isinstance(x, str) and x for x in args), "invalid compiler argv")
    require(re.fullmatch(r"clang(?:-[0-9]+)?", Path(args[0]).name) is not None, "expected direct clang compiler")
    require(not any(x.startswith("@") for x in args), "response files are not supported")
    require(not any(x in args for x in ("-E", "-S", "-fsyntax-only", "-emit-llvm", "-Xclang", "-Xpreprocessor")),
            "unsupported non-object or hidden compiler action")
    require(not any(x.startswith(("-Wp,", "-save-temps", "--config", "-ivfsoverlay")) for x in args), "hidden/extra compiler outputs unsupported")
    def option_values(*names):
        values = []
        for i, a in enumerate(args):
            if a in names:
                require(i + 1 < len(args) and not args[i + 1].startswith("-"), f"missing operand: {a}")
                values.append(args[i + 1])
            elif any(a.startswith(name + "=") for name in names):
                values.append(a.split("=", 1)[1])
        return values

    targets = option_values("-target", "--target")
    arches = option_values("-arch")
    sysroots = option_values("-isysroot")
    minimums = [a for a in args if a.startswith("-miphoneos-version-min")]
    require(not any("simulator" in a.lower() for a in args), "simulator flags forbidden")
    require(not any(a.startswith("-m") and "version-min" in a and not a.startswith("-miphoneos-version-min=") for a in args),
            "non-iPhoneOS or unsupported deployment minimum flags forbidden")
    require(not any(a.startswith(("--sysroot", "-darwin-target-variant", "-target-variant", "-mtargetos")) for a in args),
            "alternate platform/sysroot selectors unsupported")
    require(not any(a.startswith("-isysroot") and a != "-isysroot" and not a.startswith("-isysroot=") for a in args),
            "unsupported joined sysroot selector")
    require(not arches or arches == ["arm64"], "require unique -arch arm64")
    require(len(sysroots) <= 1, "ambiguous -isysroot flags")
    if sysroots:
        require(any(re.fullmatch(r"iPhoneOS[^/]*\.sdk|iPhoneOS\.platform", part) for part in Path(sysroots[0]).parts),
                "require iPhoneOS device SDK/platform sysroot")
    require(len(minimums) <= 1 and all(re.fullmatch(r"-miphoneos-version-min=[0-9]+(?:\.[0-9]+){0,2}", a) for a in minimums),
            "ambiguous/invalid iPhoneOS deployment minimum")
    if targets:
        require(len(targets) == 1 and re.fullmatch(r"arm64-apple-ios[0-9]+(?:\.[0-9]+){0,2}", targets[0]),
                "require unique arm64 iOS device target (not macOS/simulator)")
    else:
        # Upstream build_ish.sh's Meson contract: no inferred host/default ABI.
        require(arches == ["arm64"] and len(sysroots) == 1 and len(minimums) == 1,
                "require explicit arm64 iOS target or exact arm64/iPhoneOS SDK/deployment combo")
    output = [args[0]]
    paired = {"-o", "--output", "-MF", "-MT", "-MQ", "-MJ", "-dependency-file", "-serialize-diagnostics", "--serialize-diagnostics"}
    standalone = {"-c", "-MD", "-MMD", "-MP", "-MG", "-M", "-MM"}
    i, sources = 1, 0
    while i < len(args):
        a = args[i]
        if a in paired:
            require(i + 1 < len(args), f"missing operand: {a}")
            i += 2
            continue
        if a in standalone or a.startswith(("-MF", "-MT", "-MQ", "-MJ", "--output=")) or (a.startswith("-o") and len(a) > 2):
            i += 1
            continue
        if not a.startswith("-"):
            p = Path(a)
            if (p if p.is_absolute() else cwd / p).resolve() == source:
                sources += 1
                i += 1
                continue
            require(not a.endswith((".c", ".cc", ".cpp", ".m", ".mm", ".s", ".S", ".o", ".a")), "unexpected additional compiler input")
        output.append(a)
        i += 1
    require(sources == 1, "source operand not unique")
    return output + ["-c", str(Path(temporary).resolve()), "-o", str(Path(obj).resolve())], cwd


class MachO:
    """Thin little-endian ARM64 only; bounded random access, no Apple tools."""
    def __init__(self, path):
        self.path = regular(path)
        self.size = self.path.stat().st_size
        require(32 <= self.size <= MAX_MACHO, "MachO size out of bounds")
        self.f = self.path.open("rb")
        try:
            magic, cpu, subtype, self.filetype, ncmds, nbytes, flags, reserved = struct.unpack("<8I", self.read(0, 32))
            require(magic == 0xfeedfacf and cpu == 0x100000c and subtype & 0xffffff == 0,
                    "require thin little-endian arm64 (not fat/arm64e/other CPU)")
            require(0 < ncmds <= 16384 and nbytes <= MAX_READ, "load command limit")
            commands = self.read(32, nbytes)
            self.sections, self.segments, self.uuids, self.platforms, self.dependencies = [], [], [], [], []
            pos = 0
            for _ in range(ncmds):
                require(pos + 8 <= len(commands), "truncated load command")
                cmd, size = struct.unpack_from("<II", commands, pos)
                require(size >= 8 and size % 8 == 0 and pos + size <= len(commands), "bad load command size")
                b = commands[pos:pos + size]
                if cmd == 0x19:
                    require(size >= 72, "short segment")
                    _, _, name, va, vs, off, fs, mp, ip, ns, sf = struct.unpack_from("<II16sQQQQiiII", b)
                    require(ns <= 16384 and 72 + ns * 80 == size, "bad segment sections")
                    require(off + fs <= self.size and fs <= vs, "segment outside file/VM")
                    segment = dict(name=self.name(name), va=va, size=vs, offset=off, filesize=fs, prot=ip)
                    self.segments.append(segment)
                    for j in range(ns):
                        sn, sg, addr, sz, so, align, ro, nr, fl, r1, r2, r3 = struct.unpack_from("<16s16sQQ8I", b, 72 + j * 80)
                        zero = fl & 255 in (1, 12, 18)
                        require(va <= addr <= addr + sz <= va + vs, "section outside segment VM")
                        if not zero:
                            require(off <= so <= so + sz <= off + fs, "section outside segment file")
                        self.sections.append(dict(name=self.name(sn), segment=self.name(sg), va=addr, size=sz, offset=so, zero=zero, flags=fl, prot=ip))
                elif cmd == 0x1b:
                    require(size == 24, "invalid LC_UUID")
                    self.uuids.append(b[8:24].hex())
                elif cmd == 0x32:
                    require(size >= 24, "invalid LC_BUILD_VERSION")
                    plat, minimum, sdk, tools = struct.unpack_from("<4I", b, 8)
                    require(size == 24 + 8 * tools, "invalid build tools size")
                    self.platforms.append(dict(platform=plat, minimum=minimum, sdk=sdk))
                elif cmd == 0x25:
                    require(size == 16, "invalid LC_VERSION_MIN_IPHONEOS")
                    minimum, sdk = struct.unpack_from("<II", b, 8)
                    self.platforms.append(dict(platform=2, minimum=minimum, sdk=sdk))
                elif cmd in (0xc, 0x80000018, 0x8000001f, 0x80000023):
                    require(size >= 24, "invalid dylib command")
                    start = struct.unpack_from("<I", b, 8)[0]
                    require(24 <= start < size and b"\0" in b[start:], "invalid dylib name")
                    self.dependencies.append(b[start:].split(b"\0", 1)[0].decode("utf-8"))
                pos += size
            require(pos == len(commands), "unconsumed load command bytes")
            require(len(self.sections) <= 16384, "section limit")
        except BaseException:
            self.close()
            raise

    @staticmethod
    def name(raw):
        return raw.split(b"\0", 1)[0].decode("ascii")

    def close(self):
        self.f.close()

    def __enter__(self):
        return self

    def __exit__(self, *args):
        self.close()

    def read(self, offset, size):
        require(0 <= size <= MAX_READ and 0 <= offset <= offset + size <= self.size, "MachO read out of bounds")
        self.f.seek(offset)
        data = self.f.read(size)
        require(len(data) == size, "short MachO read")
        return data

    def section(self, name):
        values = [s for s in self.sections if s["name"] == name]
        require(len(values) == 1, f"missing/duplicate section {name}")
        require(not values[0]["zero"], f"zerofill section {name}")
        return values[0]

    def at(self, va, size, executable=False):
        values = [s for s in self.sections if not s["zero"] and s["va"] <= va <= va + size <= s["va"] + s["size"] and (not executable or (s["prot"] & 4 and s["flags"] & 0x80000400))]
        require(len(values) == 1, f"unmapped/ambiguous address 0x{va:x}")
        s = values[0]
        return self.read(s["offset"] + va - s["va"], size)

    def ios(self):
        require(len(self.platforms) == 1 and self.platforms[0]["platform"] == 2, "MachO is not proven iOS device")
        require(self.platforms[0]["minimum"] > 0 and self.platforms[0]["sdk"] > 0, "missing iOS deployment/SDK")
        return self.platforms[0]


def object_vector(path):
    with MachO(path) as m:
        require(m.filetype == 1, "ABI input must be MH_OBJECT")
        platform = m.ios()
        s = m.section("__r73_abi")
        require(s["segment"] == "__TEXT" and 8 <= s["size"] <= 4096 and s["size"] % 8 == 0, "invalid ABI vector section")
        data = m.read(s["offset"], s["size"])
    return data, platform


def compare_vector(data, h):
    values = struct.unpack("<" + "Q" * (len(data) // 8), data)
    require(len(values) == 39, "unexpected pinned ABI vector length")
    require(values[:4] == (10, h["prologue_words"], h["entry_off"], h["n_pinned"]), "compiled runtime vector fields differ")
    actual = fnv1a32(data)
    require(actual == h["abi"], f"ABI mismatch: recorder={h['abi']:08x} iOS={actual:08x}")
    return actual, list(values)


def run_abi(args, report):
    out = Path(args.out).resolve()
    out.mkdir(parents=True, exist_ok=True)
    require(not any(out.iterdir()), "ABI output directory must be empty (preserve prior evidence)")
    h = header(args.recording)
    source = regular(Path(args.ish_source) / "asbestos/guest-arm64/jit.c")
    raw = bounded(source, 1024 * 1024)
    require(hashlib.sha256(raw).hexdigest() == PINNED_SHA256, "jit.c is not the pinned R73 source")
    require(sys.platform == "darwin", "abi requires real macOS/Xcode; synthetic local tests are NOT Apple compilation")
    probe = out / "probe"
    probe.mkdir()
    # Preserve quoted-include lookup without adding/changing compiler flags.
    for sibling in source.parent.iterdir():
        if sibling.name != "jit.c":
            (probe / sibling.name).symlink_to(sibling.resolve(), target_is_directory=sibling.is_dir())
    temporary = probe / "jit.c"
    temporary.write_text(appended_source(raw.decode("utf-8"), h))
    obj = out / "abi.o"
    argv, cwd = compile_command(load_json(args.compile_db), source, temporary, obj)
    command = dict(argv=argv, cwd=str(cwd), source=str(source.resolve()), source_sha256=PINNED_SHA256)
    write_json(out / "command.json", command)
    report.update(schema="r73-aot-abi-v1", evidence_kind="apple-ios-compilation", host=sys.platform,
                  pinned_commit=PINNED_COMMIT, pinned_source_sha256=PINNED_SHA256, header=h,
                  recording=str(Path(args.recording).resolve()), recording_header_sha256=hashlib.sha256(json.dumps(h, sort_keys=True).encode()).hexdigest(),
                  compile_database_sha256=sha256(args.compile_db), command="command.json", command_sha256=sha256(out / "command.json"),
                  source="probe/jit.c", source_sha256=sha256(temporary), object="abi.o")
    with (out / "compiler.stdout").open("wb") as stdout, (out / "compiler.stderr").open("wb") as stderr:
        process = subprocess.run(argv, cwd=cwd, stdout=stdout, stderr=stderr, timeout=300, check=False)
    report["compiler_exit"] = process.returncode
    require(process.returncode == 0, f"compiler failed ({process.returncode}); first error preserved in compiler.stderr")
    report["object_sha256"] = sha256(obj)
    data, platform = object_vector(obj)
    report.update(vector_sha256=hashlib.sha256(data).hexdigest(), compiled_abi=fnv1a32(data), ios=platform)
    actual, values = compare_vector(data, h)
    report.update(status="pass", abi=actual, vector=values)
    return report


def proven_abi(path):
    """Validate saved object/source/command, not just a caller-supplied ABI number."""
    path = regular(path).resolve()
    r = load_json(path)
    require(isinstance(r, dict), "ABI report must be a JSON object")
    require(r.get("schema") == "r73-aot-abi-v1" and r.get("status") == "pass" and r.get("host") == "darwin" and r.get("compiler_exit") == 0,
            "ABI report lacks successful Apple compilation evidence")
    require(r.get("evidence_kind") == "apple-ios-compilation" and r.get("pinned_source_sha256") == PINNED_SHA256,
            "unrecognized ABI provenance")
    for key in ("source", "command", "object"):
        name = r.get(key)
        require(isinstance(name, str) and not Path(name).is_absolute() and ".." not in Path(name).parts, "invalid ABI evidence path")
        artifact = path.parent / name
        require(sha256(artifact) == r.get(key + "_sha256"), f"ABI evidence changed: {key}")
    source = bounded(path.parent / r["source"], 1024 * 1024).decode("utf-8")
    original = source.split('\n\n__attribute__((used, section("__TEXT,__r73_abi")))\n', 1)[0]
    require(hashlib.sha256(original.encode()).hexdigest() == PINNED_SHA256, "ABI saved source is not pinned")
    require(source == appended_source(original, r["header"]), "ABI probe source was altered")
    data, platform = object_vector(path.parent / r["object"])
    actual, values = compare_vector(data, r["header"])
    require(r.get("abi") == actual and r.get("vector") == values and r.get("vector_sha256") == hashlib.sha256(data).hexdigest(), "ABI report differs from object")
    return actual, r["header"]


def targets(path):
    config = load_json(path)
    require(isinstance(config, dict), "targets must be a JSON object")
    rows = config.get("images")
    require(isinstance(rows, list) and len(rows) == 25, "targets must contain exactly 25 images")
    for key in ("filename", "symbol", "module", "build_id"):
        require(all(isinstance(r, dict) and isinstance(r.get(key), str) for r in rows), f"invalid target {key}")
        require(len({r[key] for r in rows}) == 25, f"duplicate target {key}")
    for r in rows:
        require(re.fullmatch(r"aot_[A-Za-z0-9_.-]+\.S", r["filename"]), "unsafe AOT filename")
        require(re.fullmatch(r"[A-Za-z_][A-Za-z0-9_]*", r["symbol"]), "invalid AOT symbol")
        require(re.fullmatch(r"[0-9a-f]{40}", r["build_id"]), "invalid build ID")
        require(re.fullmatch(r"[0-9a-f]{64}", r.get("module_sha256", "")), "invalid module SHA256")
        p = PurePosixPath(r["module"])
        require(p.is_absolute() and ".." not in p.parts and str(p) == r["module"], "invalid real module path")
    return rows


def signed(value, bits):
    return value - (1 << bits) if value & (1 << (bits - 1)) else value


def thunk(data, pc):
    adrp, add, branch = struct.unpack("<III", data)
    if adrp & 0x9f00001f != 0x90000000 or add & 0xffc003ff != 0x91000000 or branch & 0xfc000000 != 0x14000000:
        return None
    delta = signed(((adrp >> 5) & 0x7ffff) << 2 | ((adrp >> 29) & 3), 21) << 12
    descriptor = (pc & ~4095) + delta + ((add >> 10) & 4095)
    register = pc + 8 + (signed(branch & 0x3ffffff, 26) << 2)
    return descriptor, register


def verify_macho(path, rows, abi, h):
    expected = {r["build_id"]: r for r in rows}
    found, descriptors, registers, candidates = {}, set(), set(), []
    with MachO(path) as m:
        require(m.filetype == 2, "app must be MH_EXECUTE")
        platform = m.ios()
        require(len(m.uuids) == 1, "app must have one LC_UUID")
        aot = m.section("__ish_aot")
        require(aot["segment"] == "__TEXT" and aot["size"] > 0 and aot["prot"] & 4, "missing executable AOT code")
        init = m.section("__init_offsets")
        require(init["segment"] == "__TEXT" and init["flags"] & 255 == 0x16 and 0 < init["size"] <= MAX_READ and init["size"] % 4 == 0, "invalid init offsets")
        bases = [s["va"] for s in m.segments if s["name"] == "__TEXT" and s["offset"] == 0]
        require(len(bases) == 1, "ambiguous image base")
        offsets = m.read(init["offset"], init["size"])
        for index, (offset,) in enumerate(struct.iter_unpack("<I", offsets)):
            pc = bases[0] + offset
            require(pc % 4 == 0, "unaligned initializer")
            code = m.at(pc, 12, executable=True)
            decoded = thunk(code, pc)
            if decoded is None:
                continue
            descriptor, register = decoded
            candidates.append((pc, descriptor, register))
            try:
                b = m.at(descriptor, 120)
            except Invalid:
                continue  # unrelated three-instruction initializer, not a mapped AOT descriptor
            ntrans, nidx = struct.unpack_from("<II", b, 48)
            prologue, entry, pinned, embedded = struct.unpack_from("<4I", b, 64)
            length = struct.unpack_from("<I", b, 96)[0]
            bid = b[100:120].hex()
            known = bid in expected
            plausible = ntrans > 0 and nidx > 0 and 0 < prologue <= 128 and entry <= 512 and pinned <= 32 and embedded != 0 and length == 20
            if not known and not plausible:
                continue
            require(known, f"unexpected AOT descriptor build ID {bid}")
            row = expected[bid]
            require(length == 20 and ntrans > 0 and nidx > 0, "invalid AOT descriptor identity/count")
            require(b[16:48].hex() == row["module_sha256"], f"module SHA mismatch: {row['filename']}")
            require(embedded == abi, f"descriptor ABI mismatch: {row['filename']}")
            require((prologue, entry, pinned) == tuple(h[k] for k in ABI_FIELDS[:3]), "descriptor conventions mismatch")
            require(descriptor % 8 == 0 and descriptor not in descriptors and row["filename"] not in found, "duplicate AOT descriptor/initializer")
            m.at(register, 4, executable=True)
            descriptors.add(descriptor)
            registers.add(register)
            found[row["filename"]] = dict(filename=row["filename"], constructor_index=index, constructor_va=hex(pc),
                                           descriptor_va=hex(descriptor), register_target=hex(register), build_id=bid,
                                           module_sha256=b[16:48].hex(), abi=embedded, translations=ntrans)
        require(len(found) == 25 and set(found) == {r["filename"] for r in rows}, f"expected 25 exact AOT descriptors, found {len(found)}")
        require(len(registers) == 1, "AOT constructors branch to different register targets")
        registration_thunks = [pc for pc, descriptor, register in candidates if register in registers]
        require(len(registration_thunks) == 25 and len(set(registration_thunks)) == 25,
                "unexpected extra/invalid thunk to the proven registration target")
        return dict(status="pass", scope="static-only", runtime_acceptance="NOT_PROVEN", target_executed=False,
                    macho_sha256=sha256(path), uuid=m.uuids[0], ios=platform, dependencies=m.dependencies,
                    init_count=len(offsets) // 4, aot_thunk_count=25, abi=abi,
                    register_target=hex(next(iter(registers))), rows=[found[k] for k in sorted(found)])


def source_metadata(path):
    """One streaming hash/exports pass; parse only bounded header and final 300k."""
    digest, exports = hashlib.sha256(), []
    with regular(path).open("rb") as f:
        first = f.readline(MAX_HEADER + 1)
        require(len(first) <= MAX_HEADER, "oversized source header")
        digest.update(first)
        pending = first
        for block in iter(lambda: f.read(1024 * 1024), b""):
            digest.update(block)
            pending += block
            lines = pending.split(b"\n")
            pending = lines.pop()
            require(len(pending) <= MAX_HEADER, "oversized assembly line")
            for line in lines:
                if re.search(rb"\.(?:globl|global)\b", line):
                    match = re.fullmatch(rb"\s*\.globl\s+([A-Za-z_][A-Za-z0-9_]*)\s*", line)
                    require(match is not None, "unsupported assembly export")
                    exports.append(match[1].decode("ascii"))
        if pending.strip():
            require(not re.search(rb"\.(?:globl|global)\b", pending), "unterminated assembly export")
        size = f.tell()
        f.seek(max(0, size - MAX_TAIL))
        tail = f.read(MAX_TAIL).decode("utf-8")
    intro = re.fullmatch(rb"// AOT image of (.+): ([0-9]+) translations, generated by tools/jit_aot/gen.py\.\r?\n", first)
    require(intro is not None, "invalid generated source header")
    require(len(exports) == 1, "source must have exactly one .globl export")
    symbol = exports[0]
    matches = list(re.finditer(r"^" + re.escape(symbol) + r":\s*\n(?P<body>.*?)^\s*\.text\s*$", tail, re.M | re.S))
    require(len(matches) == 1, "source descriptor missing/duplicated outside bounded tail")
    lines = [s.strip() for s in matches[0]["body"].splitlines() if s.strip()]
    require(len(lines) == 13, "unexpected generated descriptor layout")
    require(lines[0] == ".quad Lpath" and lines[4] == ".quad Ltrans" and lines[6] == ".quad Laot_text_start, Laot_text_end", "unexpected descriptor pointer fields")
    require(lines[9] == ".p2align 3" and lines[10].startswith(".quad ") and lines[11] == ".quad Lbyhash", "unexpected descriptor tail")
    return digest.hexdigest(), intro, exports, tail, lines


def numeric_line(line, directive, count):
    require(line.startswith(directive + " "), f"expected {directive}")
    parts = line[len(directive):].strip().split(",")
    require(len(parts) == count and all(re.fullmatch(r"\s*[0-9]+\s*", p) for p in parts), "invalid numeric assembly field")
    return [uint(int(p), 64 if directive == ".quad" else 32) for p in parts]


def verify_images(aot_dir, config, recordings_dir):
    rows = targets(config)
    root, recdir = Path(aot_dir), Path(recordings_dir)
    require(not root.is_symlink() and root.is_dir(), "invalid AOT source directory")
    actual = {p.name for p in root.iterdir() if p.name.endswith(".S")}
    require(actual == {r["filename"] for r in rows}, "source set differs from exact 25 targets")
    result, conventions = {}, set()
    for row in rows:
        path = root / row["filename"]
        digest, intro, exports, tail, lines = source_metadata(path)
        require(exports == ["_ish_aot_module_" + row["symbol"]], "source symbol mismatch")
        module, count = intro[1].decode(), int(intro[2])
        require(module == row["module"] and count > 0, "source real module path/translations mismatch")
        require(re.search(r'^Lpath:\s*\n\s*\.asciz "' + re.escape(module) + r'"\s*$', tail, re.M), "descriptor module path mismatch")
        require(numeric_line(lines[1], ".quad", 1)[0] > 0, "empty module size")
        require(bytes(numeric_line(lines[2], ".byte", 32)).hex() == row["module_sha256"], "source module SHA mismatch")
        counts = numeric_line(lines[3], ".long", 2)
        require(counts[0] == count and counts[1] > 0, "descriptor translation count mismatch")
        values = numeric_line(lines[5], ".long", 4)
        require(numeric_line(lines[7], ".long", 1) == [20], "source build ID length mismatch")
        require(bytes(numeric_line(lines[8], ".byte", 20)).hex() == row["build_id"], "source build ID mismatch")
        require(numeric_line(lines[12], ".long", 2) == [count, 0], "source hash index count mismatch")
        h = header(recdir / (row["symbol"] + ".jsonl"))
        require(values == [h[k] for k in ABI_FIELDS], "recording/source conventions mismatch")
        conventions.add(tuple(values))
        result[row["filename"]] = dict(sha256=digest, build_id=row["build_id"], package=row.get("package", "") + " " + row.get("version", ""),
                                       abi=h["abi"], module=module, translations=count)
    require(len(conventions) == 1, "25 recordings/images do not share one ABI/convention vector")
    return result


def parser():
    ap = argparse.ArgumentParser(description=__doc__)
    sub = ap.add_subparsers(dest="mode", required=True)
    p = sub.add_parser("abi", help="compile isolated full jit.c using trusted iOS compile command")
    for name in ("ish-source", "recording", "compile-db", "out"):
        p.add_argument("--" + name, required=True)
    p = sub.add_parser("verify-app", help="static linked-MachO check; NOT runtime acceptance")
    for name in ("macho", "targets", "abi-report", "out"):
        p.add_argument("--" + name, required=True)
    p = sub.add_parser("verify-images", help="recordings must be <symbol>.jsonl; output old manifest shape")
    for name in ("aot-dir", "targets", "recordings-dir", "out"):
        p.add_argument("--" + name, required=True)
    return ap


def main(argv=None):
    args = parser().parse_args(argv)
    report = dict(status="fail", scope="static-only", runtime_acceptance="NOT_PROVEN", target_executed=False)
    destination = Path(args.out) / "abi-report.json" if args.mode == "abi" else Path(args.out)
    try:
        if args.mode == "abi":
            report = run_abi(args, report)
        elif args.mode == "verify-app":
            abi, h = proven_abi(args.abi_report)
            report = verify_macho(args.macho, targets(args.targets), abi, h)
            report.update(abi_report_sha256=sha256(args.abi_report), targets_sha256=sha256(args.targets))
        else:
            report = verify_images(args.aot_dir, args.targets, args.recordings_dir)
        write_json(destination, report)
        print(json.dumps(dict(status="pass", mode=args.mode, output=str(destination), scope="static-only", runtime_acceptance="NOT_PROVEN")))
        return 0
    except (Invalid, OSError, ValueError, KeyError, TypeError, RecursionError, struct.error, subprocess.SubprocessError) as error:
        # Never leave an earlier success report after a failed gate.
        report.update(status="fail", error=str(error))
        write_json(destination, report)
        print(f"r73_aot_verify: {error}", file=sys.stderr)
        return 1


if __name__ == "__main__":
    sys.exit(main())
