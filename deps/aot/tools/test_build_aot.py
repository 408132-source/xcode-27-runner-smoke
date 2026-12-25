"""Run build_aot.sh in disposable trees. No app, guest or archive code is run.

Use the Apple tools on macOS. On Linux translate only the xcrun tool/SDK
selection to LLVM's Mach-O tools; the assembler and archiver are real.
"""
import os
from pathlib import Path
import shutil
import subprocess as sp
import sys
import tempfile
import unittest


BUILDER = Path(__file__).resolve().parents[2] / 'build_aot.sh'
# This shim lives only in a per-test temporary directory. A failed tool can
# leave partial bytes, just as an interrupted compile or archive could.
XCRUN = r'''#!/bin/bash
set -eu
if [ "$1" = --sdk ]; then
    platform=$2
    shift 2
    if [ "$1" = --show-sdk-path ]; then
        if [ -n "$APPLE_XCRUN" ]; then exec "$APPLE_XCRUN" --sdk "$platform" --show-sdk-path; fi
        echo "$PWD/fixture SDK"
        exit 0
    fi
    [ "$1" = clang ] || exit 90
    shift
    for ((i=1; i<=$#; i++)); do
        if [ "${!i}" = -o ]; then j=$((i+1)); dest=${!j}; break; fi
    done
    name=${dest##*/}
    echo "$name" >> compiles
    if [ "$FAULT" = "fail:$name" ]; then printf 'partial' > "$dest"; exit 42; fi
    if [ "$FAULT" = "empty:$name" ]; then : > "$dest"; exit 0; fi
    if [ -n "$APPLE_XCRUN" ]; then
        "$APPLE_XCRUN" --sdk "$platform" clang "$@"
    else
        case "$platform" in
            iphoneos) target=arm64-apple-ios16.0; flag=-miphoneos-version-min=16.0 ;;
            iphonesimulator) target=arm64-apple-ios16.0-simulator; flag=-mios-simulator-version-min=16.0 ;;
            macosx) target=arm64-apple-macos14.0; flag=-mmacosx-version-min=14.0 ;;
            *) exit 91 ;;
        esac
        args=()
        while [ $# -gt 0 ]; do
            case "$1" in
                -arch) [ "$2" = arm64 ]; shift 2 ;;
                -isysroot) [ "$2" = "$PWD/fixture SDK" ]; shift 2 ;;
                -m*version-min=*) [ "$1" = "$flag" ]; shift ;;
                *) args+=("$1"); shift ;;
            esac
        done
        clang -target "$target" "${args[@]}"
    fi
    echo "$name" >> finished
    exit 0
fi
if [ "$1" = libtool ]; then
    [ "$2" = -static ] && [ "$3" = -o ] || exit 92
    case "$FAULT" in
        partial) printf 'partial' > "$4"; exit 43 ;;
        empty) : > "$4"; exit 0 ;;
        corrupt) printf 'not an archive' > "$4"; exit 0 ;;
        stale) cp libs/libish_aot.a "$4"; exit 0 ;;
        missing) set -- "$1" "$2" "$3" "$4" "$5" ;;
        extra) cp "$5" "${4%/*}/extra.o"; set -- "$@" "${4%/*}/extra.o" ;;
    esac
    if [ -n "$APPLE_XCRUN" ]; then exec "$APPLE_XCRUN" "$@"; fi
    shift
    exec llvm-libtool-darwin "$@"
fi
if [ "$1" = ar ]; then
    if [ -n "$APPLE_XCRUN" ]; then exec "$APPLE_XCRUN" "$@"; fi
    shift
    exec llvm-ar "$@"
fi
exit 93
'''


