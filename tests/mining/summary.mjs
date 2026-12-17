import { mkdirSync, writeFileSync } from 'node:fs';
export default class Summary {
 constructor(){this.results=[];}
 onTestEnd(test,result){this.results.push({name:test.titlePath().join(' > '),status:result.status,reasons:test.annotations.filter(a=>a.type==='skip').map(a=>a.description),errors:result.errors.map(e=>e.message)});}
 onEnd(result){const counts={pass:0,fail:0,skip:0}; for(const r of this.results) counts[r.status==='passed'?'pass':r.status==='skipped'?'skip':'fail']++;
 const summary={suite:'mining-interop',status:result.status,counts,results:this.results}; mkdirSync('test-results/mining',{recursive:true});writeFileSync('test-results/mining/summary.json',JSON.stringify(summary,null,2)); console.log('MINING_SUMMARY '+JSON.stringify(summary));}
}
