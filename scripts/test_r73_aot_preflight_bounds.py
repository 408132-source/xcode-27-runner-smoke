#!/usr/bin/env python3
"""Tiny files and pure budget arithmetic only; never run a recorder/target."""
import argparse
import errno
import hashlib
import json
import os
import stat
from pathlib import Path
import subprocess
import sys
import tempfile
from types import SimpleNamespace
import unittest
from unittest import mock
import importlib.util
_spec = importlib.util.spec_from_file_location("r73_preflight", Path(__file__).resolve().parent / "r73-aot-preflight.py")
gate = importlib.util.module_from_spec(_spec)
_spec.loader.exec_module(gate)

ROOT = Path(__file__).resolve().parent
REPO = ROOT.parent
ROWS = json.loads((REPO / 'scripts/r73-aot-targets.json').read_text())['images']

class Bounds(unittest.TestCase):
    def test_single_exact(self):
        self.assertEqual(gate.check_budget([gate.MAX_IMAGE] + [1] * 24), gate.MAX_IMAGE + 24)
    def test_single_plus_one(self):
        with self.assertRaises(gate.Invalid):
            gate.check_budget([gate.MAX_IMAGE + 1] + [1] * 24)
    def test_total_exact(self):
        self.assertEqual(gate.check_budget([gate.MAX_IMAGE, gate.MAX_IMAGE - 23] + [1] * 23), gate.MAX_TOTAL)
    def test_total_plus_one(self):
        with self.assertRaises(gate.Invalid):
            gate.check_budget([gate.MAX_IMAGE, gate.MAX_IMAGE - 22] + [1] * 23)
    def test_zero_negative_wrong_count(self):
        for sizes in ([0] + [1] * 24, [-1] + [1] * 24, [1] * 24, [True] * 25):
            with self.subTest(sizes=sizes), self.assertRaises(gate.Invalid):
                gate.check_budget(sizes)

