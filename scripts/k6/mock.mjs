import http from 'node:http';
import {readFileSync} from 'node:fs';
import {pathToFileURL} from 'node:url';

const fixtures = ['seoul','daejeon'].map(city=>JSON.parse(readFileSync(new URL(city+'.json',import.meta.url))));
const at = '2027-01-01T09:00:00+09:00';

export function mock(mode='normal') {
  let seoulRequests=0;
  return http.createServer((req,res)=>{
    const url = new URL(req.url,'http://127.0.0.1');
    const f = fixtures.find(x=>x.tenant===req.headers['x-tenant-id']);
    const send = (code,data) => {
      res.writeHead(code,{'Content-Type':'application/json'});
      res.end(JSON.stringify(data));
    };
    if (!f || req.method!=='GET') return send(400,{});
    const map = url.pathname==='/api/station/maps';
    const search = url.pathname==='/api/station/searches';
    const detail = url.pathname==='/api/station/stations/'+f.stationId;
    if (!map && !search && !detail) return send(404,{});
    if (map && !['south','west','north','east'].every(k=>url.searchParams.get(k)===String(f[k])) ||
        search && url.searchParams.get('q')!==f.q) return send(400,{});
    if (mode==='http') return send(503,{});
    if (mode==='timeout') return setTimeout(()=>send(200,{}),400);
    if (mode==='malformed') return send(200,{data:'bad'});
    const mixedOnce = mode==='mixedOnce' && f.tenant==='001' && ++seoulRequests===11;
    const city = mode==='mixed' || mixedOnce ? fixtures.find(x=>x!==f) : f;
    const inventory = {status:'CURRENT',availableCount:city.tenant==='001'?4:2,stockChangedAt:at,appliedAt:at};
    if (mode==='zero') inventory.availableCount=0;
    if (mode==='initial') Object.assign(inventory,{status:'INITIAL',availableCount:0,stockChangedAt:null});
    if (['delayed','failed','badStock'].includes(mode)) Object.assign(inventory,{
      status:mode==='failed'?'READ_FAILED':'DELAYED',availableCount:mode==='badStock'?0:null,
      stockChangedAt:null,appliedAt:mode==='failed'?null:at
    });
    const coords = {latitude:(city.south+city.north)/2,longitude:(city.west+city.east)/2};
    const row = {...coords,stationId:city.stationId,stationName:city.q+' 시험소',
      tenantId:city.tenant,tenantName:city.tenant==='001'?'서울':'대전',tenantGuide:'NORMAL',
      returnAllowed:true,status:'OPERATING',inventory};
    if (mode==='swappedName') row.tenantName=city.tenant==='001'?'대전':'서울';
    if (mode==='wrongGuide') row.tenantGuide='SUSPENDED_RETURN_ONLY';
    if (mode==='paused' || mode==='badReturn') {
      row.status='PAUSED';
      row.returnAllowed=mode==='badReturn';
    }
    if (mode==='badQuery' && search) row.stationName='무관한 이름';
    if (detail) return send(200,{data:{...row,address:'합성 주소',rackCount:mode==='badRack'?0:10,
      hasReturnStation:mode!=='noReturnDetail',operatingHours:null,closedDays:null}});
    const cluster = map && ['clusters','badCluster'].includes(mode);
    const page = {nextCursor:null,size:500,tenantGuide:row.tenantGuide,hasReturnStation:mode!==(map?'noReturnMap':'noReturnSearch'),
      ...(map?{mode:cluster?'CLUSTERS':'POINTS'}:{hasMore:false})};
    if (cluster && mode!=='badCluster') page.size=400;
    if (search && mode==='badSize') page.size=400;
    if (search && mode==='badCursor') page.nextCursor='unexpected';
    send(200,{data:mode==='empty'?[]:cluster?[{...coords,stationCount:501}]:[row],page});
  });
}

if (process.argv[1] && import.meta.url===pathToFileURL(process.argv[1]).href) {
  mock().listen(8765,'127.0.0.1',()=>console.log('Mock: http://127.0.0.1:8765'));
}
