/* Unit test the actual frontend's escaping utilities without external dependencies. */
const vm = require('node:vm');
const fs = require('node:fs');
const assert = require('node:assert/strict');
const path = require('node:path');
const code = fs.readFileSync(path.join(__dirname,'../frontend/app.js'),'utf8');
const stub = {addEventListener(){}, classList:{toggle(){}}};
const ctx = {document:{querySelector:()=>stub,querySelectorAll:()=>[],addEventListener(){}},console};
vm.createContext(ctx);
vm.runInContext(code,ctx);
const payload = '<img src=x onerror="alert(1)">\'&';
assert.equal(ctx.escapeHTML(payload),'&lt;img src=x onerror=&quot;alert(1)&quot;&gt;&#39;&amp;');
assert(!ctx.renderMarkdown('**'+payload+'**').includes('<img'));
assert(!ctx.renderMarkdown('<script>alert(1)</script>').includes('<script>'));
assert(!code.includes('onclick='));
console.log('Frontend escaping and CSP-compatible event handlers: passed');
