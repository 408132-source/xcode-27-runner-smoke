import hashlib
import json
import os
import stat
import tempfile
import unittest
import warnings
import zipfile
from pathlib import Path

import package_trollstore_ipa as p

COMMIT = '3ec7b74f8800038628f76d4bb2c927a8fdb5c23b'


class PackageTests(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.evidence = Path(self.tmp.name)
        self.names = []
        for bundle, executable in p.TARGETS.items():
            base = p.PREFIX if bundle == '.' else p.PREFIX + bundle + '/'
            self.names.extend((base + 'Info.plist', base + executable))
        self.make_archive(self.names)

    def tearDown(self):
        self.tmp.cleanup()

    def make_archive(self, names):
        source = self.evidence / p.SOURCE
        with zipfile.ZipFile(source, 'w', compression=zipfile.ZIP_STORED) as zf:
            for i, name in enumerate(names):
                zf.writestr(name, ('fixture-%03d' % i).encode())
        raw = source.read_bytes()
        report = {
            'revision': COMMIT, 'mode': 'release-aot', 'status': 'UNSIGNED_STATIC_ONLY',
            'configuration': 'Release', 'buildtype': 'release', 'jit_emit': False,
            'signing_allowed': False, 'device_runtime': 'NOT_RUN',
            'targets': {x: {} for x in p.TARGETS.values()},
            'archive': {'bytes': len(raw), 'sha256': hashlib.sha256(raw).hexdigest(), 'count': len(names)},
        }
        (self.evidence / 'app.json').write_text(json.dumps(report))
        return report, source

    def test_valid_release_aot_creates_exact_unsigned_ipa_and_receipt(self):
        _, source = self.make_archive(self.names)
        output = p.package(self.evidence, COMMIT)
        self.assertEqual(output.name, p.OUTPUT)
        self.assertEqual(output.read_bytes(), source.read_bytes())
        receipt = json.loads((self.evidence / 'trollstore.json').read_text())
        self.assertEqual(receipt['source_commit'], COMMIT)
        self.assertFalse(receipt['signing_allowed'])
        self.assertEqual(receipt['device_runtime'], 'NOT_RUN')
        self.assertEqual(receipt['trollstore_install'], 'NOT_RUN')

    def test_rejects_non_release_or_signed_receipts(self):
        for field, value in [('mode', 'debug-jit'), ('configuration', 'Debug'),
                             ('jit_emit', True), ('signing_allowed', True),
                             ('status', 'SIGNED')]:
            with self.subTest(field=field):
                self.make_archive(self.names)
                receipt_path = self.evidence / 'app.json'
                report = json.loads(receipt_path.read_text())
                report[field] = value
                receipt_path.write_text(json.dumps(report))
                with self.assertRaises(ValueError):
                    p.package(self.evidence, COMMIT)
                self.assertFalse((self.evidence / p.OUTPUT).exists())

    def test_rejects_incomplete_extension_payload(self):
        self.make_archive(self.names[:-1])
        with self.assertRaises(ValueError):
            p.package(self.evidence, COMMIT)

    def test_rejects_stale_archive_receipt(self):
        _, source = self.make_archive(self.names)
        source.write_bytes(source.read_bytes() + b'changed')
        with self.assertRaises(ValueError):
            p.package(self.evidence, COMMIT)

    def test_rejects_duplicate_entry(self):
        with warnings.catch_warnings():
            warnings.simplefilter('ignore', UserWarning)
            self.make_archive(self.names + [self.names[0]])
        with self.assertRaises(ValueError):
            p.package(self.evidence, COMMIT)

    def test_rejects_path_traversal(self):
        self.make_archive(self.names + [p.PREFIX + '../outside'])
        with self.assertRaises(ValueError):
            p.package(self.evidence, COMMIT)

    def test_rejects_symlink_entry(self):
        self.make_archive(self.names)
        source = self.evidence / p.SOURCE
        extra = zipfile.ZipInfo(p.PREFIX + 'linked')
        extra.create_system = 3
        extra.external_attr = (stat.S_IFLNK | 0o777) << 16
        with zipfile.ZipFile(source, 'a') as zf:
            zf.writestr(extra, b'outside')
        raw = source.read_bytes()
        report = json.loads((self.evidence / 'app.json').read_text())
        report['archive'] = {'bytes': len(raw), 'sha256': hashlib.sha256(raw).hexdigest(),
                             'count': len(self.names) + 1}
        (self.evidence / 'app.json').write_text(json.dumps(report))
        with self.assertRaises(ValueError):
            p.package(self.evidence, COMMIT)

    def test_rejects_crc_damage_after_matching_archive_receipt(self):
        _, source = self.make_archive(self.names)
        raw = bytearray(source.read_bytes())
        marker = b'fixture-000'
        at = raw.find(marker)
        self.assertGreaterEqual(at, 0)
        raw[at] ^= 1
        source.write_bytes(raw)
        report = json.loads((self.evidence / 'app.json').read_text())
        report['archive'] = {'bytes': len(raw), 'sha256': hashlib.sha256(raw).hexdigest(),
                             'count': len(self.names)}
        (self.evidence / 'app.json').write_text(json.dumps(report))
        with self.assertRaises(ValueError):
            p.package(self.evidence, COMMIT)

    def test_never_overwrites_existing_output(self):
        output = self.evidence / p.OUTPUT
        output.write_bytes(b'existing')
        with self.assertRaises(ValueError):
            p.package(self.evidence, COMMIT)
        self.assertEqual(output.read_bytes(), b'existing')

    def test_rejects_missing_or_stale_revision(self):
        for revision in (None, 'f' * 40):
            with self.subTest(revision=revision):
                report, _ = self.make_archive(self.names)
                if revision is None:
                    del report['revision']
                else:
                    report['revision'] = revision
                (self.evidence / 'app.json').write_text(json.dumps(report))
                with self.assertRaisesRegex(ValueError, 'source revision mismatch'):
                    p.package(self.evidence, COMMIT)
                for name in (p.OUTPUT, 'trollstore.json'):
                    self.assertFalse((self.evidence / name).exists())

    def test_rejects_invalid_commit(self):
        with self.assertRaises(ValueError):
            p.package(self.evidence, 'not-a-commit')


if __name__ == '__main__':
    unittest.main()
