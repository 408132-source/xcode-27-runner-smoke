// Offline DOM contract against the actual injected script. No live GitHub session.
const fs = require('fs'), vm = require('vm'), assert = require('assert');
const src = fs.readFileSync(__dirname + '/../../Agent/BrowserUse/BrowserUseManager.swift','utf8');
const code = src.split('func githubCompatibilityScript()')[1].split('#"""')[1].split('"""#')[0];
function page(hostname,protocol='https:') {
  const handlers = {}, styles = {}, timers = [], attrs={};
  const document = {documentElement:null,addEventListener(k,f){handlers[k]=f},getElementById(k){return styles[k]},createElement(){return {}}};
  const root = {appendChild(s){ styles[s.id]=s; }, setAttribute(k,v){attrs[k]=v},getAttribute(k){return attrs[k]}};
  const history={pushState(){return 11},replaceState(){return 16}};
  const win={location:{hostname,protocol},document,history,addEventListener(k,f){handlers[k]=f},setTimeout(f){timers.push(f)},MutationObserver:class { constructor(fn){this.fn=fn} observe(el){assert.strictEqual(el,document); handlers.mutation=this.fn} }};
  win.window=win; vm.runInNewContext(code,win);
  return {styles, document, root, history, attrs, handlers, timers,flush(){while(timers.length) timers.shift()()}};
}
for (const [domain,scheme] of [['github.com.example'],['gist.github.com'],['github.com','http:'],['example.org']]) assert.deepStrictEqual(page(domain,scheme).handlers,{});
for(const domain of ['github.com','www.github.com']) {
  const p=page(domain); p.document.documentElement=p.root;
  p.handlers.DOMContentLoaded(); p.flush(); const key='minis-github-compat-style';
  assert.equal(p.attrs['data-minis-github-compat'],'1'); assert.ok(p.styles[key].textContent.includes('avatar-button'));
  delete p.styles[key]; p.handlers.mutation(); p.handlers.mutation(); assert.equal(p.timers.length,1); p.flush(); assert.ok(p.styles[key]);
  assert.equal(p.history.pushState(),11); assert.equal(p.history.replaceState(),16); p.handlers.popstate(); p.flush();
  p.handlers.click({target:{closest:()=>null}}); assert.equal(p.timers.length,0);
  p.handlers.click({target:{closest:()=>({})}}); assert.equal(p.timers.length,1); p.flush(); assert.equal(Object.keys(p.styles).length,1);
}
console.log('PASS GitHub JS: 4 ignored origins + 2 DOM/SPA/avatar fixtures');
