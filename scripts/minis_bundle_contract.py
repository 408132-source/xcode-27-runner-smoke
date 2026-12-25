"""Shared static checks for a built Minis.app. No signing or runtime claims."""
from pathlib import Path
import plistlib
import re

APP_ID = 'com.openminis.app'
APP_GROUP = 'group.com.openminis.app'
# Relative bundle, executable, identifier suffix, minimum iOS, extension point.
TARGETS = {
    '.': ('Minis', '', 0x100000, None),
    'PlugIns/MinisShare.appex': ('MinisShare', '.ShareExtension', 0x100000, 'com.apple.share-services'),
    'PlugIns/MinisFileProvider.appex': ('MinisFileProvider', '.FileProvider', 0x100000, 'com.apple.fileprovider-nonui'),
    'PlugIns/AgentWidgetExtension.appex': ('AgentWidgetExtension', '.AgentWidget', 0x100200, 'com.apple.widgetkit-extension'),
}


def require(condition, message):
    if not condition:
        raise ValueError(message)


def regular(path):
    return not path.is_symlink() and path.is_file() and path.stat().st_size > 0


def read_dict(path):
    require(regular(path), f'missing, empty or linked plist: {path}')
    try:
        value = plistlib.loads(path.read_bytes())
    except Exception as exc:
        raise ValueError(f'invalid plist: {path}') from exc
    require(isinstance(value, dict), f'plist is not a dictionary: {path}')
    return value


def check_source_groups(ios):
    """Check declarations only. Signed entitlements must be checked separately."""
    for name in ('Minis', 'ShareExtension/ShareExtension', 'FileProvider/FileProvider', 'AgentWidget/AgentWidget'):
        groups = read_dict(ios / (name + '.entitlements')).get('com.apple.security.application-groups')
        require(groups == [APP_GROUP], 'wrong source App Group: ' + name)
    return APP_GROUP


def check_share_scheme(info):
    types = info.get('CFBundleURLTypes')
    require(isinstance(types, list), 'missing URL types: Minis')
    schemes = []
    for item in types:
        values = item.get('CFBundleURLSchemes') if isinstance(item, dict) else None
        require(isinstance(values, list) and all(isinstance(v, str) for v in values), 'invalid URL schemes: Minis')
        schemes.extend(values)
    require(schemes.count('minis') == 1, 'missing or ambiguous minis URL scheme')


def check_share_extension(base, extension):
    require(extension.get('NSExtensionMainStoryboard') == 'MainInterface' and
            'NSExtensionPrincipalClass' not in extension, 'wrong share storyboard declaration')
    attrs = extension.get('NSExtensionAttributes')
    rule = attrs.get('NSExtensionActivationRule') if isinstance(attrs, dict) else None
    require(isinstance(rule, dict) and rule.get('NSExtensionActivationSupportsText') is True,
            'invalid share activation rule')
    for kind, count in {'File': 5, 'WebURL': 1, 'Image': 10, 'Movie': 5}.items():
        limit = rule.get('NSExtensionActivationSupports' + kind + 'WithMaxCount')
        require(type(limit) is int and limit == count, 'wrong share limit: ' + kind)
    # The source storyboard is not an iOS runtime resource. Check the compiled
    # directory, not a similarly named file elsewhere in the application.
    for parent in (base, base / 'Base.lproj'):
        compiled = parent / 'MainInterface.storyboardc'
        if parent.is_symlink() or compiled.is_symlink() or not compiled.is_dir():
            continue
        if regular(compiled / 'Info.plist') and any(regular(p) for p in compiled.glob('*.nib')):
            return
    raise ValueError('missing compiled share storyboard')


def validate_app(app: Path) -> dict:
    """Return the same metadata for the unsigned verifier and the static QA manifest."""
    require(app.name == 'Minis.app' and not app.is_symlink() and app.is_dir(), 'expected a real Minis.app directory')
    plugins = app / 'PlugIns'
    require(not plugins.is_symlink() and plugins.is_dir(), 'missing or linked PlugIns directory')
    expected = {Path(path).name for path in TARGETS if path != '.'}
    require({p.name for p in plugins.iterdir()} == expected, 'extension set drift')
    extensions = []
    for path, (exe, suffix, _, point) in TARGETS.items():
        base = app / path
        require(not base.is_symlink() and base.is_dir(), 'missing or linked bundle: ' + exe)
        info = read_dict(base / 'Info.plist')
        require(info.get('CFBundleExecutable') == exe and info.get('CFBundleIdentifier') == APP_ID + suffix,
                'wrong bundle identity: ' + exe)
        require(regular(base / exe) and (base / exe).stat().st_mode & 0o100, 'missing or invalid executable: ' + exe)
        versions = (info.get('CFBundleShortVersionString'), info.get('CFBundleVersion'))
        require(all(isinstance(v, str) and re.fullmatch(r'[0-9]+(?:\.[0-9]+){0,2}', v) for v in versions),
                'invalid bundle version: ' + exe)
        if path == '.':
            app_versions = versions
            check_share_scheme(info)
            continue
        require(versions == app_versions, 'bundle version mismatch: ' + exe)
        ext = info.get('NSExtension')
        require(isinstance(ext, dict) and ext.get('NSExtensionPointIdentifier') == point,
                'wrong extension point: ' + exe)
        if exe == 'MinisShare':
            check_share_extension(base, ext)
        elif exe == 'MinisFileProvider':
            require(ext.get('NSExtensionFileProviderDocumentGroup') == APP_GROUP, 'wrong File Provider group')
            require(ext.get('NSExtensionPrincipalClass') == 'MinisFileProvider.FileProviderExtension',
                    'wrong File Provider principal class')
            require(ext.get('NSExtensionFileProviderSupportsEnumeration') is True, 'File Provider enumeration disabled')
        extensions.append(dict(directory=base.name, bundle_id=APP_ID + suffix, executable=exe, extension_point=point))
    return dict(bundle_id=APP_ID, version=app_versions[0], build=app_versions[1], extensions=extensions)
