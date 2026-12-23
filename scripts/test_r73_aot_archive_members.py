#!/usr/bin/env python3
"""Synthetic-only tests. Never import or execute the recorder."""
import json
from pathlib import Path
import subprocess
import sys
import unittest
import tempfile
import os
import shutil
from r73_aot_archive_members import check_members, INDEXES

ROOT = Path(__file__).resolve().parent
REPO = ROOT.parent
CONFIG = json.loads((REPO / "scripts/r73-aot-targets.json").read_text())
NAMES = [r["filename"][:-2] + ".o" for r in CONFIG["images"]]

def check(lines):
    return check_members(CONFIG, "\n".join(lines) + "\n")

class Members(unittest.TestCase):
    def test_exact(self):
        self.assertTrue(check(NAMES)["passed"])
    def test_reordered(self):
        self.assertTrue(check(list(reversed(NAMES)))["passed"])
    def test_known_index_forms(self):
        for index in INDEXES:
            with self.subTest(index=index):
                self.assertTrue(check([index] + NAMES)["passed"])
    def test_bad_index_is_not_hidden(self):
        self.assertFalse(check(["__.SYMDEF_FAKE"] + NAMES)["passed"])
    def test_index_cannot_replace_object(self):
        lines = ["__.SYMDEF"] + NAMES[:-1]
        self.assertEqual(len(lines), 25)  # old line-count gate accepts
        self.assertFalse(check(lines)["passed"])
    def test_duplicate_replaces_missing(self):
        self.assertFalse(check(NAMES[:-1] + [NAMES[0]])["passed"])
    def test_extra_duplicate(self):
        self.assertFalse(check(NAMES + [NAMES[0]])["passed"])
    def test_missing(self):
        self.assertFalse(check(NAMES[:-1])["passed"])
    def test_stub(self):
        self.assertFalse(check(["aot_none.o"])["passed"])
        self.assertFalse(check(NAMES[:-1] + ["aot_none.o"])["passed"])
    def test_path_not_basename_normalized(self):
        self.assertFalse(check(["dir/" + NAMES[0]] + NAMES[1:])["passed"])
    def test_multiple_indexes(self):
        self.assertFalse(check(["__.SYMDEF", "__.SYMDEF SORTED"] + NAMES)["passed"])
    def test_blank_and_unknown(self):
        self.assertFalse(check(NAMES + [""])["passed"])
        self.assertFalse(check(NAMES + ["random.o"])["passed"])
    def test_bad_target_config(self):
        with self.assertRaises(ValueError):
            check_members({"images": CONFIG["images"][:-1]}, "")
    def test_empty(self):
        self.assertFalse(check_members(CONFIG, "")["passed"])
    def test_cli(self):
        temp = tempfile.TemporaryDirectory(prefix="r73-archive-test-")
        self.addCleanup(temp.cleanup)
        listing = Path(temp.name) / "members.txt"
        listing.write_text("\n".join(NAMES) + "\n")
        cmd = [sys.executable, "-B", str(ROOT / "r73_aot_archive_members.py"), "--targets",
               str(REPO / "scripts/r73-aot-targets.json"), "--members", str(listing)]
        self.assertEqual(subprocess.run(cmd, capture_output=True).returncode, 0)
        listing.write_text("\n".join(NAMES[:-1] + [NAMES[0]]) + "\n")
        self.assertEqual(subprocess.run(cmd, capture_output=True).returncode, 2)

    def test_exact_workflow_archive_gate_propagates_tool_and_set_failures(self):
        # Run only the extracted archive gate in a disposable fixture. xcrun is
        # a public local shell stub, never an Apple compiler/archiver or recorder.
        workflow = (REPO / '.github/workflows/minis-ios.yml').read_text()
        start = workflow.index('          test -s deps/libs/libish_aot.a\n')
        end = workflow.index('          echo "build_ish and non-empty AOT archive finished:', start)
        gate = '\n'.join(line[10:] for line in workflow[start:end].splitlines())
        bash = shutil.which('bash')
        if not bash:
            self.skipTest('ENV: bash not available; exact workflow snippet not run')
        with tempfile.TemporaryDirectory(prefix='r73-archive-wiring-') as td:
            root = Path(td)
            upstream = root / 'upstream'
            archive = upstream / 'deps/libs/libish_aot.a'
            archive.parent.mkdir(parents=True)
            archive.write_bytes(b'nonempty fixture only, not a real archive')
            scripts = root / 'scripts'
            scripts.mkdir()
            for name in ('r73_aot_archive_members.py', 'r73-aot-targets.json'):
                shutil.copyfile(ROOT / name, scripts / name)
            tools = root / 'tools'
            tools.mkdir()
            xcrun = tools / 'xcrun'
            xcrun.write_text('#!/bin/sh\nset -eu\ntest "$1" = ar\ntest "$2" = -t\ncat "$R73_TEST_LISTING"\nexit "$R73_TEST_AR_RC"\n')
            xcrun.chmod(0o700)
            listing = root / 'input-listing.txt'
            environment = dict(os.environ, PATH=str(tools) + os.pathsep + os.environ.get('PATH', ''), GITHUB_WORKSPACE=str(root), R73_TEST_LISTING=str(listing))
            cases = (('gnu-visible-index', ['__.SYMDEF'] + NAMES, 0, 0),
                     ('llvm-hidden-index', NAMES, 0, 0),
                     ('tool-failure-even-with-good-output', NAMES, 7, 7),
                     ('index-cannot-replace-an-image', ['__.SYMDEF'] + NAMES[:-1], 0, 2))
            for label, members, ar_rc, expected in cases:
                with self.subTest(label=label):
                    evidence = root / 'r73-aot-evidence'
                    if evidence.exists():
                        shutil.rmtree(evidence)
                    listing.write_text('\n'.join(members) + '\n')
                    environment['R73_TEST_AR_RC'] = str(ar_rc)
                    process = subprocess.run([bash, '-c', 'set -euo pipefail\n' + gate], cwd=upstream, env=environment, capture_output=True, text=True, timeout=15)
                    self.assertEqual(process.returncode, expected, process.stderr + process.stdout)
                    report = evidence / 'archive/result.json'
                    if ar_rc:
                        self.assertFalse(report.exists(), 'ar failure must stop before helper')
                    else:
                        self.assertEqual(json.loads(report.read_text())['passed'], expected == 0)

if __name__ == "__main__":
    unittest.main()
