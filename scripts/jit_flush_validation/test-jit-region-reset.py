#!/usr/bin/env python3
"""Compile/run the exact reset function against synthetic registry tables only."""
import os,pathlib,subprocess,tempfile
root=pathlib.Path(os.environ.get('MINIS_JIT_CANDIDATE_ROOT','/var/minis/workspace/feature-selfcheck/jit-check/jit-flush-ios-candidate-r1'))
src=(root/'asbestos/guest-arm64/jit.c').read_text()
start=src.index('void jit_region_reset(void) {');brace=src.index('{',start);depth=0;end=None
for i in range(brace,len(src)):
    if src[i]=='{':depth+=1
    elif src[i]=='}':
        depth-=1
        if depth==0:end=i+1;break
assert end is not None
function=src[start:end]
prefix=r'''#include <pthread.h>
#include <stdatomic.h>
#include <stdbool.h>
#include <stdint.h>
#include <stdlib.h>
#include <stdio.h>
#define REG_BUCKETS 4
#define ISH_JIT_REGION_FLUSH 1
struct reg_entry {struct reg_entry *next; void *seg;};
struct reg_entry **reg_table;pthread_mutex_t reg_lock=PTHREAD_MUTEX_INITIALIZER;
unsigned *mod_next_idx;unsigned mod_next_cap;
pthread_mutex_t loopmap_lock=PTHREAD_MUTEX_INITIALIZER;unsigned nloopmaps;pthread_mutex_t cm_lock=PTHREAD_MUTEX_INITIALIZER;unsigned cm_nmods,cm_nsegs;
static void jit_clear_cm_diag(void){pthread_mutex_lock(&cm_lock);cm_nsegs=0;pthread_mutex_unlock(&cm_lock);}_Atomic size_t region_used;size_t region_start;
_Atomic bool region_full;_Atomic unsigned region_flushes;
'''
post=r'''
int main(void){
 struct reg_entry *buckets[REG_BUCKETS]={0};reg_table=buckets;
 unsigned modules[3]={41,42,43};mod_next_idx=modules;mod_next_cap=3;nloopmaps=9;
 struct reg_entry *r1=calloc(1,sizeof(*r1)),*r2=calloc(1,sizeof(*r2));r1->seg=malloc(4);r2->seg=malloc(8);r1->next=r2;buckets[1]=r1;
 region_start=0x400;cm_nmods=7;cm_nsegs=11;atomic_store(&region_used,0x1000);atomic_store(&region_full,true);atomic_store(&region_flushes,4);
 jit_region_reset();
 if(buckets[1]||modules[0]||modules[1]||modules[2]||nloopmaps||cm_nsegs||atomic_load(&region_used)!=0x400||atomic_load(&region_full)||atomic_load(&region_flushes)!=5||cm_nmods!=7){fprintf(stderr,"first b=%p m=%u,%u,%u n=%u cm=%u/%u ru=%zu full=%d fl=%u\\n",(void*)buckets[1],modules[0],modules[1],modules[2],nloopmaps,cm_nmods,cm_nsegs,atomic_load(&region_used),atomic_load(&region_full),atomic_load(&region_flushes));return 1;}
 // Refill after the first reset and ensure the preserved module identity table remains valid.
 nloopmaps=12;cm_nsegs=3;atomic_store(&region_used,0x2000);atomic_store(&region_full,true);
 jit_region_reset();
 if(nloopmaps||cm_nsegs||atomic_load(&region_used)!=0x400||atomic_load(&region_full)||atomic_load(&region_flushes)!=6||cm_nmods!=7)return 2;
 puts("PASS exact reset function: repeated refill/reset, persistent module IDs, registry/loop/JIT_MAP/region state");return 0;
}
'''
with tempfile.TemporaryDirectory(prefix='jit-region-reset-') as td:
 c=pathlib.Path(td)/'test.c';x=pathlib.Path(td)/'test';c.write_text(prefix+function+post)
 subprocess.run(['/usr/bin/gcc','-std=gnu11','-Wall','-Wextra','-Werror','-pthread',str(c),'-o',str(x)],check=True,timeout=30)
 subprocess.run([str(x)],check=True,timeout=10)
print({'extracted_source':'exact jit_region_reset function','network':0,'device':0})
