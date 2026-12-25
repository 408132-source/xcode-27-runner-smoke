import hashlib, io, json, os, plistlib, subprocess, tarfile, tempfile
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
PACK = ROOT / 'scripts/package_minis_rootless_deb.py'
PACKAGE = 'com.openminis.minis'
DOC = './usr/share/doc/com.openminis.minis/BUILD-MANIFEST.json'
APP = './Applications/Minis.app'
QA = 'UNSIGNED_STATIC_QA_ONLY'

def plist(path, value):
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_bytes(plistlib.dumps(value))

def run(*args):
    return subprocess.run(['python3', '-B', str(PACK), *args], text=True, capture_output=True,
                          env={**os.environ, 'SOURCE_DATE_EPOCH': '1700000000'})

def success(*args):
    result = run(*args)
    assert result.returncode == 0, result.stderr + result.stdout
    return json.loads(result.stdout)

def blocked(reason, *args):
    result = run(*args)
    assert result.returncode != 0 and reason in result.stderr, result.stderr + result.stdout
    assert not result.stdout and not list(base.glob('minis-deb-*'))

def archive(out, kind):
    raw = subprocess.check_output(['dpkg-deb', '--' + kind + '-tarfile', out])
    return tarfile.open(fileobj=io.BytesIO(raw))

