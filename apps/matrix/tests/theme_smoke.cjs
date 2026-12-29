const assert = require('node:assert/strict')
const vm = require('node:vm')
const source = require('node:fs').readFileSync(__dirname+'/../frontend/theme.js','utf8')
function boot(initial, blocked=false) {
  const elements = {}
  const node = () => ({children:[],style:{},append(child){this.children.push(child)},
    setAttribute(k,v){this[k]=v}, showModal(){this.open=true}, close(){this.open=false}})
  const get = id => elements[id] ||= node()
  const style = {setProperty(k,v){this[k]=v}}
  const root = {style,dataset:{}}
  const system = {matches:false,addEventListener(k,fn){this.change=fn}}
  const storage = {
    getItem(){if(blocked) throw Error(); return initial},
    setItem(k,v){if(blocked) throw Error(); initial=v}
  }
  vm.runInNewContext(source,{localStorage:storage,window:{matchMedia:()=>system},
    document:{documentElement:root,getElementById:get,createElement:node,addEventListener:(k,f)=>f()}})
  return {get,style,root,system,value:()=>initial}
}
function l(s) {
  const [r,g,b]=s.match(/\d+/g).map(n=>n/255).map(c=>c<=.04045?c/12.92:((c+.055)/1.055)**2.4)
  return .2126*r+.7152*g+.0722*b+.05
}
const {get,root,system,style,value}=boot('invalid')
get('appearance').onclick()
assert.equal(get('appearance-panel').open,true)
assert.equal(root.dataset.mode,'light')
system.matches=true
system.change()
assert.equal(root.dataset.mode,'dark')
const picker=get('theme-picker')
for (const index of [1,2]) {
  get('theme-modes').children[index].onclick()
  system.matches=index===1
  system.change()
  assert.equal(root.dataset.mode,index===1?'light':'dark')
  for(const button of get('theme-colors').children) {
    button.onclick()
    assert.equal(button['aria-pressed'],'true')
  }
  for (const color of ['#000000','#ffffff','#ffff00','#ff0000','#676767','#0000ff']) {
    picker.value=color
    picker.oninput()
    const a=l(style['--accent']), b=l(style['--tint'])
    assert.ok((index===1?b/a:a/b)>=4.5)
  }
}
assert.deepEqual(JSON.parse(value()),{mode:'dark',color:'#0000ff'})
assert.equal(boot(value()).get('theme-picker').value,'#0000ff')
get('theme-reset').onclick()
assert.equal(JSON.parse(value()).mode,'auto')
get('theme-done').onclick()
assert.equal(get('appearance-panel').open,false)
const limited=boot(null,true)
limited.get('theme-modes').children[2].onclick()
assert.equal(limited.root.dataset.mode,'dark')
assert.match(limited.get('theme-note').textContent,/仅本页/)
assert.equal(boot('{"mode":"dark","color":"url(bad)"}').root.dataset.mode,'light')
console.log('PASS theme modes, presets, contrast, persistence, reset, unavailable storage')
