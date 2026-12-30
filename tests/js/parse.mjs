// Parse every page script as an ES module, the way the browser loads it. `node --check file.js` passes files with syntax errors
// that a browser rejects (a ${...} inside a plain '...' string broke three features on 29 Dec 2026).
//   docker run --rm -v $PWD:/w:ro -w /w node:22-alpine node tests/js/parse.mjs
import { readdirSync } from 'node:fs';
import { execFileSync } from 'node:child_process';
const files = ['static', 'static/features'].flatMap(d => readdirSync(d).filter(f => f.endsWith('.js')).map(f => `${d}/${f}`));
let bad = 0;
for (const f of files) {
  try { execFileSync('sh', ['-c', `node --input-type=module --check < ${f}`], { stdio: 'pipe' }); }
  catch (e) { bad++; console.log('BAD', f, String(e.stderr).split('\n').slice(0, 5).join(' | ')); }
}
console.log(bad ? `${bad} of ${files.length} broken` : `all ${files.length} parse`);
process.exit(bad ? 1 : 0);
