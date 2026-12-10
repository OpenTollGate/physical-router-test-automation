import assert from 'node:assert/strict';
import { createHash } from 'node:crypto';
export const fields=['job_id','prevhash','merkle_root','version','nbits','ntime','hashprice'];
export function header(job,nonce) {
 const b=Buffer.alloc(80);
 b.writeUInt32LE(job.version,0); Buffer.from(job.prevhash,'hex').copy(b,4);
 Buffer.from(job.merkle_root,'hex').copy(b,36);
 b.writeUInt32LE(job.ntime,68); b.writeUInt32LE(job.nbits,72); b.writeUInt32LE(nonce,76); return b;
}
export function meetsTarget(bytes,nbits) {
 const exponent=nbits>>>24, mantissa=BigInt(nbits&0x7fffff);
 const target=exponent>=3?mantissa << BigInt(8*(exponent-3)):mantissa >> BigInt(8*(3-exponent));
 const sha=b=>createHash('sha256').update(b).digest();
 return BigInt('0x'+sha(sha(bytes)).reverse().toString('hex'))<=target;
}
export function findNonce(job,want) {
 for(let n=0;n<100000;n++) if(meetsTarget(header(job,n),job.nbits)===want) return n;
 throw new Error('NO_BOUNDED_NONCE: fixture target must be easy');
}
export function assertNoCredit(response,before,after) {
 assert.notEqual(response.accepted,true,'ACCEPTED_INVALID_WORK');
 assert.deepEqual(after,before,'CREDIT_CHANGED');
}
export async function http(url,path,body) {
 const r=await fetch(url+path,{method:body===undefined?'GET':'POST',headers:{'Content-Type':'application/json'},body,signal:AbortSignal.timeout(5000)});
 const text=await r.text(); return {status:r.status,text,json:JSON.parse(text)};
}
export function share(job,nonce) { return JSON.stringify({job_id:job.job_id,nonce,ntime:job.ntime,version:job.version}); }
