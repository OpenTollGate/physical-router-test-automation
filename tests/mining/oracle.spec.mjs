import { test, expect } from '@playwright/test';
import { header, meetsTarget, findNonce, assertNoCredit } from './protocol.mjs';
const job = {version:1,prevhash:'00'.repeat(32),merkle_root:'00'.repeat(32),ntime:0x12345678,nbits:0x207fffff};
test('oracle: integer fields are little endian, hashes copied, nonce at 76', () => {
 const h=header(job,0x01020304);
 expect(h.length).toBe(80);
 expect(h.subarray(0,4).toString('hex')).toBe('01000000');
 expect(h.subarray(68).toString('hex')).toBe('78563412ffff7f2004030201');
});
test('oracle: positive and negative work are independently classified', () => {
 expect(meetsTarget(header(job,findNonce(job,true)),job.nbits)).toBe(true);
 expect(meetsTarget(header(job,findNonce(job,false)),job.nbits)).toBe(false);
});
test('negative control: accepted response OR changed credit is detected', () => {
 expect(()=>assertNoCredit({accepted:true},{credits:0,allotment:0},{credits:0,allotment:0})).toThrow('ACCEPTED_INVALID_WORK');
 expect(()=>assertNoCredit({accepted:false},{credits:0,allotment:0},{credits:1,allotment:1})).toThrow('CREDIT_CHANGED');
 expect(()=>assertNoCredit({accepted:false},{credits:0,allotment:0},{credits:0,allotment:0})).not.toThrow();
});