class ArchiveBuild(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory(prefix='Minis AOT ')
        self.addCleanup(tmp.cleanup)
        self.base = Path(tmp.name).resolve()
        self.src = self.base/'aot'
        self.src.mkdir()
        self.cache = self.src/'.build'
        self.out = self.base/'libs/libish_aot.a'
        shutil.copyfile(BUILDER, self.base/BUILDER.name)
        shim = self.base/'xcrun'
        shim.write_text(XCRUN)
        shim.chmod(0o755)
        self.apple = ''
        if sys.platform == 'darwin':
            self.apple = shutil.which('xcrun')
            self.assertIsNotNone(self.apple, 'xcrun required on macOS')

    def image(self, tag, value=1):
        src = self.src/f'aot_{tag}.S'
        src.write_text(f'.text\n.globl _fixture_{tag}\n_fixture_{tag}:\n.long {value}\n')
        return src

    def build(self, strict='true', fault='', platform='iphoneos', error=None):
        env = dict(os.environ, PATH=str(self.base)+os.pathsep+os.environ['PATH'],
                   PLATFORM=platform, IOS_DEPLOYMENT_TARGET='16.0', MACOS_DEPLOYMENT_TARGET='14.0',
                   APPLE_XCRUN=self.apple, FAULT=fault)
        env.pop('MINIS_REQUIRE_AOT_IMAGES', None)
        if strict is not None:
            env['MINIS_REQUIRE_AOT_IMAGES'] = strict
        for f in ('compiles', 'finished'):
            (self.base/f).write_text('')
        proc = sp.run(['bash', BUILDER.name], cwd=self.base, env=env, timeout=60,
                      text=True, stdout=sp.PIPE, stderr=sp.STDOUT)
        if error is None:
            self.assertEqual(proc.returncode, 0, proc.stdout)
        else:
            self.assertNotEqual(proc.returncode, 0, proc.stdout)
            self.assertIn(error, proc.stdout)
        self.assertFalse(list((self.base/'libs').rglob('.build-aot.*')))
        return sorted((self.base/'compiles').read_text().splitlines())

    def members(self, archive=None):
        path = archive or self.out
        return sorted(sp.check_output(['llvm-ar', 't', path], text=True).splitlines())

    def test_bootstrap_only(self):
        self.build(strict=None)
        self.assertEqual(self.members(), ['aot_none.o'])
        self.assertFalse((self.cache/'aot_none.o').exists())
        old = self.out.read_bytes()
        self.assertEqual(self.build(error='refusing stub'), [])
        for value in ('', 'yes', '1'):
            with self.subTest(value=value):
                self.build(strict=value, error='must be true or false')
        self.assertEqual(self.out.read_bytes(), old)

    def test_bad_source(self):
        for kind in ('empty', 'symlink', 'reserved'):
            with self.subTest(kind=kind):
                src = self.src/'aot_bad.S'
                if kind == 'empty':
                    src.touch()
                elif kind == 'symlink':
                    src.symlink_to(self.base/BUILDER.name)
                else:
                    src = self.image('none')
                self.assertEqual(self.build(error='Invalid AOT image'), [])
                self.assertFalse(self.out.exists())
                src.unlink()

    def assert_payload(self, names, archive=None, cache=None):
        archive = archive or self.out
        cache = cache or self.cache
        self.assertEqual(self.members(archive), sorted(names))
        for name in names:
            member = sp.check_output(['llvm-ar', 'p', archive, name])
            self.assertTrue(member.startswith(b'\xcf\xfa\xed\xfe'), name)
            self.assertEqual(member, (cache/name).read_bytes(), name)

    def test_bootstrap_then_record_and_rebuild(self):
        self.build(strict='false')
        self.assertEqual(self.members(), ['aot_none.o'])
        tags = ['busybox_1_37_0_r8', 'musl_1_2_5_r8']
        names = ['aot_'+tag+'.o' for tag in tags]
        for tag in tags:
            os.utime(self.image(tag), (1000000000, 1000000000))
        self.assertEqual(self.build(), names)
        self.assert_payload(names)
        self.assertEqual(self.build(strict='false'), [])
        self.assert_payload(names)
        # Preserve the old source timestamp: strict mode must still replace
        # the archive with the newly assembled bytes, not cached code.
        old = (self.cache/names[0]).read_bytes()
        os.utime(self.image(tags[0], 2), (1000000000, 1000000000))
        self.assertEqual(self.build(), names)
        self.assertNotEqual((self.cache/names[0]).read_bytes(), old)
        self.assert_payload(names)
        (self.src/('aot_'+tags[1]+'.S')).unlink()
        self.assertEqual(self.build(strict='false'), [])
        self.assert_payload(names[:1])

    def test_failed_tools_preserve_archive_and_cache(self):
        self.image('a')
        self.image('b')
        self.build()
        old = self.out.read_bytes()
        cached = {p.name: p.read_bytes() for p in self.cache.iterdir()}
        self.image('a', 3)
        self.image('b', 4)
        for fault, reason in [('fail:aot_a.o', 'AOT assembly failed'),
                              ('fail:aot_b.o', 'AOT assembly failed'),
                              ('empty:aot_a.o', 'invalid AOT object'),
                              ('partial', 'AOT archiver failed (exit 43); archive not updated'),
                              ('empty', 'no usable output'),
                              ('corrupt', 'Cannot read AOT archive'),
                              ('stale', 'AOT member readback failed'),
                              ('missing', 'AOT archive member mismatch'),
                              ('extra', 'AOT archive member mismatch')]:
            with self.subTest(fault=fault):
                self.assertEqual(self.build(fault=fault, error=reason), ['aot_a.o', 'aot_b.o'])
                if fault.startswith('fail:'):
                    # The sibling must be reaped before staging is removed.
                    other = {'aot_a.o', 'aot_b.o'} - {fault.split(':')[1]}
                    self.assertEqual((self.base/'finished').read_text().splitlines(), list(other))
                self.assertEqual(self.out.read_bytes(), old)
                self.assertEqual({p.name: p.read_bytes() for p in self.cache.iterdir()}, cached)
        self.build()
        self.assertNotEqual(self.out.read_bytes(), old)
        self.assert_payload(['aot_a.o', 'aot_b.o'])

    def test_platform_isolation(self):
        os.utime(self.image('shared'), (1000000000, 1000000000))
        names = ['aot_shared.o']
        for platform, suffix, folder in [('iphoneos', '', ''),
                                         ('iphonesimulator', '-iphonesimulator', 'iphonesimulator'),
                                         ('macosx', '-macosx', 'macosx')]:
            with self.subTest(platform=platform):
                self.assertEqual(self.build(strict='false', platform=platform), names)
                self.assert_payload(names, self.out.parent/folder/self.out.name, self.src/('.build'+suffix))
        self.assertEqual(self.build(strict='false'), [])
        self.assert_payload(names)
        self.build(platform='unknown', error='unknown PLATFORM')


if __name__ == '__main__':
    unittest.main(verbosity=2)