def inspect_qa(out, report):
    blob = out.read_bytes()
    assert b'control.tar.xz' in blob and b'data.tar.xz' in blob
    assert report['sha256'] == hashlib.sha256(blob).hexdigest()
    assert report['bytes'] == report['deb_bytes'] == len(blob)
    package = PACKAGE + '.static-qa'
    with archive(out, 'ctrl') as control:
        text = control.extractfile('./control').read().decode()
        assert f'Package: {package}\n' in text and 'Architecture: iphoneos-arm64e\n' in text
        assert QA in text
        assert set(control.getnames()) == {'.', './control', './preinst'}
        pre = control.extractfile('./preinst').read()
        assert pre.startswith(b'#!/bin/sh\n') and pre.endswith(b'\nexit 1\n') and b'uicache' not in pre
        assert control.getmember('./preinst').mode == 0o755
    with archive(out, 'fsys') as data:
        files = [m for m in data if m.isfile()]
        assert len(data.getnames()) == len(set(data.getnames()))
        assert all(m.isfile() or m.isdir() for m in data)
        assert all(m.name.startswith(APP + '/') or m.name == DOC for m in files)
        raw = data.extractfile(DOC).read()
        manifest = json.loads(raw)
        assert manifest['package'] == report['package'] == package
        assert manifest['signature_verified'] is False and manifest['device_install_allowed'] is False
        assert manifest['status'] == report['status'] == QA
        assert manifest['device_runtime'] == 'NOT_RUN'
        assert manifest['helper'] == 'NOT_INCLUDED' and manifest['root_access'] == 'NOT_GRANTED'
        assert manifest['install_root'] == '/Applications/Minis.app'
        installed = sum((m.size + 1023) // 1024 if m.isfile() else 1 for m in data)
        assert report['installed_size_kib'] == installed and f'Installed-Size: {installed}\n' in text
        assert report['payload_bytes'] == sum(m.size for m in files)
        assert report['manifest_bytes'] == len(raw)
        assert report['app_bytes'] == report['payload_bytes'] - len(raw) == sum(report['app_breakdown_bytes'].values())
        assert report['app_breakdown_bytes']['Frameworks'] == 4097
        assert report['largest_app_files'][0] == {'path': 'Frameworks/demo', 'bytes': 4097}
        assert len(manifest['files']) == len(files) - 1
        for item in manifest['files']:
            entry = data.getmember(APP + '/' + item['path'])
            assert entry.mode == item['mode'] and entry.size == item['bytes']
            assert hashlib.sha256(data.extractfile(entry).read()).hexdigest() == item['sha256']
        tree = {k: manifest[k] for k in ('app_tree_hash_version', 'files', 'directories')}
        encoded = json.dumps(tree, sort_keys=True, separators=(',', ':')).encode('ascii')
        assert manifest['app_tree_sha256'] == digest['app_tree_sha256'] == hashlib.sha256(encoded).hexdigest()
        assert report['app_tree_sha256'] == digest['app_tree_sha256']

with tempfile.TemporaryDirectory(prefix='minis-deb-test-') as td:
    base=Path(td); app=base/'Minis.app'; app.mkdir()
    versions = {'CFBundleShortVersionString': '1.16', 'CFBundleVersion': '1'}
    plist(app/'Info.plist', {**versions, 'CFBundleIdentifier': 'com.openminis.app', 'CFBundleExecutable': 'Minis',
                             'CFBundleURLTypes': [{'CFBundleURLSchemes': ['minis']}]})
    (app/'Minis').write_bytes(b'fake')
    for directory,exe,bid,point in [
        ('MinisShare.appex','MinisShare','com.openminis.app.ShareExtension','com.apple.share-services'),
        ('MinisFileProvider.appex','MinisFileProvider','com.openminis.app.FileProvider','com.apple.fileprovider-nonui'),
        ('AgentWidgetExtension.appex','AgentWidgetExtension','com.openminis.app.AgentWidget','com.apple.widgetkit-extension')]:
        folder=app/'PlugIns'/directory
        source = {'MinisShare': 'ShareExtension', 'MinisFileProvider': 'FileProvider',
                  'AgentWidgetExtension': 'AgentWidget'}[exe]
        ext = plistlib.loads((ROOT/'src/ios'/source/'Info.plist').read_bytes())['NSExtension']
        assert ext['NSExtensionPointIdentifier'] == point
        if exe == 'MinisFileProvider':
            ext['NSExtensionPrincipalClass'] = ext['NSExtensionPrincipalClass'].replace('$(PRODUCT_MODULE_NAME)', exe)
        if exe == 'MinisShare':
            # Layout fixture only, not an ibtool build.
            storyboard = folder/'Base.lproj/MainInterface.storyboardc'
            plist(storyboard/'Info.plist', {'fixture': True})
            (storyboard/'View.nib').write_bytes(b'fixture only')
        plist(folder/'Info.plist', {**versions, 'CFBundleIdentifier':bid, 'CFBundleExecutable':exe,
                                    'NSExtension':ext})
        (folder/exe).write_bytes(b'fake-'+exe.encode())
        (folder/exe).chmod(0o755)
    (app/'Minis').chmod(0o755)
    (app/'Frameworks').mkdir()
    asset = app/'Frameworks/demo'
    asset.write_bytes(b'x' * 4097)
    asset.chmod(0o644)
    (app/'空目录').mkdir()
    (app/'empty').touch()
    out, qa, receipt = base/'test.deb', base/'qa.deb', base/'receipt.json'
    release = ('--app', app, '--output', out, '--receipt', receipt)
    unsigned = ('--app', app, '--output', qa, '--unsigned-qa')
    blocked('formal combined DEB is disabled', '--app', app, '--output', out)
    blocked('not allowed', *unsigned, '--receipt', receipt)
    assert not out.exists() and not qa.exists()
    digest = success('--app', app, '--print-app-digest')
    assert set(digest) == {'app_tree_sha256', 'app_tree_hash_version'}
    assert digest['app_tree_hash_version'] == 'minis-app-tree-v2'
    report = success(*unsigned)
    inspect_qa(qa, report)

    # A matching tree digest and affirmative receipt flags still cannot enable release.
    receipt.write_text(json.dumps({**digest, 'status': 'VERIFIED', 'signature_verified': True,
                                   'device_install_allowed': True}))
    blocked('formal combined DEB is disabled', *release)
    blocked('formal combined DEB is disabled', '--app', app, '--output', base/'new-output'/'formal.deb',
            '--receipt', receipt)
    assert not out.exists() and not (base/'new-output').exists()
    blocked('overwrite', *unsigned)
    qa.unlink()

    def changed_tree():
        actual = success('--app', app, '--print-app-digest')
        assert actual['app_tree_sha256'] != digest['app_tree_sha256']

    asset.rename(asset.with_name('moved'))
    changed_tree()
    asset.with_name('moved').rename(asset)
    asset.chmod(0o755)
    changed_tree()
    asset.chmod(0o644)
    asset.write_bytes(b'y' * 4097)
    changed_tree()
    asset.write_bytes(b'x' * 4097)
    (app/'link').symlink_to(asset)
    blocked('symlink', *unsigned)
    blocked('symlink', '--app', app, '--print-app-digest')
    (app/'link').unlink()
    alias = base/'alias'
    alias.symlink_to(app, target_is_directory=True)
    blocked('symlink', '--app', alias, '--unsigned-qa', '--output', out)
    blocked('symlink', '--app', app, '--unsigned-qa', '--output', alias/'inside.deb')
    blocked('outside', '--app', app, '--unsigned-qa', '--output', app/'sub/inside.deb')
    assert not (app/'sub').exists() and not (app/'inside.deb').exists()
    assert success('--app', app, '--print-app-digest') == digest
    blocked('must be positive', *unsigned, '--max-deb-bytes', '0')
    blocked('exceeds', *unsigned, '--max-deb-bytes', '1')
    limit = report['deb_bytes']
    blocked('exceeds', *unsigned, '--max-deb-bytes', str(limit - 1))
    assert not qa.exists() and not out.exists()
    exact = success(*unsigned, '--max-deb-bytes', str(limit))
    assert exact['max_deb_bytes'] == exact['deb_bytes'] == limit
    inspect_qa(qa, exact)
    print('PASS static rootless DEB: formal release blocked, QA preinst only, staged digest, xz, single payload, sizes, budget')
