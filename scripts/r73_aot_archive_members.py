#!/usr/bin/env python3
"""Pure archive-listing gate; no archiver, compiler, recorder or target execution."""
import argparse
from collections import Counter
import json
from pathlib import Path
import re
import sys

INDEXES = frozenset(("__.SYMDEF", "__.SYMDEF SORTED", "__.SYMDEF_64", "__.SYMDEF_64 SORTED"))

def check_members(config, listing):
    rows = config.get("images", [])
    names = [r.get("filename", "") for r in rows]
    if len(names) != 25 or len(set(names)) != 25 or any(
            not re.fullmatch(r"aot_[A-Za-z0-9_.-]+\.S", n) for n in names):
        raise ValueError("targets must contain exactly 25 unique safe AOT filenames")
    expected = Counter(n[:-2] + ".o" for n in names)
    members = listing.splitlines()
    indexes = [n for n in members if n in INDEXES]
    objects = Counter(n for n in members if n not in INDEXES)
    missing = sorted((expected - objects).elements())
    unexpected = sorted((objects - expected).elements())
    issues = []
    if len(indexes) > 1:
        issues.append("multiple archive indexes")
    if missing:
        issues.append("missing expected objects")
    if unexpected:
        issues.append("unexpected or duplicate objects")
    return dict(passed=not issues, expected_objects=25, object_count=sum(objects.values()),
                indexes=indexes, missing=missing, unexpected=unexpected, issues=issues,
                scope="listing-only; not object content, Apple ABI, linking or runtime proof")

def bounded_text(path, limit):
    with Path(path).open("rb") as f:
        data = f.read(limit + 1)
    if len(data) > limit:
        raise ValueError("input exceeds bounded listing/config limit")
    return data.decode("utf-8", "strict")

def main():
    p = argparse.ArgumentParser(description=__doc__)
    p.add_argument("--targets", required=True)
    p.add_argument("--members", required=True)
    a = p.parse_args()
    try:
        result = check_members(json.loads(bounded_text(a.targets, 8 * 1024**2)),
                               bounded_text(a.members, 64 * 1024))
    except (ValueError, OSError, TypeError, AttributeError) as e:
        print(json.dumps(dict(passed=False, error=str(e))))
        return 2
    print(json.dumps(result, sort_keys=True))
    return 0 if result["passed"] else 2

if __name__ == "__main__":
    sys.exit(main())
