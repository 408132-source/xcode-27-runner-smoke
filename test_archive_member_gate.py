"""Bounded offline tests. Run: python3 -IB -m unittest discover -s . -v
All temporary files stay beside this file. No production files are modified.
"""
from contextlib import redirect_stdout, redirect_stderr
from copy import deepcopy
import hashlib
import io
import json
import os
from pathlib import Path
import tempfile
import unittest

import archive_member_gate as gate

ROOT = Path(__file__).resolve().parent
TARGETS = Path(os.environ.get("R73_ARCHIVE_TARGETS", ROOT.parent / "failed-run-verifier-source-r1/r73-aot-targets.json"))
TARGETS_SHA256 = "816ecb2e61b84714ca6e0958cda3d5ee2cde78589a55abc047359a869fa070c5"


class ArchiveMemberGateTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        raw = TARGETS.read_bytes()
        if hashlib.sha256(raw).hexdigest() != TARGETS_SHA256:
            raise AssertionError("pinned target fixture changed")
        cls.targets = json.loads(raw)
        cls.names = list(gate.expected_members(cls.targets))

    def listing(self, names=None):
        return ("\n".join(self.names if names is None else names) + "\n").encode()

    def check(self, raw, rc=0):
        return gate.validate_gate(raw, self.targets, ar_exit_code=rc)

    def rejects(self, names):
        with self.assertRaises(gate.GateError):
            self.check(self.listing(names))

    def test_standard_25_exact_names(self):
        result = self.check(self.listing())
        self.assertEqual((result["object_count"], result["raw_line_count"],
                          result["metadata_count"]), (25, 25, 0))
        self.assertEqual(set(result["members"]), set(self.names))

    def test_all_four_exact_darwin_metadata_variants(self):
        for metadata in sorted(gate.DARWIN_INDEX_NAMES):
            for pos in (0, 12, 25):
                with self.subTest(metadata=metadata, position=pos):
                    names = self.names.copy()
                    names.insert(pos, metadata)
                    result = self.check(self.listing(names))
                    self.assertEqual((result["raw_line_count"], result["object_count"],
                                      result["metadata_count"]), (26, 25, 1))
                    self.assertEqual(result["metadata"], [metadata])

    def test_metadata_only_does_not_pass(self):
        self.rejects(["__.SYMDEF"])

    def test_missing_and_extra_at_exact_25(self):
        self.rejects(self.names[:-1] + ["aot_unexpected.o"])

    def test_missing(self):
        self.rejects(self.names[:-1])

    def test_extra(self):
        self.rejects(self.names + ["aot_unexpected.o"])

    def test_duplicate_at_exact_25(self):
        self.rejects(self.names[:-1] + [self.names[0]])

    def test_duplicate_as_26th_object(self):
        self.rejects(self.names + [self.names[0]])

    def test_duplicate_metadata_rejected(self):
        self.rejects(["__.SYMDEF", "__.SYMDEF"] + self.names)

    def test_multiple_index_forms_rejected(self):
        self.rejects(["__.SYMDEF", "__.SYMDEF SORTED"] + self.names)

    def test_stub_replacement_and_extra(self):
        self.rejects(self.names[:-1] + ["aot_none.o"])
        self.rejects(self.names + ["aot_none.o"])

    def test_wrong_suffixes(self):
        for bad in (self.names[0][:-2] + ".S", self.names[0] + ".tmp",
                    self.names[0][:-2] + ".O", self.names[0][:-2] + ".obj"):
            with self.subTest(bad=bad):
                self.rejects([bad] + self.names[1:])

    def test_paths_and_injection_are_data_not_names(self):
        for bad in ("/tmp/" + self.names[0], "./" + self.names[0],
                    "../" + self.names[0], "x/../" + self.names[0],
                    "x\\" + self.names[0], "$(echo injected).o", "@names",
                    self.names[0] + "/", "-" + self.names[0]):
            with self.subTest(bad=bad):
                self.rejects([bad] + self.names[1:])

    def test_metadata_prefixes_and_lookalikes_rejected(self):
        for bad in ("__.SYMDEF.o", "__.SYMDEF_64evil", "__.SYMDEF SORTED ",
                    " __.SYMDEF", "__.SYMDEF/", "__.SYMDEF_64 SORTED.tmp",
                    "/", "//", "#1/12", "__.SYMDEF\x00", "__ .SYMDEF"):
            with self.subTest(bad=bad):
                self.rejects([bad] + self.names)

    def test_non_utf8(self):
        with self.assertRaisesRegex(gate.GateError, "not UTF-8"):
            self.check(self.listing() + b"\xff\n")

    def test_whitespace_controls_blank_and_crlf(self):
        for raw in (b"\n" + self.listing(), self.listing() + b"\n",
                    self.listing().replace(b"\n", b"\r\n"),
                    b" " + self.listing(), b"\xef\xbb\xbf" + self.listing(),
                    self.listing().replace(b".o\n", b".o\x00\n", 1)):
            with self.subTest(raw_prefix=repr(raw[:40])):
                with self.assertRaises(gate.GateError):
                    self.check(raw)

    def test_empty_and_oversized(self):
        for raw in (b"", b"x" * (gate.LISTING_LIMIT + 1)):
            with self.assertRaises(gate.GateError):
                self.check(raw)

    def test_order_and_optional_terminal_lf(self):
        self.check(self.listing(list(reversed(self.names))))
        self.check(self.listing()[:-1])

    def test_upstream_failure_cannot_be_rescued_by_complete_stdout(self):
        for rc in (1, 2, -9, 127, None, False, "0"):
            with self.subTest(rc=rc):
                with self.assertRaisesRegex(gate.GateError, "upstream ar"):
                    self.check(self.listing(), rc)

    def test_gate_requires_explicit_exit_status(self):
        with self.assertRaises(TypeError):
            gate.validate_gate(self.listing(), self.targets)

    def test_parse_only_is_not_gate_proof(self):
        result = gate.validate_member_names(self.listing(), self.targets)
        self.assertEqual(result["status"], "pass_member_names_only")
        self.assertNotIn("ar_exit_code", result)
        result = self.check(self.listing())
        self.assertEqual(result["exit_status_source"], "caller_supplied_not_attested")

    def test_invalid_target_counts_names_and_duplicates(self):
        for bad in ("../aot_bad.S", "/aot_bad.S", "aot_bad.s", "aot_none.S",
                    "aot_bad.S\n", "aot_bad.S.tmp", 42):
            targets = deepcopy(self.targets)
            targets["images"][0]["filename"] = bad
            with self.subTest(bad=bad):
                with self.assertRaises(gate.GateError):
                    gate.expected_members(targets)
        targets = deepcopy(self.targets)
        targets["images"][0]["filename"] = targets["images"][1]["filename"]
        with self.assertRaises(gate.GateError):
            gate.expected_members(targets)
        for targets in ({}, [], {"images": []}, {"images": self.targets["images"][:-1]}):
            with self.assertRaises(gate.GateError):
                gate.expected_members(targets)

    def test_reentry_after_failure_does_not_mutate_inputs(self):
        before = deepcopy(self.targets)
        first = self.check(self.listing())
        with self.assertRaises(gate.GateError):
            self.check(self.listing(), 1)
        with self.assertRaises(gate.GateError):
            self.check(self.listing(self.names[:-1]))
        self.assertEqual(self.check(self.listing()), first)
        self.assertEqual(self.targets, before)

    def test_cli_success_failure_and_required_status(self):
        with tempfile.TemporaryDirectory(dir=ROOT) as temporary:
            path = Path(temporary) / "listing.txt"
            path.write_bytes(self.listing(["__.SYMDEF SORTED"] + self.names))
            args = ["--targets", str(TARGETS), "--listing", str(path)]
            with redirect_stdout(io.StringIO()) as out:
                self.assertEqual(gate.main(args + ["--ar-exit-code", "0"]), 0)
            self.assertEqual(json.loads(out.getvalue())["object_count"], 25)
            with redirect_stdout(io.StringIO()) as out:
                self.assertEqual(gate.main(args + ["--ar-exit-code", "1"]), 1)
            self.assertEqual(json.loads(out.getvalue())["status"], "fail")
            with redirect_stderr(io.StringIO()), self.assertRaises(SystemExit) as exc:
                gate.main(args)
            self.assertEqual(exc.exception.code, 2)

    def test_cli_duplicate_json_key_fails(self):
        with tempfile.TemporaryDirectory(dir=ROOT) as temporary:
            path = Path(temporary) / "targets.json"
            path.write_text('{"images":[],"images":[]}', encoding="utf-8")
            with redirect_stdout(io.StringIO()) as out:
                rc = gate.main(["--targets", str(path), "--listing", str(path),
                                "--ar-exit-code", "0"])
            self.assertEqual(rc, 1)
            self.assertIn("duplicate JSON key", json.loads(out.getvalue())["error"])


if __name__ == "__main__":
    unittest.main()
