import http from 'node:http';
import {readFileSync} from 'node:fs';
import {setTimeout as sleep} from 'node:timers/promises';
import {validate} from '../../scripts/k6/checks.mjs';

function get(url, tenant, simulated) {
  const headers = {'X-Tenant-ID': tenant};
  if (!simulated) {
    headers['X-Internal-Service'] = 'gateway';
    headers['X-Internal-Token'] = 'local-gateway-central';
  }
  return new Promise((resolve, reject) => {
    const req = http.get(url, {headers}, res => {
      let body = '';
      res.setEncoding('utf8');
      res.on('data', chunk => { body += chunk; });
      res.on('error', reject);
      res.on('end', () => {
        if (res.statusCode !== 200) return reject(Error('HTTP ' + res.statusCode));
        try { resolve(JSON.parse(body)); } catch { reject(Error('invalid JSON')); }
      });
    });
    req.setTimeout(5000, () => req.destroy(Error('timeout')));
    req.on('error', reject);
  });
}

async function check(city, port, stock, guide = "NORMAL") {
  const file = new URL('../../scripts/k6/' + city + '.json', import.meta.url);
  const {tenant, stationId:id, south, west, north, east, q} = JSON.parse(readFileSync(file));
  const base = port ? 'http://127.0.0.1:' + port + '/api' : 'http://' + city + ':8080';
  const prefix = (port ? 'MOCK' : 'STATION') + ' ' + tenant;
  if (!port) {
    const deadline = Date.now() + 120000;
    while (true) {
      try {
        const health = await get(base + '/actuator/health/readiness', tenant, false);
        if (health.status === 'UP') break;
      } catch (err) {
        if (Date.now() >= deadline) throw Error(prefix + ' readiness ' + err.message);
      }
      if (Date.now() >= deadline) throw Error(prefix + ' not ready');
      await sleep(2000);
    }
  }
  const paths = {
    map: 'maps?' + new URLSearchParams({south, west, north, east}),
    search: 'searches?q=' + encodeURIComponent(q),
    detail: 'stations/' + id
  };
  for (const [api, path] of Object.entries(paths)) {
    const label = prefix + ' ' + api;
    const body = await get(base + '/station/' + path, tenant, !!port)
      .catch(err => { throw Error(label + ' ' + err.message); });
    const reason = validate(api, body, {tenant, id, q, box:[south,west,north,east]});
    if (reason !== 'ok') throw Error(label + ' ' + reason);
    const metadata = api === 'detail' ? body.data : body.page;
    if (metadata.hasReturnStation !== true) throw Error(label + ' unexpected hasReturnStation');
    const rows = api === 'detail' ? [body.data] : body.data;
    const expected = {
      tenantName: tenant === '001' ? '서울' : '대전',
      status: 'OPERATING', tenantGuide: guide, returnAllowed: true
    };
    for (const row of rows) {
      for (const [field, value] of Object.entries(expected)) {
        if (row[field] !== value) throw Error(label + ' unexpected ' + field);
      }
    }
    if (rows.length !== 1 || rows[0].stationId !== id ||
        rows[0].stationName !== q + ' 시험소' ||
        rows[0].inventory?.availableCount !== (stock ?? (tenant === '001' ? 4 : 2))) {
      throw Error(label + ' unexpected fixture');
    }
    console.log(label + ' OK');
  }
}

if (process.argv[2] === '--inventory') {
  const phase = process.argv[3];
  if (!['initial', 'decrease', 'restore', 'paused', 'active'].includes(phase)) throw Error('Unknown phase');
  await check('seoul', undefined, phase === 'decrease' ? 4 : 5,
    phase === 'paused' ? 'SUSPENDED_RETURN_ONLY' : 'NORMAL');
  await check('daejeon', undefined, 5);
} else if (process.argv[2] === '--mock') {
  const {mock} = await import('../../scripts/k6/mock.mjs');
  const server = mock(process.argv[3]);
  await new Promise(resolve => server.listen(0, '127.0.0.1', resolve));
  try {
    for (const city of ['seoul','daejeon']) await check(city, server.address().port);
  } finally { server.close(); }
} else {
  for (const city of ['seoul','daejeon']) await check(city);
}
