import assert from 'node:assert/strict';
import {once} from 'node:events';
import {mock} from './mock.mjs';
import {run} from './run.mjs';
import {recoveryFor} from './report.mjs';
import {validate} from './checks.mjs';

const cfg={name:'recovery',phases:['baseline','high','recovered'],seconds:3};
const fast={errors:0,p95Ms:10};
const slow={errors:0,p95Ms:300};
const windows={'001/6':slow,'001/7':fast,'001/8':fast};
const dirty=recoveryFor(cfg,'001',{errors:1,p95Ms:1500},windows);
assert.equal(dirty.status,'invalid-baseline');
assert.equal(dirty.seconds,null);
assert.equal(recoveryFor(cfg,'001',fast,windows).seconds,3);
assert.equal(validate('map',{data:[{}, {tenantId:'002'}]},{tenant:'001'}),'mixed');
assert.equal(validate('detail',{data:{tenantId:'001',stationId:'002-other'}},{tenant:'001'}),'mixed');

for (const bad of [{STN_URL:'https://example.com'},{STN_APPROVE:'stale'},{STN_URL:'http://127.0.0.1:8765/path'},
  {STN_SECONDS:'61'},{STN_SEOUL_PEAK:'11'},{STN_DAEJEON_ID:'001-test'},{STN_TIMEOUT_MS:'0'},
  {STN_SEOUL_BOX:'1,2,0,4'},{STN_SEOUL_BASE:'4'},{STN_TYPO:'1'}]) {
  await assert.rejects(run('load',bad),/Invalid|not approved|Unknown/);
}
const modes=['smoke','load','stress','spike','regional-isolation','recovery'];
const cases=modes.map(x=>[x,'normal']);
for (const mode of ['empty','clusters','zero','initial','delayed','failed','badStock','malformed','http','mixed','timeout','paused','badCluster','badQuery','badSize','badCursor','badRack','badReturn'])
  cases.push(['smoke',mode]);
cases.push(['load','mixedOnce']);
for (const [name,mode] of cases) {
  const server=mock(mode);
  server.listen(0,'127.0.0.1');
  await once(server,'listening');
  try {
    const r=await run(name,{STN_URL:'http://127.0.0.1:'+server.address().port,
      STN_SECONDS:mode==='mixedOnce'?'6':'2',STN_DAEJEON_BASE:'2',STN_DAEJEON_HIGH:'3',STN_PAUSE_MS:'120',STN_TIMEOUT_MS:mode==='timeout'?'100':'1500'},'-'+mode);
    if (mode==='mixed' || mode==='mixedOnce') {
      assert.equal(r.exitCode,108);
      assert.ok(r.reasons.mixed>=1);
      if (mode==='mixedOnce') {
        assert.equal(r.reasons.mixed,1);
        assert.ok(r.reasons.ok>=10);
        assert.ok(r.metrics['001/baseline/all'].requests<=11);
        assert.ok(r.metrics['001/baseline/all'].errors/r.metrics['001/baseline/all'].requests<0.15);
      }
      continue;
    }
    assert.deepEqual(r.missing,[]);
    assert.ok(Object.values(r.concurrentVUs).length>0);
    assert.ok(Object.values(r.concurrentVUs).every(v=>Number.isInteger(v) && v>=1 && v<=20));
    const failure={badStock:'inventory',malformed:'metadata',http:'http',timeout:'timeout',
      badCluster:'page',badQuery:'query',badSize:'page',badCursor:'page',badRack:'detail',badReturn:'returnAllowed'}[mode];
    if (failure) {
      assert.ok(r.reasons[failure]>0);
      assert.equal(r.exitCode,99);
      const partial=['badCluster','badQuery','badSize','badCursor','badRack'].includes(mode);
      assert.equal(r.reasons[failure],partial?2:6);
      assert.equal(r.reasons.ok??0,partial?4:0);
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
      assert.equal(Math.max(...Object.values(r.concurrentVUs)),7);
      assert.equal(r.metrics['002/seoul-spike/all'].activeWorkers,2);
      assert.equal(r.metrics['001/seoul-high/all'].activeWorkers,3);
      assert.equal(r.metrics['002/daejeon-high/all'].activeWorkers,3);
      assert.equal(r.metrics['001/daejeon-high/all'].activeWorkers,1);
      assert.deepEqual(r.recoveryStartSeconds,{'001':8,'002':12});
      for (const second of [10,11]) assert.equal(r.timeline['002/'+second].activeWorkers,3);
    }
  } finally {
    server.closeAllConnections();
    server.close();
  }
}
console.log('PASS: 6 scenarios, 19 response cases, 10 invalid configurations');
