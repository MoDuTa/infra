import {createReadStream} from 'node:fs';
import {createInterface} from 'node:readline';

function stats(samples,seconds) {
  const times = samples.map(x=>x.value).sort((a,b)=>a-b);
  const n = times.length;
  const ok = samples.filter(x=>x.tags.reason==='ok').length;
  const failed = samples.filter(x=>['timeout','http'].includes(x.tags.reason)).length;
  const round = x=>Number(x.toFixed(4));
  return {
    requests:n,avgMs:round(times.reduce((a,b)=>a+b,0)/n),
    p95Ms:times[Math.ceil(n*.95)-1],p99Ms:times[Math.ceil(n*.99)-1],
    rps:round(n/seconds),httpFailureRate:round(failed/n),
    validationSuccessRate:n===failed?null:round(ok/(n-failed)),
    timeouts:samples.filter(x=>x.tags.reason==='timeout').length,
    activeWorkers:new Set(samples.map(x=>x.tags.worker)).size,
    errors:n-ok
  };
}

export function recoveryFor(cfg,tenant,base,timeline) {
  const phase = cfg.name==='regional-isolation' && tenant==='001' ? 'daejeon-rise' : 'recovered';
  const start = cfg.phases.indexOf(phase)*cfg.seconds;
  if (start<0) return null;
  const result = {start,seconds:null,status:'not-observed'};
  if (!base || base.errors) return {...result,status:'invalid-baseline'};
  let streak=0;
  for (let t=start;t<cfg.phases.length*cfg.seconds;t++) {
    const w=timeline[tenant+'/'+t];
    streak=w && !w.errors && w.p95Ms<=base.p95Ms ? streak+1 : 0;
    if (streak===2) return {...result,seconds:t-start+1,status:'recovered'};
  }
  return result;
}

export async function report(file,cfg,started,ended,exitCode) {
  const concurrentVUs={};
  const groups=new Map(), inventory={}, reasons={}, windows=new Map();
  let origin=null;
  for await (const line of createInterface({input:createReadStream(file)})) {
    const {metric,type,data}=JSON.parse(line);
    if (type!=='Point') continue;
    if (metric==='station_inventory') {
      const {tenant,phase,api,state}=data.tags;
      const key=[tenant,phase,api,state].join('/');
      inventory[key]=(inventory[key]||0)+data.value;
    }
    if (metric!=='station_ms') continue;
    const {tenant,phase,api,reason,second}=data.tags;
    const vu = Number(data.tags.activeVUs);
    concurrentVUs[second] = Math.max(concurrentVUs[second] ?? 0,vu);
    origin ??= Date.parse(data.time)-data.value;
    reasons[reason]=(reasons[reason]||0)+1;
    for (const key of [tenant+'/'+phase+'/all',tenant+'/'+phase+'/'+api]) {
      if (!groups.has(key)) groups.set(key,[]);
      groups.get(key).push(data);
    }
    const key=tenant+'/'+second;
    if (!windows.has(key)) windows.set(key,[]);
    windows.get(key).push(data);
  }
  if (!origin) throw Error('No station samples');
  const metrics={}, timeline={}, recovery={}, recoveryStartSeconds={}, recoveryStatus={};
  const duration=cfg.name==='smoke'?Math.max(.001,(ended-started)/1000):cfg.seconds;
  for (const [key,list] of groups) metrics[key]=stats(list,duration);
  for (const [key,list] of windows) timeline[key]=stats(list,1);
  for (const {tenant} of cfg.regions) {
    const base=metrics[tenant+'/baseline/all'];
    const result=recoveryFor(cfg,tenant,base,timeline);
    if (!result) continue;
    recovery[tenant]=result.seconds;
    recoveryStartSeconds[tenant]=result.start;
    recoveryStatus[tenant]=result.status;
  }
  const missing=[];
  for (const r of cfg.regions) for (const phase of cfg.phases) for (const api of ['map','search','detail']) {
    const k=r.tenant+'/'+phase+'/'+api;
    if (!metrics[k]) missing.push(k);
  }
  return {mode:cfg.name,local:cfg.url.startsWith('http://127.'),exitCode,
    startedAt:new Date(started).toISOString(),endedAt:new Date(ended).toISOString(),
    firstSampleApprox:new Date(origin).toISOString(),phaseSeconds:cfg.name==='smoke'?null:cfg.seconds,
    phases:cfg.phases,vuPlan:cfg.name==='smoke'?[1,1]:cfg.stages,
    timeoutMs:cfg.timeout,pauseMs:cfg.pause,stopPercent:cfg.stop,missing,reasons,inventory,
    recoverySeconds:recovery,recoveryStartSeconds,recoveryStatus,concurrentVUs,metrics,timeline};
}
