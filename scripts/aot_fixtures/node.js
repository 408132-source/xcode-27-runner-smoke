'use strict';
// Local protocol and standard-library correctness, no remote services or credentials.
const fs=require('fs'),http=require('http'),zlib=require('zlib'),assert=require('assert');
const path='/tmp/r73/node-data';const a={name:'中文🙂',values:Array.from({length:500},(_,i)=>i),flag:true};
for(let i=0;i<80;i++){
 const b=Buffer.from(JSON.stringify(a));assert.deepStrictEqual(JSON.parse(b.toString()),a);
 assert.deepStrictEqual(zlib.gunzipSync(zlib.gzipSync(b)),b);
 assert.equal(b.toString('base64'),Buffer.from(b.toString('base64'),'base64').toString('base64'));
 fs.writeFileSync(path,b);assert.deepStrictEqual(fs.readFileSync(path),b);
 assert.equal('row_1234 value=8'.match(/^row_(\d+)\s+value=(\d+)$/)[1],'1234');
 const view=new DataView(new ArrayBuffer(16));view.setFloat64(0,Math.PI,true);assert.equal(view.getFloat64(0,true),Math.PI);
}
const server=http.createServer((req,res)=>{res.setHeader('content-type','application/json');res.end(JSON.stringify(a));});
server.listen(0,'127.0.0.1',async()=>{
 try{
  for(let i=0;i<12;i++){
   const value=await new Promise((resolve,reject)=>http.get({host:'127.0.0.1',port:server.address().port,path:'/'},res=>{let b='';res.on('data',c=>b+=c);res.on('end',()=>{try{resolve(JSON.parse(b))}catch(e){reject(e)}});res.on('error',reject)}).on('error',reject));
   assert.deepStrictEqual(value,a);
  }
  console.log('R73_FIXTURE_OK node');
 }catch(e){console.error(e.stack);process.exitCode=1;}finally{server.close();}
});
