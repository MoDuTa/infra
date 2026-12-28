import http from 'k6/http';
import exec from 'k6/execution';
import {check, sleep} from 'k6';
import {Counter, Rate, Trend} from 'k6/metrics';
import {config} from './config.mjs';
import {validate} from './checks.mjs';

const cfg = config(__ENV, __ENV.MODE, [JSON.parse(open('./seoul.json')), JSON.parse(open('./daejeon.json'))]);
const ms = new Trend('station_ms',true);
const stock = new Counter('station_inventory');
const errors = new Rate('station_error');
const scenarios = {};
const thresholds = {};
for (const [i, city] of ['seoul','daejeon'].entries()) {
  const r = cfg.regions[i];
  scenarios[city] = cfg.name==='smoke'
    ? {executor:'per-vu-iterations',vus:1,iterations:1,maxDuration:'20s'}
    : {executor:'ramping-vus',startVUs:r.base, stages:cfg.stages[i],gracefulRampDown:'0s',gracefulStop:'6s'};
  thresholds['station_error{tenant:'+r.tenant+'}'] = [
    {threshold:'rate<'+cfg.stop/100,abortOnFail:true,delayAbortEval:'2s'}
  ];
}
export const options = {
  scenarios, thresholds, maxRedirects:0, systemTags:['scenario','name','status','method','error_code'],
  summaryTrendStats:['avg','p(95)','p(99)'], discardResponseBodies:false
};

export default function () {
  const r = cfg.regions[exec.scenario.name==='seoul'?0:1];
  const [south,west,north,east] = r.box;
  const calls = [
    ['map','maps?south='+south+'&west='+west+'&north='+north+'&east='+east],
    ['search','searches?q='+encodeURIComponent(r.q)],
    ['detail','stations/'+r.id]
  ];
  // Rotate across iterations to avoid starting every VU on the same API.
  const offset = exec.vu.iterationInScenario%3;
  for (let i=0;i<3;i++) {
    const [api,path] = calls[(i+offset)%3];
    const start = exec.instance.currentTestRunDuration;
    const idx = Math.floor(start/(cfg.seconds*1000));
    if (cfg.name!=='smoke' && idx>=cfg.phases.length) return;
    const phase = cfg.phases[cfg.name==='smoke'?0:idx];
    const tags = {tenant:r.tenant,api,phase,mode:cfg.name,name:'station-'+api};
    const activeVUs = exec.instance.vusActive;
    const res = http.get(cfg.url+'/api/station/'+path,{
      headers:{'X-Tenant-ID':r.tenant},timeout:cfg.timeout+'ms',redirects:0,tags,
      responseCallback:http.expectedStatuses(200)
    });
    let reason = res.error_code===1050 ? 'timeout' : 'http';
    if (res.status===200) {
      try {
        const body = res.json();
        reason = validate(api,body,r);
        if (reason==='ok') {
          const counts = {};
          for (const row of api==='detail'?[body.data]:body.data) {
            if (!row.inventory) continue;
            const inv = row.inventory;
            const state = inv.status==='CURRENT' && inv.availableCount===0 ? 'CURRENT_ZERO' : inv.status;
            counts[state] = (counts[state]||0)+1;
          }
          for (const state in counts) stock.add(counts[state],{...tags,state});
        }
      } catch (_) { reason='json'; }
    }
    check(res,{'HTTP 200':x=>x.status===200},tags);
    if (res.status===200) check(res,{'station contract':()=>reason==='ok'},tags);
    if (reason!=='mixed') errors.add(reason!=='ok',tags);
    ms.add(res.timings.duration,{...tags,reason,activeVUs:String(activeVUs),worker:String(exec.vu.idInTest),
      second:String(Math.floor(start/1000))});
    if (reason==='mixed') exec.test.abort('Cross-tenant station response');
    if (cfg.name!=='smoke') sleep(cfg.pause/1000);
  }
}
