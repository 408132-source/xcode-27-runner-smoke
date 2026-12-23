#!/usr/bin/env python3
"""Offline compile-time gate and structural checks for iOS-only JIT flush candidate."""
import os,pathlib,subprocess,tempfile
ROOT=pathlib.Path(os.environ.get('MINIS_JIT_CANDIDATE_ROOT','/var/minis/workspace/feature-selfcheck/jit-check/jit-flush-ios-candidate-r1'))
with tempfile.TemporaryDirectory(prefix='jit-flush-gate-') as td:
 d=pathlib.Path(td);(d/'TargetConditionals.h').write_text('#ifdef TARGET_OS_IPHONE\n#undef TARGET_OS_IPHONE\n#endif\n#if defined(TEST_TARGET_OS_IPHONE)\n#define TARGET_OS_IPHONE TEST_TARGET_OS_IPHONE\n#else\n#define TARGET_OS_IPHONE 1\n#endif\n')
 source=(ROOT/'util/macopt.h').read_text(); old='#include <TargetConditionals.h>'; assert source.count(old)==1; (d/'macopt.h').write_text(source.replace(old,'#include "TargetConditionals.h"'))
 (d/'gate.c').write_text('#include "macopt.h"\n#if EXPECT && !ISH_JIT_REGION_FLUSH\n#error missing iOS flush gate\n#endif\n#if !EXPECT && ISH_JIT_REGION_FLUSH\n#error flush gate leaked to an unsupported build\n#endif\nint main(void){return 0;}\n')
 flags=['gcc','-std=c11','-Wall','-Wextra','-Werror','-nostdinc','-I',str(d),str(d/'gate.c'),'-o',str(d/'gate')]
 cases=[('iOS JIT emission with conflicting host preset', ['-D__APPLE__','-DGUEST_ARM64','-DISH_JIT','-DTARGET_OS_IPHONE=0','-DTEST_TARGET_OS_IPHONE=1','-DEXPECT=1']),('iOS AOT-only',['-D__APPLE__','-DGUEST_ARM64','-DISH_JIT','-DISH_JIT_NO_EMIT','-DTEST_TARGET_OS_IPHONE=1','-DEXPECT=0']),('macOS retains existing optimizer',['-D__APPLE__','-DGUEST_ARM64','-DISH_JIT','-DTEST_TARGET_OS_IPHONE=0','-DEXPECT=0']),('non-Apple host remains disabled',['-D__APPLE__','-U__APPLE__','-DGUEST_ARM64','-DISH_JIT','-DEXPECT=0'])]
 for name,extra in cases:subprocess.run(flags+extra,check=True,timeout=20)
text=(ROOT/'asbestos/guest-arm64/jit.c').read_text();asb=(ROOT/'asbestos/asbestos.c').read_text();hdr=(ROOT/'asbestos/asbestos.h').read_text()
assert 'jit_flush_request();' in text and 'jit_flush_pending' not in text
assert 'region_start = atomic_load_explicit(&region_used, memory_order_acquire)' in text
assert 'atomic_store_explicit(&region_used, region_start, memory_order_release)' in text
assert 'flush_wanted = false' not in text
assert 'world_lock = PTHREAD_MUTEX_INITIALIZER' in asb and 'pthread_cond_t world_cond' in asb
assert 'while (flush_wanted) pthread_cond_wait(&world_cond, &world_lock)' in asb
runfn=asb[asb.index('int cpu_run_to_interrupt'):asb.index('void cpu_poke')]
assert runfn.index('world_enter(asbestos);') < runfn.index('__atomic_add_fetch(&asbestos->active_threads')
assert runfn.index('__atomic_sub_fetch(&asbestos->active_threads') < runfn.index('world_leave();')
assert 'asbestos->invalidate_gen++' in asb and 'jit_asbestos_free(asbestos)' in asb
assert 'world_enter(asbestos);' in runfn
assert 'world_enter();' not in asb[asb.index('struct asbestos *asbestos_new'):asb.index('void asbestos_free')]
enterfn=asb[asb.index('static void world_enter'):asb.index('void jit_flush_request')]
assert enterfn.count('list_add(&all_asbestos, &asbestos->all_link)') == 2
assert enterfn.count('if (!asbestos->flush_registered)') == 2
assert enterfn.index('world_users++') < enterfn.rfind('list_add(&all_asbestos, &asbestos->all_link)')
assert 'jit_region_reset();' in asb and 'flush_wanted = false;' in asb and 'pthread_cond_broadcast(&world_cond)' in asb
assert 'void jit_flush_request(void)' in asb and 'pthread_mutex_lock(&world_lock)' in asb
restorefn=asb[asb.index('static void world_restore_cancel'):asb.index('static void world_enter')]
assert restorefn.index('pthread_setcanceltype(old_type') < restorefn.index('pthread_setcancelstate(old_state') < restorefn.index('pthread_testcancel()')
enterfn=asb[asb.index('static void world_enter'):asb.index('void jit_flush_request')]
assert enterfn.index('pthread_setcancelstate(PTHREAD_CANCEL_DISABLE') < enterfn.index('pthread_setcanceltype(PTHREAD_CANCEL_DEFERRED') < enterfn.index('pthread_mutex_lock(&world_lock)')
leavefn=asb[asb.index('static void world_leave'):asb.index('struct asbestos *asbestos_new')]
assert leavefn.count('world_restore_cancel();') == 4
for pos in [i for i in range(len(leavefn)) if leavefn.startswith('world_restore_cancel();',i)]:
 assert leavefn.rfind('pthread_mutex_unlock(&world_lock)',0,pos) >= 0
assert 'world_enter(asbestos);' in runfn
publishfn=asb[asb.index('struct asbestos *asbestos_new'):asb.index('void asbestos_free')]
assert 'list_add(&all_asbestos' not in publishfn and 'pthread_cleanup_push' not in publishfn
assert 'world_enter(asbestos);' in runfn
free_fn=asb[asb.index('void asbestos_free'):asb.index('static inline struct list *blocks_list')]
assert 'pthread_setcancelstate(PTHREAD_CANCEL_DISABLE, &free_cancel_state)' in free_fn
assert free_fn.index('free(asbestos);') < free_fn.index('pthread_mutex_unlock(&all_asbestos_lock);')
assert free_fn.index('pthread_mutex_unlock(&all_asbestos_lock);') < free_fn.index('pthread_setcancelstate(free_cancel_state, NULL)') < free_fn.index('pthread_testcancel();')
assert 'for (unsigned i = 0; reg_table && i < REG_BUCKETS; i++)' in text and 'nloopmaps = 0;' in text
assert 'jit_clear_cm_diag();' in text and 'static void jit_clear_cm_diag(void)' in text
init=text[text.index('static void jit_init(void)'):]
assert init.index('make_stubs();') < init.index('region_start = atomic_load_explicit(&region_used, memory_order_acquire)')
assert '#define ISH_OPT 1' not in (ROOT/'util/macopt.h').read_text()
print('PASS 4 compile-time feature gates; PASS 23 source safety contracts; no iOS full build/runtime was run')
