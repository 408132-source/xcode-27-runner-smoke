#!/usr/bin/env python3
"""Offline exact-name gate for raw `ar -t` stdout; never invokes a command.

The caller must supply the actual ar exit status. A claimed zero is not an
attestation: production callers must also fail immediately when ar fails.
Only member *names* are checked here, not object contents, AOJIT input or ABI.
"""
import argparse
from collections import Counter
import json
from pathlib import Path
import re
import sys

DARWIN_INDEX_NAMES = frozenset((
    "__.SYMDEF", "__.SYMDEF SORTED", "__.SYMDEF_64", "__.SYMDEF_64 SORTED",
))
LISTING_LIMIT = 65536
TARGETS_LIMIT = 1048576


class GateError(ValueError):
    pass


def require(condition, message):
    if not condition:
        raise GateError(message)


def unique_object(pairs):
    obj = {}
    for key, value in pairs:
        require(key not in obj, "duplicate JSON key: " + repr(key))
        obj[key] = value
    return obj


def expected_members(targets):
    """Use current pinned targets; do not replace their original full verifier."""
    require(isinstance(targets, dict), "targets must be a JSON object")
    rows = targets.get("images")
    require(isinstance(rows, list) and len(rows) == 25,
            "targets must contain exactly 25 images")
    names = []
    for row in rows:
        require(isinstance(row, dict), "image must be an object")
        filename = row.get("filename")
        require(isinstance(filename, str) and
                re.fullmatch(r"aot_[A-Za-z0-9_.-]+\.S", filename) is not None,
                "unsafe or wrong-suffix target filename: " + repr(filename))
        name = filename[:-2] + ".o"
        require(name != "aot_none.o", "stub target is forbidden")
        names.append(name)
    require(len(set(names)) == 25, "duplicate target member names")
    return tuple(names)


def validate_member_names(raw, targets):
    """Pure parsing only. Does NOT imply upstream ar succeeded."""
    expected = expected_members(targets)
    require(isinstance(raw, bytes), "listing must be raw bytes")
    require(0 < len(raw) <= LISTING_LIMIT, "empty or oversized listing")
    try:
        text = raw.decode("utf-8", errors="strict")
    except UnicodeDecodeError as exc:
        raise GateError("listing is not UTF-8") from exc
    lines = text.split("\n")
    if lines[-1] == "":
        lines.pop()  # exactly one optional terminal LF, never strip member data
    require(all(lines), "blank member line")
    counts = Counter(lines)
    duplicates = sorted(name for name, count in counts.items() if count > 1)
    require(not duplicates, "duplicate archive entries: " + repr(duplicates))
    metadata = [name for name in lines if name in DARWIN_INDEX_NAMES]
    require(len(metadata) <= 1, "multiple archive symbol indices")
    members = [name for name in lines if name not in DARWIN_INDEX_NAMES]
    missing = sorted(set(expected) - set(members))
    unexpected = sorted(set(members) - set(expected))
    require(not missing and not unexpected,
            "member mismatch; missing=" + repr(missing) +
            "; unexpected=" + repr(unexpected))
    require(len(members) == 25, "expected exactly 25 object members")
    return dict(status="pass_member_names_only", expected_count=25,
                raw_line_count=len(lines), object_count=len(members),
                metadata_count=len(metadata), metadata=metadata,
                members=sorted(members))


def validate_gate(raw, targets, *, ar_exit_code):
    """Required upstream result channel; never infer success from stdout."""
    require(type(ar_exit_code) is int and ar_exit_code == 0,
            "upstream ar did not succeed (exit=" + repr(ar_exit_code) + ")")
    result = validate_member_names(raw, targets)
    result.update(status="pass_archive_member_names_only", ar_exit_code=0,
                  exit_status_source="caller_supplied_not_attested")
    return result


def read_bounded(path, limit):
    with Path(path).open("rb") as stream:
        raw = stream.read(limit + 1)
    require(len(raw) <= limit, "input exceeds byte limit: " + str(path))
    return raw


def main(argv=None):
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--targets", required=True, help="pinned targets JSON")
    parser.add_argument("--listing", required=True, help="raw ar -t stdout file")
    parser.add_argument("--ar-exit-code", type=int, required=True,
                        help="actual upstream ar status; never assume zero")
    args = parser.parse_args(argv)
    try:
        # Fail closed on failed/missing status, even with a complete old listing.
        require(args.ar_exit_code == 0, "upstream ar did not succeed (exit=" +
                repr(args.ar_exit_code) + ")")
        targets = json.loads(read_bounded(args.targets, TARGETS_LIMIT).decode("utf-8"),
                             object_pairs_hook=unique_object)
        result = validate_gate(read_bounded(args.listing, LISTING_LIMIT), targets,
                               ar_exit_code=args.ar_exit_code)
    except (GateError, OSError, UnicodeError, json.JSONDecodeError) as exc:
        print(json.dumps(dict(status="fail", error=str(exc)), ensure_ascii=True))
        return 1
    print(json.dumps(result, sort_keys=True, ensure_ascii=True))
    return 0


if __name__ == "__main__":
    sys.exit(main())
