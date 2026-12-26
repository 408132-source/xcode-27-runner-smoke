"""Apply the pinned iSH host-uname bounds fix to a disposable CI checkout."""
import argparse
import hashlib
import os
import stat
import tempfile
from pathlib import Path

BASE_SHA256 = '775895304b53a71b3898cabe0482c24d4cc3bc732b350551e2b0469284b211ea'
ORIGINAL = b'    strcpy(uts->hostname, hostname);'
PATCHED = b'    snprintf(uts->hostname, sizeof(uts->hostname), "%s", hostname ? hostname : "");'
PATH = Path('deps/ish/kernel/uname.c')


def sha(data):
    return hashlib.sha256(data).hexdigest()


def validate(path=PATH):
    path = Path(path)
    info = path.lstat()
    if not stat.S_ISREG(info.st_mode):
        raise ValueError('uname source must be a regular file')
    data = path.read_bytes()
    if data.count(PATCHED) != 1 or ORIGINAL in data:
        raise ValueError('pinned bounded uname patch is not present exactly once')
    changed = data.replace(PATCHED, ORIGINAL, 1)
    if sha(changed) != BASE_SHA256:
        raise ValueError('patched uname source differs outside the approved one-line change')
    return sha(data)


def apply(path=PATH):
    path = Path(path)
    info = path.lstat()
    if not stat.S_ISREG(info.st_mode):
        raise ValueError('uname source must be a regular file')
    data = path.read_bytes()
    if sha(data) != BASE_SHA256 or data.count(ORIGINAL) != 1:
        raise ValueError('unexpected pinned iSH uname source or patch site')
    fixed = data.replace(ORIGINAL, PATCHED, 1)
    if sha(fixed.replace(PATCHED, ORIGINAL, 1)) != BASE_SHA256:
        raise ValueError('patch changed more than the selected call')
    fd, tmp = tempfile.mkstemp(prefix='.uname-patch-', dir=path.parent)
    try:
        with os.fdopen(fd, 'wb') as stream:
            stream.write(fixed)
            stream.flush()
            os.fsync(stream.fileno())
        os.chmod(tmp, stat.S_IMODE(info.st_mode))
        os.replace(tmp, path)
    except BaseException:
        try:
            os.unlink(tmp)
        except FileNotFoundError:
            pass
        raise
    return validate(path)


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--apply', action='store_true')
    args = parser.parse_args()
    print(apply() if args.apply else validate())


if __name__ == '__main__':
    main()
