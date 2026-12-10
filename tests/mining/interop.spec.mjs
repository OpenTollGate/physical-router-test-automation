import { test, expect } from '@playwright/test';
import { startGateway, missingSourceReason } from './go-loopback.mjs';
import { espHeader } from './esp-header.mjs';
import { fields, header, findNonce, assertNoCredit, http, share } from './protocol.mjs';

// Deliberately only loopback product-library processes. No implicit board traffic.
let gateway;
test.beforeAll(async()=>{gateway=await startGateway();});
test.afterAll(async()=>{await gateway?.stop();});
function requireGateway(){test.skip(!gateway,missingSourceReason);return gateway.url;}
for(const [name,body,error] of [
 ['empty','','invalid body'],['oversize','x'.repeat(513),'invalid body'],
 ['invalid JSON','{','invalid json'],['missing fields','{}','missing fields'],
 ...['job_id','nonce','ntime','version'].map(k=>['missing '+k,JSON.stringify(Object.fromEntries(Object.entries({job_id:42,nonce:0,ntime:1700000000,version:0x20000001}).filter(([f])=>f!==k))),'missing fields']),
 ['stale job',JSON.stringify({job_id:43,nonce:0,ntime:1700000000,version:0x20000001}),'stale job']
]) test('contract: '+name,async()=>{
 const r=await http(requireGateway(),'/mining/share',body);
 expect(r.status,'REJECTION_STATUS '+name).toBe(400);
 expect(r.text,'REJECTION_BODY '+name).toBe(JSON.stringify({error}));
});
test('contract: exactly seven typed job fields',async()=>{
 const r=await http(requireGateway(),'/mining/job');expect(r.status,'JOB_STATUS').toBe(200);
 expect(Object.keys(r.json).sort(),'JOB_FIELDS').toEqual([...fields].sort());
 for(const k of ['job_id','version','nbits','ntime']) {expect(Number.isInteger(r.json[k]),'JOB_UINT32 '+k).toBe(true);expect(r.json[k],'JOB_RANGE '+k).toBeGreaterThanOrEqual(0);expect(r.json[k],'JOB_RANGE '+k).toBeLessThanOrEqual(0xffffffff);}
 for(const k of ['prevhash','merkle_root'])expect(r.json[k],'JOB_HASH '+k).toMatch(/^[a-fA-F0-9]{64}$/);
 expect(Number.isFinite(r.json.hashprice),'JOB_HASHPRICE').toBe(true);
});
test('contract: enabled without upstream job returns exact 503',async()=>{
 requireGateway();const empty=await startGateway({empty:true});try{const r=await http(empty.url,'/mining/job');expect(r.status,'NO_JOB_STATUS').toBe(503);expect(r.text,'NO_JOB_BODY').toBe('{"error":"no job"}');}finally{await empty.stop();}
});
test('header: real Go implementation equals independent Bitcoin little-endian oracle',async()=>{
 const url=requireGateway(),job=(await http(url,'/mining/job')).json;
 const real=(await http(url,'/__test/header?nonce=16909060')).json.header;
 expect(real,'HEADER_ENDIAN_MISMATCH: real implementation versus independent 80-byte reconstruction').toBe(header(job,0x01020304).toString('hex'));
});
test('Go: below-target share never credits entitlement sink',async()=>{
 requireGateway();const isolated=await startGateway();try{
 const job=(await http(isolated.url,'/mining/job')).json,before=(await http(isolated.url,'/__test/credit')).json;
 const r=await http(isolated.url,'/mining/share',share(job,findNonce(job,false)));
 expect(r.status,'INVALID_WORK_STATUS').toBe(200);expect(r.json.accepted,'INVALID_WORK_ACCEPTED').toBe(false);
 assertNoCredit(r.json,before,(await http(isolated.url,'/__test/credit')).json);
 }finally{await isolated.stop();}
});
test('S2 laptop -> gateway: valid work buys observable credit',async()=>{
 requireGateway();const isolated=await startGateway();try{
 const job=(await http(isolated.url,'/mining/job')).json;
 const r=await http(isolated.url,'/mining/share',share(job,findNonce(job,true)));
 expect(r.status,'S2_SHARE_STATUS').toBe(200);expect(r.json.accepted,'S2_SHARE_NOT_ACCEPTED').toBe(true);
 const credit=(await http(isolated.url,'/__test/credit')).json;expect(credit.credits,'S2_NO_CREDIT').toBe(1);expect(credit.allotment,'S2_ZERO_ALLOTMENT').toBeGreaterThan(0);
 }finally{await isolated.stop();}
});
test('S6 spent share -> second gateway: no cross-gateway double credit',async()=>{
 requireGateway();const a=await startGateway(),b=await startGateway();try{
 const job=(await http(a.url,'/mining/job')).json;
 expect((await http(b.url,'/mining/job')).json,'S6_JOB_CONTEXT_MISMATCH').toEqual(job);
 const payload=share(job,findNonce(job,true));
 const first=await http(a.url,'/mining/share',payload);
 expect(first.json.accepted,'S6_PRECONDITION_FIRST_NOT_ACCEPTED').toBe(true);
 expect((await http(a.url,'/__test/credit')).json.credits,'S6_PRECONDITION_FIRST_NOT_CREDITED').toBe(1);
 const before=(await http(b.url,'/__test/credit')).json;
 const replay=await http(b.url,'/mining/share',payload);
 const after=(await http(b.url,'/__test/credit')).json;
 expect(after,'S6_CROSS_GATEWAY_DOUBLE_CREDIT').toEqual(before);
 expect(replay.json.accepted,'S6_REPLAY_ACCEPTED').not.toBe(true);
 }finally{await Promise.all([a.stop(),b.stop()]);}
});
test('header: actual ESP32 client function versus Go for same served job',async()=>{
 const url=requireGateway();test.skip(!process.env.MINING_ESP32_SRC,'MINING_ESP32_SRC missing: no firmware source header producer');
 const job=(await http(url,'/mining/job')).json;
 const esp=await espHeader(process.env.MINING_ESP32_SRC,job,0x01020304);
 expect(esp,'ESP_HEADER_ORACLE_MISMATCH').toBe(header(job,0x01020304).toString('hex'));
 expect((await http(url,'/__test/header?nonce=16909060')).json.header,'CROSS_IMPLEMENTATION_HEADER_ENDIAN_MISMATCH').toBe(esp);
});
for(const [name,reason] of [
 ['S1 laptop -> ESP32','No leased ESP32 target/credit observable configured; S1_NO_CREDIT remains NOT_VERIFIED'],
 ['S3 ESP32 -> gateway reseller','No leased ESP32 autonomous miner driver; S3_AUTO_SUBMISSION_MISSING remains NOT_VERIFIED'],
 ['S4 gateway -> ESP32','No gateway miner driver and leased ESP32 creditor; S4_CREDIT_UNCHANGED remains NOT_VERIFIED'],
 ['S5 ESP32 <-> ESP32','No paired leased boards and credit observables; S5_NO_ACCEPTED_WORK remains NOT_VERIFIED'],
 ['ESP32: below-target work never credits','No leased ESP32 and entitlement observable; INVALID_WORK_CREDIT remains NOT_VERIFIED'],
 ['header: ESP32 versus Go from identical job','No host-extracted ESP32 header producer or paired leased boards; HEADER_ENDIAN_MISMATCH remains NOT_VERIFIED']
])test(name,()=>test.skip(true,reason));
