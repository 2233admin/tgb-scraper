// From the delivered work directory: node verify.mjs (no dependencies).
// When validating an isolated staging tree, set ISSUE417_INPUT to the supplied input directory.
import assert from 'node:assert/strict';
import {readFileSync, existsSync, readdirSync} from 'node:fs';
import {resolve, dirname, relative, join, sep} from 'node:path';
import {fileURLToPath} from 'node:url';
import {createHash} from 'node:crypto';
const work = dirname(fileURLToPath(import.meta.url));
const input = resolve(process.env.ISSUE417_INPUT || join(work, '../../input'));
const read = p => readFileSync(p, 'utf8');
const json = name => JSON.parse(read(join(input, name)));
const matrix = read(join(work, 'docs/matrix.md'));
const manifest = json('source-manifest.json');
assert.equal(manifest.commit,'ffe50e1f10d82f9068f51d96485c05ece2631eb1');
assert.ok(matrix.includes(manifest.commit));
for (const {path,blob,bytes} of manifest.files) {
  const data = readFileSync(join(input,'repo',path));
  assert.equal(data.length, bytes, path);
  assert.equal(createHash('sha1').update(`blob ${bytes}\0`).update(data).digest('hex'), blob, path);
}
assert.equal(json('original.json').number,417);
const evidence = read(join(work,'docs/evidence.md'));
for (const {number} of json('before-neighbors.json')) assert.ok(evidence.includes(`| #${number} |`));
const axes = [...matrix.matchAll(/^## [一二三四五六七八]、([^：]+)：?/gm)].map(m=>m[1].split('\n')[0]);
assert.deepEqual(axes,['空间','内容','时间','状态','感知','交互','反馈闭环','环境']);
const rows = matrix.split('\n').filter(l=>/^\| [SCTDPIFE]\d\d \|/.test(l));
const ids = new Set(), linked = new Set();
for (const line of rows) {
  const cells = line.slice(1,-1).split('|').map(x=>x.trim());
  assert.equal(cells.length,6,line); assert.ok(cells.every(Boolean),line);
  const [id,,method,,,disposition] = cells;
  assert.ok(!ids.has(id),id); ids.add(id);
  assert.match(method,/^(算|量|人判)(→(算|量|人判))*$/);
  for (const [,g] of disposition.matchAll(/\(gaps\/(G\d\d)\.md\)/g)) {
    assert.ok(!linked.has(g),g); linked.add(g);
    const draft = read(join(work,`docs/gaps/${g}.md`));
    for(const s of [`# ${g}｜`,'父票：#417',`矩阵 ${id}`,'未发布','缺什么','最小改动','验收']) assert.ok(draft.includes(s),`${g}: ${s}`);
  }
}
const drafts = readdirSync(join(work,'docs/gaps')).sort();
assert.deepEqual(drafts, [...linked].map(x=>x+'.md').sort());
const audit = read(join(input,'repo/skill/scripts/interaction-audit.cjs'));
const registry = new Set(audit.match(/const AUDIT_CODES = Object.freeze\(\[([\s\S]*?)\]\)/)[1].match(/audit\.[a-z-]+/g));
const cited = new Set(matrix.match(/audit\.[a-z][a-z-]*/g));
for (const code of cited) assert.ok(registry.has(code),code);
const docs = ['matrix.md','evidence.md',...drafts.map(f=>'gaps/'+f)];
let links = 0;
for (const doc of docs) {
  const f=join(work,'docs',doc);
  for (const [,href] of read(f).matchAll(/\]\(([^)]+)\)/g)) {
    assert.doesNotMatch(href,/^(\/|[A-Za-z]+:)/);
    const dest=resolve(dirname(f),href), logicalInput=resolve(work,'../../input');
    const target=dest.startsWith(logicalInput+sep)?join(input,relative(logicalInput,dest)):dest;
    assert.ok(existsSync(target),`${doc}: ${href}`); links++;
  }
}
const digest=createHash('sha256');
for (const f of docs.sort()) digest.update(f+'\0').update(readFileSync(join(work,'docs',f))).update('\0');
console.log(`axes=${axes.length} rows=${ids.size} drafts=${drafts.length} links=${links} registered_audits_cited=${cited.size} manifest_blobs_verified=${manifest.files.length} docs_sha256=${digest.digest('hex')}`);