class Files(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory(prefix='preflight-test-', dir=ROOT)
        self.addCleanup(self.tmp.cleanup)
        self.root = Path(self.tmp.name)
        self.aot = self.root / 'aot'
        self.aot.mkdir()
        self.catalog = self.root / 'catalog.swift'
        self.manifest_path = self.root / 'manifest.json'
        self.manifest = {}
        catalog = 'static let catalog:\n'
        for row in ROWS:
            name, bid = row['filename'], row['build_id']
            package = row['package'] + ' ' + row['version']
            data = b'// tiny synthetic ish_aot inventory marker\n'
            (self.aot / name).write_bytes(data)
            self.manifest[name] = dict(sha256=hashlib.sha256(data).hexdigest(), build_id=bid, package=package)
            catalog += f'build: AOJITBuild(file: "{name}", buildId: "{bid}", package: "{package}")\n'
        self.catalog.write_text(catalog + '    ]\n')
        self.args = argparse.Namespace(catalog=self.catalog, aot_dir=self.aot,
                    manifest=self.manifest_path, manifest_sha256='', report=self.root / 'report.json')
        self.pin()
        self.file = self.aot / ROWS[0]['filename']
    def pin(self):
        self.manifest_path.write_text(json.dumps(self.manifest))
        self.args.manifest_sha256 = hashlib.sha256(self.manifest_path.read_bytes()).hexdigest()
    def rejected(self):
        result = gate.inventory(self.args)
        self.assertFalse(result['pass'], result)
        self.assertTrue(result['issues'])
        return result
    def link(self, target, link):
        try:
            link.symlink_to(target)
        except OSError as error:
            if error.errno in (errno.EPERM, errno.ENOSYS, errno.EACCES, errno.ENOTSUP):
                self.skipTest('ENV: symlink unavailable: ' + str(error))
            raise
    def test_positive(self):
        r = gate.inventory(self.args)
        self.assertTrue(r['pass'], r)
        self.assertEqual(r['found'], 25)
        self.assertEqual(r['bounds']['per_image_bytes'], 1024**3)
        self.assertFalse(r['bounds']['snapshot_guarantee'])
    def test_changed_source_sha(self):
        self.file.write_bytes(b'// modified ish_aot\n')
        self.rejected()
    def test_wrong_pin(self):
        self.args.manifest_sha256 = '0' * 64
        self.rejected()
    def test_manifest_wrong_sha(self):
        self.manifest[self.file.name]['sha256'] = '0' * 64
        self.pin()
        self.rejected()
    def test_manifest_wrong_package(self):
        self.manifest[self.file.name]['package'] = 'wrong package'
        self.pin()
        self.rejected()
    def test_manifest_wrong_build_id(self):
        self.manifest[self.file.name]['build_id'] = '0' * 40
        self.pin()
        self.rejected()
    def test_manifest_extra_key(self):
        self.manifest['extra.S'] = self.manifest[self.file.name]
        self.pin()
        self.rejected()
    def test_manifest_duplicate_key(self):
        self.manifest_path.write_text('{"duplicate":1,"duplicate":2}')
        self.args.manifest_sha256 = hashlib.sha256(self.manifest_path.read_bytes()).hexdigest()
        self.rejected()
    def test_extra_source(self):
        (self.aot / 'unexpected.S').write_bytes(b'ish_aot')
        self.rejected()
    def test_missing_source(self):
        self.file.unlink()
        self.rejected()
    def test_source_symlink(self):
        target = self.root / 'target'
        self.file.rename(target)
        self.link(target, self.file)
        self.rejected()
    def test_directory_symlink(self):
        alias = self.root / 'alias'
        self.link(self.aot, alias)
        self.args.aot_dir = alias
        self.rejected()
    def test_fifo(self):
        self.file.unlink()
        try:
            os.mkfifo(self.file)
        except OSError as error:
            if error.errno in (errno.EPERM, errno.ENOSYS, errno.EACCES, errno.ENOTSUP):
                self.skipTest('ENV: FIFO unavailable: ' + str(error))
            if error.errno == errno.ENOENT and self.file.parent.is_dir():
                self.skipTest('ENV: mkfifo returned ENOENT despite existing parent; real FIFO untested')
            raise
        self.rejected()
    def test_mock_fifo_and_source_symlink_modes(self):
        original = gate.os.stat
        for mode in (stat.S_IFIFO, stat.S_IFLNK):
            def fake(path, *args, **kwargs):
                st = original(path, *args, **kwargs)
                if kwargs.get('dir_fd') is not None and path == self.file.name:
                    return SimpleNamespace(st_mode=mode | 0o600)
                return st
            with self.subTest(mode=mode), mock.patch.object(gate.os, 'stat', side_effect=fake):
                self.rejected()
    def test_mock_directory_symlink_mode(self):
        original = gate.os.stat
        def fake(path, *args, **kwargs):
            if os.fspath(path) == str(self.aot) and kwargs.get('follow_symlinks') is False:
                return SimpleNamespace(st_mode=stat.S_IFLNK | 0o777)
            return original(path, *args, **kwargs)
        with mock.patch.object(gate.os, 'stat', side_effect=fake):
            self.rejected()
    def test_budget_before_source_hash(self):
        original_stat = gate.os.stat
        original_read = gate.stable_read
        source_stat_calls = []
        source_reads = []
        def fake_stat(path, *args, **kwargs):
            st = original_stat(path, *args, **kwargs)
            if kwargs.get('dir_fd') is not None:
                source_stat_calls.append(path)
                if path == ROWS[-1]['filename']:
                    return SimpleNamespace(st_mode=st.st_mode, st_size=gate.MAX_IMAGE + 1)
            return st
        def spy_read(*args, **kwargs):
            if kwargs.get('dir_fd') is not None:
                source_reads.append(args[0])
            return original_read(*args, **kwargs)
        with mock.patch.object(gate.os, 'stat', side_effect=fake_stat), mock.patch.object(gate, 'stable_read', side_effect=spy_read):
            self.rejected()
        self.assertEqual(len(source_stat_calls), 25)
        self.assertEqual(source_reads, [])
    def mutate_read(self, kind):
        initial = self.file.stat()
        original_read = os.read
        fired = False
        def changed(fd, count):
            nonlocal fired
            block = original_read(fd, min(count, 8))
            if block and not fired:
                fired = True
                if kind == 'grow':
                    with self.file.open('ab') as f:
                        f.write(b'x')
                elif kind == 'truncate':
                    with self.file.open('r+b') as f:
                        f.truncate(2)
                elif kind == 'replace':
                    other = self.root / 'replacement'
                    other.write_bytes(self.file.read_bytes())
                    other.replace(self.file)
                elif kind == 'same-size':
                    with self.file.open('r+b') as f:
                        f.write(b'XX')
                    os.utime(self.file, ns=(initial.st_atime_ns, initial.st_mtime_ns + 1000000))
            return block
        with mock.patch.object(gate.os, 'read', side_effect=changed), self.assertRaises(gate.Invalid):
            gate.stable_read(str(self.file), initial, gate.MAX_IMAGE)
        self.assertTrue(fired)
    def test_read_growth(self):
        self.mutate_read('grow')
    def test_read_truncation(self):
        self.mutate_read('truncate')
    def test_read_path_replacement(self):
        self.mutate_read('replace')
    def test_read_same_size_mutation(self):
        self.mutate_read('same-size')
    def test_fd_identity_fields(self):
        initial = self.file.stat()
        original = gate.os.fstat
        for field in ('st_dev', 'st_ino', 'st_size', 'st_mtime_ns', 'st_ctime_ns'):
            calls = 0
            def mismatch(fd):
                nonlocal calls
                calls += 1
                st = original(fd)
                if calls == 2:
                    fields = {k: getattr(st, k) for k in ('st_mode', 'st_dev', 'st_ino', 'st_size', 'st_mtime_ns', 'st_ctime_ns')}
                    fields[field] += 1
                    return SimpleNamespace(**fields)
                return st
            with self.subTest(field=field), mock.patch.object(gate.os, 'fstat', side_effect=mismatch), self.assertRaises(gate.Invalid):
                gate.stable_read(str(self.file), initial, gate.MAX_IMAGE)
    def test_required_open_flags(self):
        original = gate.os.open
        flags_seen = []
        def opened(path, flags, *args, **kwargs):
            flags_seen.append(flags)
            return original(path, flags, *args, **kwargs)
        with mock.patch.object(gate.os, 'open', side_effect=opened):
            self.assertTrue(gate.inventory(self.args)['pass'])
        self.assertTrue(flags_seen)
        self.assertTrue(all(flags & os.O_NOFOLLOW and flags & os.O_NONBLOCK for flags in flags_seen))
    def test_cli_and_optimized_checks(self):
        cmd = [sys.executable, '-B', '-O', str(ROOT / 'r73-aot-preflight.py')]
        for key in ('catalog', 'aot_dir', 'manifest', 'manifest_sha256', 'report'):
            cmd += ['--' + key.replace('_', '-'), str(getattr(self.args, key))]
        p = subprocess.run(cmd, capture_output=True, text=True)
        self.assertEqual(p.returncode, 0, p.stderr + p.stdout)
        self.file.write_bytes(b'ish_aot changed')
        p = subprocess.run(cmd, capture_output=True, text=True)
        self.assertEqual(p.returncode, 2, p.stderr + p.stdout)
        self.assertFalse(json.loads(self.args.report.read_text())['pass'])

if __name__ == '__main__':
    unittest.main(verbosity=2)
