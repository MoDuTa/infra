const modes = ['smoke','load','stress','spike','regional-isolation','recovery'];
const idPattern = /^(001|002)-[0-9a-f]{8}-[0-9a-f]{4}-7[0-9a-f]{3}-[89ab][0-9a-f]{3}-[0-9a-f]{12}$/i;
export function stationId(id, tenant) {
  return typeof id === 'string' && idPattern.test(id) && id.startsWith(tenant + '-');
}

export function config(env, name, fixtures) {
  if (!modes.includes(name)) throw Error('Unknown scenario');
  const allowed = ['URL','APPROVE','SECONDS','TIMEOUT_MS','PAUSE_MS','STOP_PERCENT'];
  for (const city of ['SEOUL','DAEJEON']) {
    for (const key of ['BASE','HIGH','PEAK','ID','Q','BOX']) allowed.push(city+'_'+key);
  }
  for (const key of Object.keys(env)) {
    if (key.startsWith('STN_') && !allowed.includes(key.slice(4))) throw Error('Unknown STN option');
  }
  function integer(key, fallback, min, max) {
    const val = env['STN_'+key] ?? String(fallback);
    if (!/^[1-9][0-9]*$/.test(val) || +val < min || +val > max) throw Error('Invalid '+key);
    return Number(val);
  }
  const url = env.STN_URL ?? 'http://127.0.0.1:8765';
  const local = /^http:\/\/127\.0\.0\.1:([1-9]\d{0,4})$/.exec(url);
  if (local ? Number(local[1]) > 65535 :
      !/^https:\/\/(?:[a-z0-9](?:[a-z0-9-]{0,61}[a-z0-9])?\.)+[a-z]{2,63}$/.test(url) ||
      env.STN_APPROVE !== 'APPROVED:'+url) throw Error('Target not approved');
  if (local && env.STN_APPROVE!==undefined) throw Error('Invalid approval for local run');
  const seconds = integer('SECONDS', 10, 1, 60);
  const timeout = integer('TIMEOUT_MS', 1500, 50, 5000);
  const pause = integer('PAUSE_MS', 250, 100, 5000);
  const stop = integer('STOP_PERCENT', 15, 1, 50);
  const regions = fixtures.map((f, i) => {
    const city = i === 0 ? 'SEOUL' : 'DAEJEON';
    const prefix = 'STN_'+city+'_';
    const tenant = i === 0 ? '001' : '002';
    const id = env[prefix+'ID'] ?? f.stationId;
    const q = env[prefix+'Q'] ?? f.q;
    let box = [f.south,f.west,f.north,f.east];
    if (env[prefix+'BOX'] !== undefined) {
      const fields = env[prefix+'BOX'].split(',');
      if (fields.length !== 4 || !fields.every(x=>/^-?\d+(\.\d+)?$/.test(x))) throw Error('Invalid box');
      box = fields.map(Number);
    }
    const [s,w,n,e] = box;
    if (f.tenant !== tenant || !stationId(id,tenant) || !q.trim() || q.length>60 ||
        !(-90<=s && s<n && n<=90 && -180<=w && w<e && e<=180)) throw Error('Invalid '+city+' fixture');
    if (!local && (!env[prefix+'ID'] || !env[prefix+'BOX'] || !env[prefix+'Q'])) throw Error('External fixture required');
    const base = integer(city+'_BASE',1,1,8);
    const high = integer(city+'_HIGH',3,base+1,9);
    const peak = integer(city+'_PEAK',5,high+1,10);
    return {tenant,id,q,box,base,high,peak};
  });
  // Each phase starts after the previous target has been reached.
  const phases = {
    smoke:['smoke'], load:['baseline'],
    stress:['baseline','rise','high','fall','recovered'],
    spike:['baseline','spike','recovered'],
    'regional-isolation':['baseline','seoul-rise','seoul-high','seoul-spike','daejeon-rise','daejeon-high','recovered'],
    recovery:['baseline','high','recovered']
  }[name];
  const stages = regions.map((r,i) => phases.flatMap(phase => {
    const duration = seconds+'s';
    const ramp = phase==='rise' || phase==='fall' || phase===(i===0?'seoul-rise':'daejeon-rise');
    const surge = phase==='spike' || (i===0 && phase==='seoul-spike');
    const hold = phase==='high' || phase===(i===0?'seoul-high':'daejeon-high');
    const target = surge ? r.peak : hold || (ramp && phase!=='fall') ? r.high : r.base;
    if (ramp) return [{duration,target}];
    return [{duration:'0s',target},{duration,target}];
  }));
  return {url,name,seconds,timeout,pause,stop,regions,phases,stages};
}
