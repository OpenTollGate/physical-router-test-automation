import { readFile, mkdtemp, writeFile, rm } from 'node:fs/promises';
import { tmpdir } from 'node:os';
import { join } from 'node:path';
import { execFileSync } from 'node:child_process';
// Compile the actual pure function, not a handwritten port. Fail closed on source drift.
export async function espHeader(source,job,nonce) {
 const text=await readFile(join(source,'main/remote_miner.c'),'utf8');
 const type=text.match(/typedef struct \{[^}]*\} remote_job_t;/s)?.[0];
 const start=text.indexOf('static void build_header(');
 if(!type || start<0)throw new Error('ESP_HEADER_SOURCE_DRIFT');
 let end=text.indexOf('{',start),depth=1;const bodyStart=end;
 while(depth && ++end<text.length){if(text[end]==='{')depth++;if(text[end]==='}')depth--;}
 if(depth || bodyStart<0)throw new Error('ESP_HEADER_SOURCE_DRIFT');
 const fn=text.slice(start,end+1),dir=await mkdtemp(join(tmpdir(),'esp-header-'));
 const bytes=s=>[...Buffer.from(s,'hex')].join(',');
 try{
 await writeFile(join(dir,'header.c'),`#include <stdint.h>\n#include <stdbool.h>\n#include <string.h>\n#include <stdio.h>\n${type}\n${fn}\nint main(void){remote_job_t j={.version=${job.version}u,.ntime=${job.ntime}u,.nbits=${job.nbits}u,.prevhash={${bytes(job.prevhash)}},.merkle_root={${bytes(job.merkle_root)}}};uint8_t h[80];build_header(&j,${nonce}u,h);for(int i=0;i<80;i++)printf("%02x",h[i]);return 0;}`);
 execFileSync('cc',['-std=c11','-Wall','-Werror',join(dir,'header.c'),'-o',join(dir,'header')],{timeout:10000});
 return execFileSync(join(dir,'header'),[],{timeout:5000,encoding:'utf8'});
 }finally{await rm(dir,{recursive:true,force:true});}
}
