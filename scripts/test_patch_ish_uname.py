import hashlib
import os
import shutil
import subprocess
import tempfile
import unittest
import importlib.util
from pathlib import Path
from unittest import mock

import patch_ish_uname as patch

SOURCE = Path(__file__).resolve().parents[1] / 'deps/ish/kernel/uname.c'


class UnamePatchTests(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.path = Path(self.tmp.name) / 'uname.c'
        self.original = SOURCE.read_bytes()
        self.path.write_bytes(self.original)

    def tearDown(self):
        self.tmp.cleanup()

    def test_exact_single_line_patch_and_validation(self):
        self.assertEqual(hashlib.sha256(self.original).hexdigest(), patch.BASE_SHA256)
        digest = patch.apply(self.path)
        self.assertEqual(digest, patch.validate(self.path))
        fixed = self.path.read_bytes()
        self.assertEqual(fixed.replace(patch.PATCHED, patch.ORIGINAL, 1), self.original)
        with self.assertRaises(ValueError):
            patch.apply(self.path)

    def test_rejects_unpinned_or_modified_input(self):
        self.path.write_bytes(self.original + b'/* unexpected */\n')
        with self.assertRaises(ValueError):
            patch.apply(self.path)

    def test_verifier_accepts_only_the_exact_temporary_submodule_patch(self):
        original = SOURCE.read_bytes()
        repo = Path(__file__).resolve().parents[1]
        try:
            patched_sha = patch.apply(SOURCE)
            path = repo / 'deps/aot/tools/verify_direct.py'
            spec = importlib.util.spec_from_file_location('verify_direct_test', path)
            verifier = importlib.util.module_from_spec(spec)
            spec.loader.exec_module(verifier)
            real_run = verifier.run

            def run(*args, cwd=None):
                if args[:3] == ('git', 'diff', '--name-only'):
                    return 'deps/ish'
                if args == ('xcrun', '--sdk', 'iphoneos', '--show-sdk-version'):
                    return '26.5'
                if args == ('xcodebuild', '-version'):
                    return 'Xcode 26.6'
                return real_run(*args, cwd=cwd)

            env = {'MODE': 'release-aot', 'CONFIGURATION': 'Release',
                   'BUILD_TYPE': 'release', 'MINIS_JIT_EMIT': 'false',
                   'GITHUB_SHA': subprocess.check_output(['git', 'rev-parse', 'HEAD'], cwd=repo, text=True).strip()}
            with mock.patch.dict(os.environ, env), mock.patch.object(verifier, 'run', side_effect=run):
                info = verifier.common('release-aot')
            self.assertEqual(info['uname_patch_sha256'], patched_sha)
        finally:
            SOURCE.write_bytes(original)

    def test_bounded_statement_handles_long_and_null_hostnames(self):
        compiler = shutil.which('clang') or shutil.which('cc')
        self.assertIsNotNone(compiler)
        body = patch.PATCHED.decode()
        c = Path(self.tmp.name) / 'test.c'
        exe = Path(self.tmp.name) / 'test'
        c.write_text('''#include <stdio.h>
#include <string.h>
struct fields { char hostname[65]; };
int main(void) {
 char longname[256]; memset(longname, 'x', sizeof(longname)-1); longname[255]=0;
 struct fields value; struct fields *uts=&value; const char *hostname=longname;
'''+body+'''
 if (strlen(value.hostname) != 64 || value.hostname[64] != 0 || memcmp(value.hostname,longname,64)) return 1;
 hostname = 0;
'''+body+'''
 return value.hostname[0] == 0 ? 0 : 2;
}
''')
        subprocess.run([compiler, '-O2', '-D_FORTIFY_SOURCE=2', '-Wall', '-Wextra', '-Werror', str(c), '-o', str(exe)], check=True)
        subprocess.run([str(exe)], check=True)


if __name__ == '__main__':
    unittest.main()
