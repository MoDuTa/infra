import assert from 'node:assert/strict';
import {spawnSync} from 'node:child_process';
import {fileURLToPath} from 'node:url';

const probe = fileURLToPath(new URL('./probe.mjs', import.meta.url));
function run(mode) {
  return spawnSync(process.execPath, [probe, '--mock', mode], {encoding:'utf8', timeout:15000});
}
const normal = run('normal');
assert.equal(normal.status, 0, normal.stderr);
assert.equal(normal.stdout.match(/^MOCK .* OK$/gm)?.length, 6);
for (const [mode, reason] of Object.entries({
  swappedName:'unexpected tenantName', paused:'unexpected status',
  wrongGuide:'unexpected tenantGuide', badReturn:'returnAllowed',
  noReturnMap:'map unexpected hasReturnStation',
  noReturnSearch:'search unexpected hasReturnStation',
  noReturnDetail:'detail unexpected hasReturnStation',
  mixed:'mixed', empty:'unexpected fixture', zero:'unexpected fixture',
  http:'HTTP 503', malformed:'metadata', badQuery:'query', badRack:'detail detail'
})) {
  const result = run(mode);
  assert.equal(result.status, 1, mode);
  assert.ok(result.stderr.includes('Error: MOCK 001 ') && result.stderr.includes(reason), mode + result.stderr);
  console.log('Rejected', mode);
}
