#!/usr/bin/env python3
"""Compile/run the exact extracted single-mutex world-barrier block."""
import os,pathlib,subprocess,tempfile,sys
root=pathlib.Path(os.environ.get('MINIS_JIT_CANDIDATE_ROOT','/var/minis/workspace/feature-selfcheck/jit-check/jit-flush-ios-candidate-r1'))
src=(root/'asbestos/asbestos.c').read_text().splitlines()
start=next(i for i,x in enumerate(src) if x.strip()=='#if defined(ISH_JIT) && ISH_JIT_REGION_FLUSH')
end=next(i for i in range(start+1,len(src)) if src[i].strip()=='#endif')
block='\n'.join(src[start+1:end])
prefix=r'''#include <pthread.h>
#include <stdatomic.h>
#include <stdbool.h>
#include <stddef.h>
#include <stdint.h>
#include <stdlib.h>
#include <stdio.h>
#include <unistd.h>
struct list { struct list *next,*prev; };
#define LIST_INITIALIZER(n) {&(n),&(n)}
static inline void list_add(struct list*h,struct list*n){n->next=h;n->prev=h->prev;h->prev->next=n;h->prev=n;}
static inline bool list_null(const struct list*h){return h->next==h;}
#define container_of(p,t,m) ((t*)((char*)(p)-offsetof(t,m)))
#define list_for_each_entry(h,p,m) for((p)=container_of((h)->next,__typeof__(*(p)),m); &(p)->m!=(h); (p)=container_of((p)->m.next,__typeof__(*(p)),m))
#define list_for_each_entry_safe(h,p,tmp,m) for((p)=container_of((h)->next,__typeof__(*(p)),m),(tmp)=container_of((p)->m.next,__typeof__(*(p)),m); &(p)->m!=(h); (p)=(tmp),(tmp)=container_of((tmp)->m.next,__typeof__(*(tmp)),m))
struct fiber_block {struct list chain,jetsam;};
struct asbestos {struct list all_link,jetsam;pthread_mutex_t lock;size_t hash_size;struct list *hash;unsigned invalidate_gen;bool flush_registered;};
static _Atomic unsigned reset_calls,drop_calls;
static void jit_region_reset(void){atomic_fetch_add(&reset_calls,1);}
static void fiber_block_free(struct asbestos*a,struct fiber_block*b){(void)a;(void)b;}
static void fiber_free_jetsam(struct asbestos*a){(void)a;}
static void jit_asbestos_free(struct asbestos*a){(void)a;atomic_fetch_add(&drop_calls,1);}
#define lock(m) pthread_mutex_lock(m)
#define unlock(m) pthread_mutex_unlock(m)
'''
post=r'''

static _Atomic unsigned started,entered,cancel_started,cancel_entered;
static void *worker(void *arg){struct asbestos *a=arg;atomic_fetch_add(&started,1);world_enter(a);atomic_fetch_add(&entered,1);world_leave();return NULL;}
static void *cancel_worker(void *arg){struct asbestos *a=arg;pthread_setcanceltype(PTHREAD_CANCEL_ASYNCHRONOUS,NULL);atomic_store(&cancel_started,1);world_enter(a);atomic_store(&cancel_entered,1);world_leave();return NULL;}
int main(void){
 struct asbestos a[2]={0};
 for(int i=0;i<2;i++)pthread_mutex_init(&a[i].lock,NULL);
 // First run registers A. A nested entry into a different, unused B must also register it.
 world_enter(&a[0]);world_leave();
 if(!a[0].flush_registered||a[1].flush_registered)return 1;
 // Re-entry to A and first entry to B share the outer world user but both stay tracked.
 world_enter(&a[0]);world_enter(&a[1]);if(world_users!=1||!a[1].flush_registered)return 2;world_leave();if(world_users!=1)return 3;
 jit_flush_request();pthread_t t[3];for(int i=0;i<3;i++)if(pthread_create(&t[i],NULL,worker,&a[i%2]))return 5;
 for(int i=0;i<1000&&atomic_load(&started)<3;i++)usleep(100);
 usleep(10000);if(atomic_load(&entered)!=0)return 5;if(world_users!=1)return 6;
 world_leave();for(int i=0;i<3;i++)pthread_join(t[i],NULL);
 if(atomic_load(&reset_calls)!=1||atomic_load(&st_flushes)!=1)return 7;
 if(atomic_load(&drop_calls)!=2||a[0].invalidate_gen!=1||a[1].invalidate_gen!=1)return 8;
 if(atomic_load(&entered)!=3||world_users!=0||flush_wanted||flush_active)return 9;
 world_enter(&a[0]);jit_flush_request();pthread_t ct;if(pthread_create(&ct,NULL,cancel_worker,&a[1]))return 10;
 for(int i=0;i<1000&&!atomic_load(&cancel_started);i++)usleep(100);
 usleep(10000);if(atomic_load(&cancel_entered))return 11;if(world_users!=1)return 12;
 pthread_cancel(ct);usleep(10000);if(world_users!=1)return 13;
 world_leave();void *joined=NULL;pthread_join(ct,&joined);
 if(joined!=PTHREAD_CANCELED||world_users!=0||flush_wanted||flush_active||atomic_load(&reset_calls)!=2||atomic_load(&st_flushes)!=2)return 14;
 if(atomic_load(&drop_calls)!=4)return 15;
 puts("PASS barrier: lazy registration, reentry, cancellation, full quiescence and one reset per cycle");return 0;
}
'''
with tempfile.TemporaryDirectory(prefix='jit-world-barrier-') as td:
 c=pathlib.Path(td)/'test.c';exe=pathlib.Path(td)/'test';c.write_text(prefix+block+post)
 subprocess.run(['/usr/bin/gcc','-std=gnu11','-Wall','-Wextra','-Werror','-pthread',str(c),'-o',str(exe)],check=True,timeout=30)
 subprocess.run([str(exe)],check=True,timeout=10)
print({'source':'exact world barrier block from candidate','fresh_process_threads':3,'network':0,'device':0})
