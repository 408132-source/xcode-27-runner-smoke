#!/usr/bin/env python3
"""Offline tests for explicit SSH material handling; never runs SSH."""
import os
import runpy
import stat
import tempfile
from pathlib import Path

HERE=Path(__file__).resolve().parent
UP=HERE/'upstream'
if not UP.exists():UP=HERE.parent/'public-build-validation'/'upstream'
SCRIPT=UP/'src/ios/default_mount/usr/local/bin/minis-device'
module = runpy.run_path(str(SCRIPT), run_name='minis_device_test')
choose = module['_ssh_materials']
command = module['_ssh_command']

def must_reject(env, label):
    try:
        choose(env)
    except (ValueError, OSError):
        return
    raise AssertionError('unsafe configuration accepted: ' + label)

key, hosts, user = choose({})
assert (key, hosts, user) == ('/root/.ssh/minis_device', '/root/.ssh/known_hosts', 'mobile')
print('PASS legacy default remains unchanged')

with tempfile.TemporaryDirectory(prefix='minis-ssh-config-') as td:
    root = Path(td).resolve()
    root.chmod(0o700)
    keyp = root / 'identity'
    hostp = root / 'known_hosts'
    keyp.write_text('fixture-only-not-a-real-key')
    hostp.write_text('[127.0.0.1]:2222 ssh-ed25519 AAAAfixture')
    keyp.chmod(0o600); hostp.chmod(0o600)
    env = {'MINIS_DEVICE_IDENTITY_FILE':str(keyp),
           'MINIS_DEVICE_KNOWN_HOSTS':str(hostp), 'MINIS_DEVICE_SSH_USER':'root'}
    assert choose(env) == (str(keyp), str(hostp), 'root')
    argv = command(env)
    assert argv[-1] == 'root@127.0.0.1'
    assert '-o' in argv and 'StrictHostKeyChecking=yes' in argv
    assert 'PasswordAuthentication=no' in argv and 'IdentityAgent=none' in argv
    print('PASS explicit strict identity selection (no SSH invoked)')
    must_reject({'MINIS_DEVICE_IDENTITY_FILE':str(keyp)}, 'partial config')
    must_reject({**env,'MINIS_DEVICE_SSH_USER':'root;touch'}, 'shell metacharacter username')
    keyp.chmod(0o644)
    must_reject(env, 'group/world-readable private key')
    keyp.chmod(0o600)
    link = root / 'identity-link'
    link.symlink_to(keyp)
    must_reject({**env,'MINIS_DEVICE_IDENTITY_FILE':str(link)}, 'symlink identity')
    print('PASS incomplete, unsafe-mode, symlink, and invalid-user rejection')

with tempfile.TemporaryDirectory(prefix='minis-ssh-insecure-') as td:
    root = Path(td); root.chmod(0o755)
    keyp=root/'identity'; hostp=root/'known_hosts'
    keyp.write_text('fixture'); hostp.write_text('fixture')
    keyp.chmod(0o600); hostp.chmod(0o600)
    must_reject({'MINIS_DEVICE_IDENTITY_FILE':str(keyp),
                 'MINIS_DEVICE_KNOWN_HOSTS':str(hostp)}, 'permissive parent directory')
print('PASS SSH material safety tests; network/device operations: 0')
