import assert from 'node:assert/strict';
import {once} from 'node:events';
import {mock} from './mock.mjs';
import {run} from './run.mjs';

for (const bad of [{STN_URL:'https://example.com'},{STN_APPROVE:'stale'},{STN_URL:'http://127.0.0.1:8765/path'},
  {STN_SECONDS:'61'},{STN_SEOUL_PEAK:'11'},{STN_DAEJEON_ID:'001-test'},{STN_TIMEOUT_MS:'0'},
  {STN_SEOUL_BOX:'1,2,0,4'},{STN_SEOUL_BASE:'4'},{STN_TYPO:'1'}]) {
  await assert.rejects(run('load',bad),/Invalid|not approved|Unknown/);
}
const modes=['smoke','load','stress','spike','regional-isolation','recovery'];
const cases=modes.map(x=>[x,'normal']);
for (const mode of ['empty','clusters','zero','initial','delayed','failed','badStock','malformed','http','mixed','timeout'])
  cases.push(['smoke',mode]);
for (const [name,mode] of cases) {
  const server=mock(mode);
  server.listen(0,'127.0.0.1');
  await once(server,'listening');
  try {
    const r=await run(name,{STN_URL:'http://127.0.0.1:'+server.address().port,
      STN_SECONDS:'2',STN_PAUSE_MS:'120',STN_TIMEOUT_MS:mode==='timeout'?'100':'1500'},'-'+mode);
    assert.deepEqual(r.missing,[]);
    assert.ok(Object.values(r.concurrentVUs).length>0);
    assert.ok(Object.values(r.concurrentVUs).every(v=>Number.isInteger(v) && v>=1 && v<=20));
    const failure={badStock:'inventory',malformed:'metadata',http:'http',mixed:'tenant',timeout:'timeout'}[mode];
    if (failure) {
      assert.ok(r.reasons[failure]>0);
      assert.equal(r.exitCode,99);
      assert.equal(r.reasons.ok,undefined);
    } else {
      assert.equal(r.exitCode,0);
      assert.deepEqual(Object.keys(r.reasons),['ok']);
      if (name==='smoke') assert.equal(r.reasons.ok,6);
    }
    const state={zero:'CURRENT_ZERO',initial:'INITIAL',delayed:'DELAYED',failed:'READ_FAILED'}[mode];
    if (state) {
      assert.equal(Object.keys(r.inventory).length,6);
      assert.ok(Object.keys(r.inventory).every(k=>k.endsWith('/'+state)));
    }
    if (name==='regional-isolation') {
      assert.equal(Math.max(...Object.values(r.concurrentVUs)),6);
      assert.equal(r.metrics['002/seoul-spike/all'].activeWorkers,1);
      assert.ok(r.metrics['001/seoul-spike/all'].activeWorkers>1);
      assert.ok(r.metrics['002/daejeon-rise/all'].activeWorkers>1);
    }
  } finally {
    server.closeAllConnections();
    server.close();
  }
}
console.log('PASS: 6 scenarios, 11 response cases, 10 invalid configurations');
