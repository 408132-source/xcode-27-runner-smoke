#!/usr/bin/env python3
"""Bounded R73 inventory candidate; no build/device/ABI changes or snapshot claim."""
import argparse
import hashlib
import json
import os
from pathlib import Path
import re
import stat
import sys

MAX_IMAGE = 1024**3
MAX_TOTAL = 2 * 1024**3
MAX_META = 2 * 1024**2
CHUNK = 1024**2

class Invalid(ValueError):
    pass

def require(ok, message):
    if not ok:
        raise Invalid(message)

def identity(st):
    return (st.st_dev, st.st_ino, st.st_size, st.st_mtime_ns, st.st_ctime_ns)

def check_budget(sizes):
    """Pure arithmetic: test GiB boundaries without allocating large files."""
    sizes = list(sizes)
    require(len(sizes) == 25, 'inventory must contain exactly 25 files')
    require(all(type(n) is int and 0 < n <= MAX_IMAGE for n in sizes),
            'file-type-or-size: image exceeds 1GiB or is empty')
    total = sum(sizes)
    require(total <= MAX_TOTAL, 'total-size exceeds 2GiB')
    return total

def no_duplicates(pairs):
    out = {}
    for key, value in pairs:
        require(key not in out, 'duplicate manifest key')
        out[key] = value
    return out

def stable_read(name, initial, limit, dir_fd=None, collect=False):
    """Same fd for bounded hash/marker; revalidate fd and pathname identities."""
    require(stat.S_ISREG(initial.st_mode) and 0 < initial.st_size <= limit,
            'file-type-or-size')
    flags = os.O_RDONLY | os.O_NOFOLLOW | os.O_NONBLOCK
    fd = os.open(name, flags, dir_fd=dir_fd)
    try:
        start = os.fstat(fd)
        path_start = os.stat(name, dir_fd=dir_fd, follow_symlinks=False)
        require(stat.S_ISREG(start.st_mode) and stat.S_ISREG(path_start.st_mode),
                'opened file is not regular')
        require(identity(initial) == identity(start) == identity(path_start),
                'file changed before read')
        digest, count, prefix, chunks = hashlib.sha256(), 0, bytearray(), []
        while True:
            block = os.read(fd, min(CHUNK, initial.st_size - count + 1))
            if not block:
                break
            count += len(block)
            require(count <= initial.st_size and count <= limit, 'file grew during read')
            digest.update(block)
            prefix.extend(block[:max(0, 65536 - len(prefix))])
            if collect:
                chunks.append(block)
        end = os.fstat(fd)
        path_end = os.stat(name, dir_fd=dir_fd, follow_symlinks=False)
        require(count == initial.st_size, 'file truncated during read')
        require(stat.S_ISREG(path_end.st_mode) and
                identity(initial) == identity(end) == identity(path_end),
                'file changed during read')
        return digest.hexdigest(), bytes(prefix), b''.join(chunks) if collect else None
    finally:
        os.close(fd)

def metadata(path):
    path = os.fspath(path)
    initial = os.stat(path, follow_symlinks=False)
    return stable_read(path, initial, MAX_META, collect=True)[2]

def expected_rows(catalog):
    text = metadata(catalog).decode('utf-8')
    start = text.index('static let catalog:')
    end = text.find('\n    ]', start)
    require(end >= 0, 'catalog closing delimiter missing')
    rows = re.findall(r'build: AOJITBuild\(file: "(aot_[^"]+\.S)", buildId: "([0-9a-f]{40})", package: "([^"]+)"', text[start:end])
    require(len(rows) == 25 and len({r[0] for r in rows}) == 25,
            'catalog must contain 25 unique recorded image rows')
    require(all(re.fullmatch(r'aot_[A-Za-z0-9_.-]+\.S', r[0]) for r in rows),
            'unsafe catalog filename')
    return rows

def source_names(root_fd):
    return {name for name in os.listdir(root_fd) if name.endswith('.S')}

