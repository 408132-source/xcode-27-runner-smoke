#!/usr/bin/env python3
"""Verify the exact pinned iSH submodule patch after the workflow applies it."""
from pathlib import Path
import hashlib
import subprocess

ROOT=Path.cwd()
ISH=ROOT/'deps/ish'
PATCH=ROOT.parent/'ios-jit-flush-candidate-r4.patch'
EXPECTED_SHA='7f0511fbc5839c52d03000509fbf6a065bed643b4764fc13e24f6c1c0c668419'
EXPECTED_COMMIT='8a61cd5d3a6e226d6a56cfd556123b8658225f69'
EXPECTED_PATHS={
 'asbestos/asbestos.c','asbestos/asbestos.h',
 'asbestos/guest-arm64/jit.c','asbestos/guest-arm64/jit.h','util/macopt.h'}

def require(ok,msg):
 if not ok: raise SystemExit(msg)
require(hashlib.sha256(PATCH.read_bytes()).hexdigest()==EXPECTED_SHA,'JIT patch SHA mismatch')
head=subprocess.check_output(['git','rev-parse','HEAD'],cwd=ISH,text=True).strip()
require(head==EXPECTED_COMMIT,'iSH submodule base mismatch: '+head)
changed=set(subprocess.check_output(['git','diff','--cached','--name-only'],cwd=ISH,text=True).splitlines())
require(changed==EXPECTED_PATHS,'unexpected iSH patch path set: '+repr(sorted(changed)))
subprocess.run(['git','diff','--cached','--check'],cwd=ISH,check=True)
ac=(ISH/'asbestos/asbestos.c').read_text(); ah=(ISH/'asbestos/asbestos.h').read_text()
jc=(ISH/'asbestos/guest-arm64/jit.c').read_text(); jh=(ISH/'asbestos/guest-arm64/jit.h').read_text(); gate=(ISH/'util/macopt.h').read_text()
for s in ('static void world_enter(struct asbestos *asbestos)','pthread_cond_wait(&world_cond, &world_lock)','list_add(&all_asbestos, &asbestos->all_link)','if (asbestos->flush_registered)'):
 require(s in ac,'missing world/lazy registration contract: '+s)
require('pthread_setcanceltype(PTHREAD_CANCEL_DEFERRED' in ac and 'pthread_testcancel();' in ac,'missing cancellation handling')
require('bool flush_registered' in ah,'missing address-space registration flag')
require('void jit_region_reset(void)' in jc and 'jit_flush_request();' in jc,'missing region reset/request hooks')
require('jit_flush_pending' not in jc,'stale cross-atomic helper remains')
require('cm_nmods = 0' not in jc and 'cm_nsegs = 0' in jc,'module identity/diagnostic reset contract mismatch')
require('TARGET_OS_IPHONE' in gate and '!defined(ISH_JIT_NO_EMIT)' in gate,'feature gate is not iOS dynamic-JIT scoped')
for bad in (b'/var/minis',b'/var/mobile',b'BEGIN PRIVATE KEY'):
 require(bad not in PATCH.read_bytes(),'unexpected private path or credential marker in patch')
print('PASS pinned iSH R4 patch SHA/path/source contracts')
