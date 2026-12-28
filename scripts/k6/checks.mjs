import {stationId} from './config.mjs';

const text = x => typeof x === 'string' && x.trim().length > 0;
const nullable = x => x === null || text(x);
const flag = x => typeof x === 'boolean';
const guide = x => ['NORMAL','SUSPENDED_RETURN_ONLY','ENDED_RETURN_ONLY'].includes(x);
const date = x => text(x) && /^\d{4}-\d\d-\d\dT.*(Z|[+-]\d\d:\d\d)$/.test(x) && Number.isFinite(Date.parse(x));
const count = x => Number.isSafeInteger(x) && x >= 0;

function inventory(inv) {
  if (!inv) return false;
  const {status, availableCount:n, stockChangedAt:changed, appliedAt:applied} = inv;
  switch (status) {
    case 'INITIAL': return n===0 && changed===null && date(applied);
    case 'CURRENT': return count(n) && date(changed) && date(applied);
    case 'DELAYED': return n===null && changed===null && (applied===null || date(applied));
    case 'READ_FAILED': return n===null && changed===null && applied===null;
    default: return false;
  }
}

// Return a bounded reason, never response content.
export function validate(api, body, region) {
  const detail = api==='detail';
  const map = api==='map';
  const data = body?.data;
  const page = detail ? data : body?.page;
  if (!guide(page?.tenantGuide) || !flag(page.hasReturnStation)) return 'metadata';
  if (!detail) {
    if (!Array.isArray(data) || !count(page.size) || !page.size || data.length>page.size ||
        !nullable(page.nextCursor)) return 'page';
    if (map ? !['POINTS','CLUSTERS'].includes(page.mode) || page.nextCursor!==null :
        !flag(page.hasMore)) return 'page';
  }
  const clusters = map && page.mode==='CLUSTERS';
  if (clusters && (!data.length || data.length>400)) return 'cluster';
  const [s,w,n,e] = region.box;
  for (const row of detail ? [data] : data) {
    const lat = row?.latitude, lon = row?.longitude;
    if (!Number.isFinite(lat) || !Number.isFinite(lon) || Math.abs(lat)>90 || Math.abs(lon)>180) return 'coordinates';
    if (map && (lat<s || lat>n || lon<w || lon>e)) return 'bounds';
    if (clusters) {
      if (!count(row.stationCount) || !row.stationCount || Object.keys(row).length!==3) return 'cluster';
      continue;
    }
    if (row.tenantId!==region.tenant || !stationId(row.stationId,region.tenant)) return 'tenant';
    if (detail && row.stationId!==region.id) return 'station';
    if (!text(row.stationName) || !nullable(row.tenantName) || row.tenantGuide!==page.tenantGuide ||
        !flag(row.returnAllowed) || !['OPERATING','PAUSED'].includes(row.status)) return 'station';
    if (!inventory(row.inventory)) return 'inventory';
    if (detail && (!text(row.address) || !count(row.rackCount) || !nullable(row.operatingHours) ||
        !nullable(row.closedDays))) return 'detail';
  }
  return 'ok';
}