def inventory(args):
    rows = expected_rows(args.catalog)
    names = {r[0] for r in rows}
    result = dict(schema='r73-aot-input-preflight-r1', catalog_rows=25,
                  found=0, total_bytes=0, manifest_verified=False, images={},
                  issues=[], device_access=False, build_performed=False,
                  bounds=dict(per_image_bytes=MAX_IMAGE, total_bytes=MAX_TOTAL,
                              stable_fd_checks=True, snapshot_guarantee=False))
    root_fd = None
    try:
        mb = metadata(args.manifest)
        require(hashlib.sha256(mb).hexdigest() == args.manifest_sha256,
                'manifest pin mismatch')
        manifest = json.loads(mb, object_pairs_hook=no_duplicates)
        require(isinstance(manifest, dict) and set(manifest) == names,
                'manifest must contain exact 25 image keys')
        for name, bid, package in rows:
            entry = manifest[name]
            require(isinstance(entry, dict) and entry.get('build_id') == bid and
                    entry.get('package') == package and
                    isinstance(entry.get('sha256'), str) and
                    re.fullmatch(r'[0-9a-f]{64}', entry['sha256']),
                    'manifest-mismatch: ' + name)
        root = os.fspath(args.aot_dir)
        root_initial = os.stat(root, follow_symlinks=False)
        require(stat.S_ISDIR(root_initial.st_mode), 'AOT directory must be real, not symlink')
        root_fd = os.open(root, os.O_RDONLY | os.O_DIRECTORY | os.O_NOFOLLOW | os.O_NONBLOCK)
        require(identity(root_initial) == identity(os.fstat(root_fd)), 'AOT directory replaced')
        require(source_names(root_fd) == names, 'unexpected or missing image files')
        initial = {}
        for name, _, _ in rows:
            initial[name] = os.stat(name, dir_fd=root_fd, follow_symlinks=False)
            require(stat.S_ISREG(initial[name].st_mode), 'file-type-or-size: ' + name)
        # All 25 stats and both finite budgets checked before any source hash.
        result['total_bytes'] = check_budget(st.st_size for st in initial.values())
        for name, bid, package in rows:
            digest, prefix, _ = stable_read(name, initial[name], MAX_IMAGE, dir_fd=root_fd)
            require(b'ish_aot' in prefix, 'expected-AOT-markers-not-found: ' + name)
            require(digest == manifest[name]['sha256'], 'manifest-mismatch: ' + name)
            result['images'][name] = dict(build_id=bid, package=package,
                                         size=initial[name].st_size, sha256=digest)
        # Catch replacement/mutation of an earlier file while later files were read.
        for name in names:
            current = os.stat(name, dir_fd=root_fd, follow_symlinks=False)
            require(stat.S_ISREG(current.st_mode) and identity(current) == identity(initial[name]),
                    'file changed after read: ' + name)
        require(source_names(root_fd) == names, 'source set changed during inventory')
        require(identity(root_initial) == identity(os.fstat(root_fd)) ==
                identity(os.stat(root, follow_symlinks=False)), 'AOT directory changed')
        result['manifest_verified'] = True
    except (OSError, ValueError, TypeError, KeyError, AttributeError) as error:
        result['issues'].append(dict(error=str(error), detail=type(error).__name__))
    finally:
        if root_fd is not None:
            os.close(root_fd)
    result['found'] = len(result['images'])
    result['pass'] = result['found'] == 25 and result['manifest_verified'] and not result['issues']
    return result

def parser():
    p = argparse.ArgumentParser(description=__doc__)
    for name in ('catalog', 'aot-dir', 'manifest', 'report'):
        p.add_argument('--' + name, type=Path, required=True)
    p.add_argument('--manifest-sha256', required=True)
    return p

def main(argv=None):
    args = parser().parse_args(argv)
    try:
        result = inventory(args)
    except (OSError, ValueError, TypeError) as error:
        result = dict(schema='r73-aot-input-preflight-r1', catalog_rows=0, found=0,
                      total_bytes=0, manifest_verified=False, images={},
                      issues=[dict(error=str(error), detail=type(error).__name__)],
                      device_access=False, build_performed=False, **{'pass': False})
    args.report.parent.mkdir(parents=True, exist_ok=True)
    args.report.write_text(json.dumps(result, indent=2) + '\n')
    print(json.dumps({key: result[key] for key in ('pass', 'catalog_rows', 'found', 'manifest_verified')}))
    return 0 if result['pass'] else 2

if __name__ == '__main__':
    sys.exit(main())
