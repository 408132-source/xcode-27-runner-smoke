#!/usr/bin/env python3
"""Compile/run exact region_alloc source with safe dummy code memory, no JIT code execution."""
import os,pathlib,subprocess,tempfile
root=pathlib.Path(os.environ.get('MINIS_JIT_CANDIDATE_ROOT','/var/minis/workspace/feature-selfcheck/jit-check/jit-flush-ios-candidate-r1'))
src=(root/'asbestos/guest-arm64/jit.c').read_text()
start=src.index('static uint8_t *region_alloc(size_t bytes) {');brace=src.index('{',start);depth=0;end=None
for i in range(brace,len(src)):
 if src[i]=='{':depth+=1
 elif src[i]=='}':
  depth-=1
  if depth==0:end=i+1;break
assert end is not None
function=src[start:end]
prefix=r'''#include <stdatomic.h>
#include <stdbool.h>
#include <stdint.h>
#include <stddef.h>
#include <stdlib.h>
#include <stdio.h>
#define ISH_JIT_REGION_FLUSH 1
#define REGION_SIZE (120u<<20)
static uint8_t fake_region[128];static uint8_t *region=fake_region;
static _Atomic size_t region_used;static _Atomic bool region_full,flush_wanted;
static void jit_flush_request(void){atomic_store_explicit(&flush_wanted,true,memory_order_release);}
static size_t region_start=16;
'''
post=r'''
int main(void){
 atomic_store(&region_used,32);atomic_store(&region_full,false);atomic_store(&flush_wanted,false);
 uint8_t *p=region_alloc(16);if(p!=region+32||atomic_load(&flush_wanted)||atomic_load(&region_full))return 1;
 atomic_store(&region_used,REGION_SIZE-8);p=region_alloc(32);if(p||!atomic_load(&region_full)||!atomic_load(&flush_wanted))return 2;
 atomic_store(&region_full,false);atomic_store(&flush_wanted,false);region_start=0;atomic_store(&region_used,REGION_SIZE-8);p=region_alloc(32);if(p||!atomic_load(&region_full)||atomic_load(&flush_wanted))return 3;
 puts("PASS exact region_alloc source: normal, pending flush on full, no flush before stubs");return 0;
}
'''
with tempfile.TemporaryDirectory(prefix='jit-region-alloc-') as td:
 c=pathlib.Path(td)/'test.c';x=pathlib.Path(td)/'test';c.write_text(prefix+function+post)
 subprocess.run(['/usr/bin/gcc','-std=gnu11','-Wall','-Wextra','-Werror',str(c),'-o',str(x)],check=True,timeout=30)
 subprocess.run([str(x)],check=True,timeout=10)
print({'extracted_source':'exact region_alloc function','exec_mapping':False,'network':0,'device':0})
