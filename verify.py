from pathlib import Path
import hashlib
import re
import subprocess


def require(ok, why):
    if not ok:
        raise RuntimeError(why)


root = Path("upstream")
changes = subprocess.check_output(
    ["git", "diff", "--cached", "--name-only"], cwd=root, text=True
).splitlines()
expected = {
    "deps/build_ish.sh",
    "src/ios/Agent/Chat/AIChatViewModel+ToolDefinitions.swift",
    "src/ios/Views/Chat/AIChatView/Floating/FloatingWindowChrome.swift",
    "src/ios/Views/Chat/AIChatView/Toolbar/ChatToolbarHost.swift",
    "src/ios/Views/ContentView/Support/FoldAvoidance.swift",
    "src/ios/Views/ContentView/Support/ToolbarVisibilityPriority.swift",
    "src/ios/Views/ContentView/Support/VerticalBarProbe.swift",
    "src/ios/Views/Settings/ToolsSettingsView.swift",
    "src/ios/default_mount/usr/local/bin/minis-ccache",
    "src/ios/default_mount/usr/local/bin/minis-device",
    "src/ios/default_mount/usr/local/bin/minis-engineer",
    "src/ios/default_mount/usr/local/bin/minis-engineering-mcp",
    "src/ios/default_mount/usr/local/bin/minis-features",
    "src/ios/default_mount/usr/local/bin/minis-migration",
    "src/ios/default_mount/usr/local/bin/minis-project",
}
import json

# Check the same source bytes, index and worktree, not the legacy tool-only patch.
here = Path(__file__).resolve().parent
manifest_bytes = (here / 'share-final-source-manifest.json').read_bytes()
require(hashlib.sha256(manifest_bytes).hexdigest() ==
        'aa420e34cc295ec07fc11bc26e2d38d580869001773cd0038169b47fc8d7fabe', 'source manifest drift')
manifest = json.loads(manifest_bytes)
allowed = {entry['path'] for entry in manifest['files']}
require(len(allowed) == len(manifest['files']) == manifest['combined_paths'] == 98
        and expected <= allowed and set(changes) == allowed, 'unexpected public patch scope')
require(subprocess.check_output(['git', 'rev-parse', 'HEAD'], cwd=root, text=True).strip()
        == manifest['base_commit'], 'wrong upstream revision')
require(subprocess.check_output(['git', 'write-tree'], cwd=root, text=True).strip()
        == manifest['candidate_tree'], 'wrong candidate tree')
subprocess.run(['git', 'diff', '--cached', '--check'], check=True, cwd=root)
subprocess.run(['git', 'diff', '--quiet', '--no-ext-diff', '--'], check=True, cwd=root)
require(not subprocess.check_output(['git', 'ls-files', '--others', '-z'], cwd=root),
        'unexpected untracked file before build')

patch = (here / 'share-route-r1-combined.patch').read_bytes()
require(hashlib.sha256(patch).hexdigest() == manifest['combined_patch_sha256'], 'patch drift')
# Exactly the reviewed guest workspace/mount literals and the test asserting
# absence of keychain calls. Any new/changed occurrence needs a fresh review.
reviewed = [line for line in patch.split(b'\n')
            if b'ProviderKeychainHelper' in line or b'/var/minis' in line]
require(len(reviewed) == 15 and hashlib.sha256(b'\n'.join(reviewed)).hexdigest() ==
        '86bc578a3ad9211388c6e48ff3fd295af162a141d1d356ded0fabc97346149f7',
        'unreviewed path or keychain reference')
for forbidden in (
    b"SecItemAdd(", b"SecItemDelete(", b"SecItemCopyMatching(", b"SecItemUpdate(",
    b"saveAPIKey(", b"/var/mobile", b"/private/var/", b"/Users/", b"BEGIN PRIVATE KEY",
):
    require(forbidden not in patch, "forbidden content in public patch: " + forbidden.decode())
require(not re.search(rb'-----BEGIN [^\r\n]*PRIVATE KEY|github_pat_|gh[pousr]_[A-Za-z0-9]{20,}|sk-[A-Za-z0-9_-]{20,}', patch),
        'possible secret in public patch')

settings = (root / "src/ios/Views/Settings/ToolsSettingsView.swift").read_text()
for key in (
    "engineering.diagnostics.enabled",
    "engineering.build.enabled",
    "engineering.cache.enabled",
    "engineering.migration.enabled",
    "engineering.mcp.enabled",
    "engineering.device.enabled",
):
    require('@AppStorage("' + key + '")' in settings, "missing persistent switch " + key)
require("stateVerified" in settings and ".disabled(busy || !stateVerified)" in settings,
        "switches are not fail-closed before verification")

expected_hashes = {
    "minis-engineer": "c09cc450c125bc8ce0dd524b55cf2fa0348b3cdd0ed7c4f36ee494f48415f541",
    "minis-project": "5ffc9a2b13a57dbe25a74026e215f24b3c3e672fbbc406a4981c57c01b254eee",
    "minis-migration": "d1ed3ededcb8db20b173d6e312e323a716131521aaa362a7c3c099429e4b3e8d",
}
for name, expected_hash in expected_hashes.items():
    path = root / "src/ios/default_mount/usr/local/bin" / name
    require(path.is_file() and hashlib.sha256(path.read_bytes()).hexdigest() == expected_hash,
            "tool fingerprint mismatch: " + name)

for name in (
    "minis-ccache",
    "minis-device",
    "minis-engineer",
    "minis-engineering-mcp",
    "minis-features",
    "minis-migration",
    "minis-project",
):
    path = root / "src/ios/default_mount/usr/local/bin" / name
    text = path.read_bytes()
    require(b"/var/minis" not in text and b"/var/mobile" not in text,
            "private path in newly bundled helper: " + path.name)

device_tool=(root/'src/ios/default_mount/usr/local/bin/minis-device').read_text()
for token in ('MINIS_DEVICE_IDENTITY_FILE','MINIS_DEVICE_KNOWN_HOSTS','StrictHostKeyChecking=yes','PasswordAuthentication=no'):
    require(token in device_tool,'missing strict configurable device SSH contract: '+token)
mcp_tool=(root/'src/ios/default_mount/usr/local/bin/minis-engineering-mcp').read_text()
for token in ('def request_id(q):','-32602','-32700','Internal error'):
    require(token in mcp_tool,'missing JSON-RPC error contract: '+token)
workflow_path=Path(__file__).resolve().with_name('minis-ios.yml')
if not workflow_path.exists():workflow_path=Path(__file__).resolve().parent/'.github'/'workflows'/'minis-ios.yml'
workflow=workflow_path.read_text()
require("MINIS_JIT_EMIT: 'true'" in workflow,'CI is not explicitly configured for emitted JIT code')
require('8a61cd5d3a6e226d6a56cfd556123b8658225f69' in workflow,'iSH submodule is not pinned')
print('Verified public scope:', len(changes), 'paths; strict SSH, JSON-RPC, and JIT build contracts PASS')
