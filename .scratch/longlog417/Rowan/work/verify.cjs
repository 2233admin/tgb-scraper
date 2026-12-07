// Run from the delivered work directory: node verify.cjs
// Optional argument: delivered work directory (when checking a read-only mirror).
const fs = require('node:fs');
const path = require('node:path');
const crypto = require('node:crypto');
const assert = require('node:assert/strict');
const work = path.resolve(process.argv[2] || '.');
const docs = path.join(work, 'docs');
const input = path.resolve(work, '../../input');
const repo = path.join(input, 'repo');
const text = f => fs.readFileSync(f, 'utf8');
const json = f => JSON.parse(text(f));
const matrix = text(path.join(docs, 'experience-matrix.md'));
const sha = 'ffe50e1f10d82f9068f51d96485c05ece2631eb1';
const manifest = json(path.join(input, 'source-manifest.json'));
assert.equal(manifest.commit, sha); assert(matrix.includes(sha));
// The Windows export may use CRLF. Hash its Git-normalized content, not a working-tree byte count.
for (const item of manifest.files) {
  const raw = fs.readFileSync(path.join(repo, item.path));
  const b = Buffer.from(raw.toString('utf8').replaceAll('\r\n','\n'));
  const blob = buf => crypto.createHash('sha1').update(`blob ${buf.length}\0`).update(buf).digest('hex');
  assert([blob(raw),blob(b)].includes(item.blob), item.path);
}
assert.equal(json(path.join(input,'original.json')).number,417);
const neighbors = json(path.join(input,'before-neighbors.json')).map(x=>x.number);
const idsInMatrix = new Set([...matrix.matchAll(/#(\d+)/g)].map(m=>Number(m[1])));
assert.deepEqual([...idsInMatrix].sort(),[417,...neighbors].sort());
const rows = matrix.split('\n').filter(l=>/^\| [SCTAPIFE]\d\d ·/.test(l));
assert.equal(new Set(rows.map(l=>l.slice(2,5))).size, rows.length);
assert.deepEqual([...matrix.matchAll(/^## [1-8]　([^：]+)/gm)].map(x=>x[1]),['空间','内容','时间','状态','感知','交互','反馈闭环','环境']);
const backlinks = new Map();
for (const row of rows) {
  const cells=row.split('|').slice(1,-1).map(x=>x.trim());
  assert.equal(cells.length,5,row); assert(cells.every(Boolean)); assert(/^(算|量|人判)(＋(量|人判))?$/.test(cells[1]),row);
  for(const [,id] of row.matchAll(/\[(G\d\d)\]\(issues\/\1\.md\)/g)) {
    if (!backlinks.has(id)) backlinks.set(id,[]); backlinks.get(id).push(cells[0].slice(0,3));
  }
}
const drafts=fs.readdirSync(path.join(docs,'issues')).sort();
assert.deepEqual(drafts,[...backlinks.keys()].sort().map(x=>x+'.md'));
let links=0;
for(const rel of ['experience-matrix.md',...drafts.map(f=>'issues/'+f)]) {
  const file=path.join(docs,rel), body=text(file);
  const definitions=new Map([...body.matchAll(/^\[([^\]]+)\]: (\S+)$/gm)].map(x=>[x[1],x[2]]));
  for(const [,key] of body.matchAll(/\[[^\]\n]+\]\[([^\]]+)\]/g)) assert(definitions.has(key),`${rel}: ${key}`);
  const targets=[...definitions.values(),...[...body.matchAll(/\[[^\]\n]+\]\(([^)]+)\)/g)].map(x=>x[1])];
  for(const target of targets){ assert(!/^(?:[a-z]+:|\/)/i.test(target)); assert(fs.statSync(path.resolve(path.dirname(file),target)).isFile(),target); links++; }
  if(rel.startsWith('issues/')) {
    const id=path.basename(rel,'.md'); assert(body.startsWith('# '+id)); assert(body.includes('父票：#417'));
    assert(body.includes('(../experience-matrix.md)')); assert((body.match(/^- \[ \]/gm)||[]).length>=2);
    for(const row of backlinks.get(id)) assert(body.includes(row),`${id} -> ${row}`);
  }
}
const audit=require(path.join(repo,'skill/scripts/interaction-audit.cjs'));
const mentioned=new Set([...rows.join('\n').matchAll(/audit\.[a-z-]+/g)].map(x=>x[0]));
for(const name of mentioned)assert(audit.AUDIT_CODES.includes(name),name);
const r=require(path.join(repo,'skill/tools/room-model/room-model.cjs'));
assert.equal(r.reserve([7,11,8]),11); assert.equal(r.innerRadius(16,4),12);
assert.equal(r.digitRoom(-0,999.96).low.minus,1); assert.deepEqual(r.digitRoom(-0,999.96).high,{digits:4,minus:0,separators:1,point:0});
assert.equal(r.insidePolygon({x:1,y:1},[{x:0,y:0},{x:5,y:0},{x:0,y:5}]),true); assert.equal(r.overshoot(1),0); assert(r.overshoot(0.5)>0.16 && r.overshoot(0.5)<0.17);
const f=require(path.join(repo,'skill/tools/product-feedback/product-feedback.cjs')); const session=f.createSession();
const probe=(type,value)=>f.signalToReport({type,value,component:'panel'},{session}).reason;
assert.equal(probe('inp',200),'below-threshold'); assert.equal(probe('inp',201),null); assert.equal(probe('inp',202),'repeat');
assert.equal(probe('cls',0.1),'below-threshold'); assert.equal(probe('cls',0.11),null);
assert.equal(f.signalToReport({type:'click-burst',component:'button',clicks:[{t:0,x:0,y:0},{t:500,x:0,y:0},{t:1000,x:30,y:0}]},{session}).reason,null);
assert.equal(f.validateErrorInfo({code:'x',cause:'x',impact:'x'}).ok,false);
console.log(`verified commit ${sha} (${manifest.files.length} manifest blobs), ${neighbors.length} neighbor IDs, 8 axes, ${rows.length} rows, ${drafts.length} reciprocal drafts, ${links} relative link targets, ${mentioned.size} registered audit names; room and feedback boundary examples passed. No browser or full-suite result.`);
