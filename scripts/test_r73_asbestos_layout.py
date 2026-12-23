#!/usr/bin/env python3
"""Real pinned asbestos.h host-layout regression; not an iOS ABI acceptance.
The macro is forced only to compare the same host compiler's struct prefixes.
The separate Apple-object ABI gate remains required and unchanged.
"""
import argparse,json,os,pathlib,shutil,subprocess,tempfile
BASE='8a61cd5d3a6e226d6a56cfd556123b8658225f69'
FIELDS=('mmu','mem_used','num_blocks','hash','hash_size','jetsam','page_hash',
        'invalidate_gen','active_threads','jit_active_threads','jetsam_gen',
        'lock','jetsam_lock','jit_ctxs')
def require(ok,msg):
 if not ok:raise RuntimeError(msg)
def main():
 p=argparse.ArgumentParser();p.add_argument('--ish-source',type=pathlib.Path,required=True);p.add_argument('--cc',default='clang');a=p.parse_args()
 root=a.ish_source.resolve();cc=shutil.which(a.cc);require(cc is not None,'compiler missing')
 require(subprocess.check_output(['git','rev-parse','HEAD'],cwd=root,text=True).strip()==BASE,'source revision drift')
 current=(root/'asbestos/asbestos.h').read_text()
 baseline=subprocess.check_output(['git','show',BASE+':asbestos/asbestos.h'],cwd=root,text=True)
 # Match both the original declaration order and the ABI-sensitive prefix.
 prefix=current[:current.index('    // Keep the pre-existing prefix identical')]
 require(prefix.index('void *jit_ctxs;')>prefix.index('unsigned invalidate_gen;'),'prefix declaration drift')
 fields=','.join('"'+x+'":%zu' for x in FIELDS)+',"fiber_code":%zu,"fiber_size":%zu,"mmu_size":%zu'
 values=','.join('offsetof(struct asbestos,'+x+')' for x in FIELDS)+',offsetof(struct fiber_block,code),sizeof(struct fiber_block),sizeof(struct mmu)'
 c='#include <stddef.h>\n#include <stdio.h>\n#include "asbestos/asbestos.h"\nint main(void){printf("{'+fields.replace('"','\\"')+'}\\n",'+values+');return 0;}\n'
 with tempfile.TemporaryDirectory(prefix='r73-real-layout-') as td:
  tmp=pathlib.Path(td);source=tmp/'layout.c';source.write_text(c)
  def probe(name,header,gate):
   overlay=tmp/name;(overlay/'asbestos').mkdir(parents=True);(overlay/'asbestos/asbestos.h').write_text(header)
   exe=overlay/'layout'
   args=[cc,'-std=gnu11','-O0','-Wall','-Wextra','-Werror','-pthread','-D_GNU_SOURCE','-DGUEST_ARM64','-DISH_JIT','-DISH_JIT_REGION_FLUSH_H','-DISH_JIT_REGION_FLUSH='+str(gate),'-I',str(overlay),'-I',str(root),str(source),'-o',str(exe)]
   r=subprocess.run(args,capture_output=True,text=True,timeout=90);require(r.returncode==0,'layout compile '+name+': '+r.stderr)
   r=subprocess.run([str(exe)],capture_output=True,text=True,timeout=15);require(r.returncode==0,'layout process '+name)
   return json.loads(r.stdout)
  base=probe('base',baseline,0);off=probe('off',current,0);on=probe('on',current,1)
  require(base==off==on,'Mac/off and iOS/on original-field ABI prefix mismatch')
  # Recreate the old front-insert regression as a test-only in-memory mutant.
  start=current.index('#if ISH_JIT_REGION_FLUSH\n',current.index('void *jit_ctxs;'));end=current.index('#endif',start)+len('#endif\n')
  tail=current[start:end];mutant=current[:start]+current[end:]
  anchor='    struct mmu *mmu;\n';require(mutant.count(anchor)==1,'mutation anchor');mutant=mutant.replace(anchor,anchor+tail,1)
  bad=probe('front_insert_negative',mutant,1)
  require(bad['invalidate_gen']!=base['invalidate_gen'],'old front-insert regression was not rejected')
  print(json.dumps({'status':'PASS_REAL_HEADER_HOST_LAYOUT_ONLY','compiler':pathlib.Path(cc).name,'original_fields':len(FIELDS),'baseline':base,'flush_off':off,'flush_on':on,'front_insert_mutant_invalidate_gen':bad['invalidate_gen'],'real_apple_abi_gate':'STILL_REQUIRED','device_operations':0},sort_keys=True))
if __name__=='__main__':main()
