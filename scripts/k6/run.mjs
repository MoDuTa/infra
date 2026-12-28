import {spawn} from 'node:child_process';
import {mkdirSync,readFileSync,writeFileSync,rmSync,existsSync} from 'node:fs';
import {fileURLToPath,pathToFileURL} from 'node:url';
import {once} from 'node:events';
import {config} from './config.mjs';
import {report} from './report.mjs';

const dir=fileURLToPath(new URL('.',import.meta.url));
const bin=process.env.K6_BIN || (existsSync(dir+'.tools/k6-v2.4.0-windows-amd64/k6.exe')
  ?dir+'.tools/k6-v2.4.0-windows-amd64/k6.exe':'k6');
const fixtures=['seoul','daejeon'].map(x=>JSON.parse(readFileSync(dir+x+'.json')));
export async function run(name,env,tag='') {
  const cfg=config(env,name,fixtures);
  const start=Date.now();
  const stem='results/'+start+'-'+name+tag;
  mkdirSync(dir+'results',{recursive:true});
  const raw=stem+'.ndjson';
  const args=['run','--quiet','--no-usage-report','--no-color','--address=','--log-output=none',
    '--out','json='+raw,'-e','MODE='+name];
  for (const [k,v] of Object.entries(env)) if (k.startsWith('STN_')) args.push('-e',k+'='+v);
  args.push('station.js');
  const clean={};
  for (const k of ['PATH','SystemRoot','TEMP','TMP','HOME','USERPROFILE']) if (process.env[k]) clean[k]=process.env[k];
  const child=spawn(bin,args,{cwd:dir,stdio:['ignore','ignore','inherit'],env:clean});
  const stop=()=>child.kill();
  process.once('SIGINT',stop);
  const timer=setTimeout(stop, (cfg.seconds*cfg.phases.length+35)*1000);
  try {
    const [code]=await once(child,'exit');
    const result=await report(dir+raw,cfg,start,Date.now(),code);
    writeFileSync(dir+stem+'.json',JSON.stringify(result,null,2)+'\n');
    console.log(stem+'.json',code,result.reasons);
    if (!tag) {
      console.table(Object.fromEntries(Object.entries(result.metrics).filter(([k])=>k.endsWith('/all'))));
      if (result.missing.length) console.error('Missing groups:',result.missing);
    }
    return result;
  } finally {
    clearTimeout(timer);
    process.off('SIGINT',stop);
    rmSync(dir+raw,{force:true});
  }
}
if (process.argv[1] && import.meta.url===pathToFileURL(process.argv[1]).href) {
  if (process.argv.length!==3) throw Error('Usage: node run.mjs <scenario>');
  const r=await run(process.argv[2],process.env);
  if (r.exitCode!==0 || r.missing.length) process.exitCode=1;
}
