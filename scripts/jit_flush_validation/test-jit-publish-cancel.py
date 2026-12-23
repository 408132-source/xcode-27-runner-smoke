#!/usr/bin/env python3
"""Verify lazy address-space registration avoids a cancel-before-return publication gap."""
import os,pathlib,subprocess,sys
root=pathlib.Path(os.environ.get('MINIS_JIT_CANDIDATE_ROOT','/var/minis/workspace/feature-selfcheck/jit-check/jit-flush-ios-candidate-r1'))
p=root/'asbestos/asbestos.c'
s=p.read_text()
a=s.index('struct asbestos *asbestos_new(');b=s.index('void asbestos_free(',a);new=s[a:b]
a=s.index('static void world_enter(');b=s.index('void jit_flush_request(',a);enter=s[a:b]
assert 'list_add(&all_asbestos' not in new
assert 'pthread_testcancel' not in new
outer=enter[enter.index('world_users++'):]
assert 'list_add(&all_asbestos, &asbestos->all_link)' in enter[:enter.index('world_users++')]
assert outer.index('world_users++') < outer.index('list_add(&all_asbestos, &asbestos->all_link)')
assert 'if (!asbestos->flush_registered)' in enter
subprocess.run([sys.executable,str(pathlib.Path(__file__).resolve().with_name('test-jit-world-barrier.py'))],check=True,timeout=120)
print('PASS address spaces publish lazily after entering the counted world')
