// Run from apps/matrix with node tests/smoke.cjs
const fs = require("node:fs"), vm = require("node:vm"), assert = require("node:assert/strict");
const nodes = {}, handlers = {};
function node(selector) {
  return nodes[selector] ||= {
    innerHTML: "", value: "", classList: {remove(){}, toggle(){}},
    close(){this.open=false}, showModal(){this.open=true}, focus(){},
    click(){handlers.download=this.download}
  };
}
const document = {
  querySelector:node,querySelectorAll:()=>[],createElement:node,
  addEventListener:(name,fn)=>handlers[name]=fn
};
const ctx = vm.createContext({document,location:{hash:"#home"},window:{scrollTo(){},addEventListener(){}},Blob,URL,setTimeout:f=>f()});
for(const name of ["snapshot","landscape","matrix"]) {
  vm.runInContext(fs.readFileSync("frontend/"+name+".js","utf8"),ctx);
}
const run=code=>vm.runInContext(code,ctx);
assert.equal(run("d.first.reduce((a,b)=>a+b)===total"),true);
assert.ok(node("main").innerHTML.includes(run("fmt(count)")));
assert.ok(node("main").innerHTML.includes(run("pct(d.metrics[1])")));
for (const id of run("Object.keys(pages)")) {
  ctx.location.hash="#"+id;
  run("render()");
  assert.ok(node("main").innerHTML.includes(run("pages['"+id+"']")));
  assert.doesNotMatch(node("main").innerHTML,/NaN|undefined/);
}
ctx.location.hash="#flag";run("render();fill('next')");
assert.match(node("#results").innerHTML,/03B/);
assert.doesNotMatch(node("#results").innerHTML,/03A/);
ctx.location.hash="#alert";run("render();fill('P0')");
assert.equal((node("#results").innerHTML.match(/class="item"/g)||[]).length,3);
run("search()");
node("input").value="03A";node("input").oninput();
assert.match(node("#matches").innerHTML,/复查/);
for(const key of ["s5","i1","m6"])run("detail('"+key+"')");
assert.ok(node("#popup").innerHTML.includes(run("pct(...d.multi)")));
handlers.click({target:{closest:()=>({dataset:{},id:"download",matches:()=>false})}});
assert.match(handlers.download,/\.json$/);
console.log("PASS: seven views, totals, filters, search, detail dialogs and export trigger");
