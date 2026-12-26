"""Create a TrollStore trial IPA from the statically verified unsigned RC3 app archive."""
from __future__ import annotations

import argparse
import hashlib
import json
import os
import shutil
import stat
import tempfile
import zipfile
from pathlib import Path, PurePosixPath

SOURCE = 'Minis-release-aot-unsigned.zip'
OUTPUT = 'Minis-1.16-RC3-TrollStore-unsigned.ipa'
TARGETS = {
    '.': 'Minis',
    'PlugIns/MinisShare.appex': 'MinisShare',
    'PlugIns/MinisFileProvider.appex': 'MinisFileProvider',
    'PlugIns/AgentWidgetExtension.appex': 'AgentWidgetExtension',
}
PREFIX = 'Payload/Minis.app/'


def require(ok, message):
    if not ok:
        raise ValueError(message)


def digest(path):
    h = hashlib.sha256()
    with path.open('rb') as stream:
        for chunk in iter(lambda: stream.read(1024 * 1024), b''):
            h.update(chunk)
    return h.hexdigest()


def validate(evidence: Path):
    require(not evidence.is_symlink() and evidence.is_dir(), 'invalid evidence directory')
    metadata_path = evidence / 'app.json'
    source = evidence / SOURCE
    require(not metadata_path.is_symlink() and metadata_path.is_file(), 'missing app receipt')
    require(not source.is_symlink() and source.is_file(), 'missing verified app archive')
    report = json.loads(metadata_path.read_text())
    require(report.get('mode') == 'release-aot', 'wrong build mode')
    require(report.get('status') == 'UNSIGNED_STATIC_ONLY', 'missing static-only validation receipt')
    require(report.get('configuration') == 'Release' and report.get('buildtype') == 'release', 'wrong build configuration')
    require(report.get('jit_emit') is False, 'runtime JIT must remain disabled')
    require(report.get('signing_allowed') is False, 'expected an unsigned TrollStore candidate')
    require(report.get('device_runtime') == 'NOT_RUN', 'unexpected runtime status')
    expected = set(TARGETS.values())
    require(set(report.get('targets', {})) == expected, 'missing or unexpected app target receipt')
    archive = report.get('archive')
    require(isinstance(archive, dict), 'missing app archive receipt')
    require(source.stat().st_size == archive.get('bytes') and digest(source) == archive.get('sha256'), 'app archive receipt mismatch')
    require(type(archive.get('count')) is int, 'invalid app archive entry count')
    required = {PREFIX + 'Info.plist', PREFIX + 'Minis'}
    for bundle, executable in TARGETS.items():
        base = PREFIX if bundle == '.' else PREFIX + bundle + '/'
        required.add(base + 'Info.plist')
        required.add(base + executable)
    with zipfile.ZipFile(source, 'r') as zf:
        infos = zf.infolist()
        names = [item.filename for item in infos]
        require(names and len(names) == len(set(names)), 'empty or duplicate IPA entries')
        require(len(names) == archive['count'], 'IPA entry count mismatch')
        for item in infos:
            name = item.filename
            require(name == PurePosixPath(name).as_posix(), 'non-canonical IPA path')
            parts = PurePosixPath(name).parts
            require(name.startswith(PREFIX) and '\\' not in name and not name.startswith('/'), 'unexpected IPA path')
            require(parts and all(p not in ('', '.', '..') for p in parts), 'unsafe IPA path')
            require(not item.is_dir(), 'unexpected directory entry')
            mode = item.external_attr >> 16
            require(not stat.S_ISLNK(mode), 'symlink is forbidden in IPA')
            kind = stat.S_IFMT(mode)
            require(kind in (0, stat.S_IFREG), 'non-regular IPA entry')
        require(required <= set(names), 'missing main app or extension payload')
        bad = zf.testzip()
        require(bad is None, 'IPA CRC failed: ' + str(bad))
    return report, source, metadata_path


def package(evidence: Path, commit: str):
    require(len(commit) == 40 and all(c in '0123456789abcdef' for c in commit), 'invalid source commit')
    report, source, metadata = validate(evidence)
    require(report.get('revision') == commit, 'source revision mismatch')
    output = evidence / OUTPUT
    receipt = evidence / 'trollstore.json'
    require(not output.exists() and not output.is_symlink(), 'IPA output already exists')
    require(not receipt.exists() and not receipt.is_symlink(), 'IPA receipt already exists')
    fd, temporary_name = tempfile.mkstemp(prefix='.ipa-', dir=evidence)
    os.close(fd)
    temp = Path(temporary_name)
    created_output = False
    try:
        shutil.copyfile(source, temp)
        require(temp.stat().st_size == source.stat().st_size and digest(temp) == digest(source), 'IPA copy mismatch')
        os.link(temp, output)
        created_output = True
        temp.unlink()
    except BaseException:
        try:
            temp.unlink()
        except FileNotFoundError:
            pass
        if created_output:
            output.unlink(missing_ok=True)
        raise
    result = {
        'format': 'unsigned-ipa-for-trollstore-validation',
        'source_commit': commit,
        'mode': report['mode'],
        'configuration': report['configuration'],
        'jit_emit': report['jit_emit'],
        'signing_allowed': False,
        'device_runtime': 'NOT_RUN',
        'trollstore_install': 'NOT_RUN',
        'app_archive_sha256': report['archive']['sha256'],
        'ipa_sha256': digest(output),
        'ipa_bytes': output.stat().st_size,
        'ipa_entries': report['archive']['count'],
        'note': 'No Apple signature; installation and extension/entitlement behavior require device validation.',
    }
    fd, receipt_name = tempfile.mkstemp(prefix='.receipt-', dir=evidence)
    os.close(fd)
    receipt_tmp = Path(receipt_name)
    created_receipt = False
    try:
        receipt_tmp.write_text(json.dumps(result, sort_keys=True, indent=2) + '\n')
        os.link(receipt_tmp, receipt)
        created_receipt = True
        receipt_tmp.unlink()
    except BaseException:
        try:
            receipt_tmp.unlink()
        except FileNotFoundError:
            pass
        if created_receipt:
            receipt.unlink(missing_ok=True)
        output.unlink(missing_ok=True)
        raise
    return output


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--evidence', required=True, type=Path)
    parser.add_argument('--commit', required=True)
    args = parser.parse_args()
    output = package(args.evidence, args.commit)
    receipt = json.loads((args.evidence / 'trollstore.json').read_text())
    print('PASS unsigned TrollStore IPA candidate:', output.name, receipt['ipa_bytes'], receipt['ipa_sha256'])


if __name__ == '__main__':
    main()
