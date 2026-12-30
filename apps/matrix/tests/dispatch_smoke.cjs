const assert=require('node:assert/strict')
const fs=require('node:fs')
const vm=require('node:vm')
const window={}
const list={},count={}
const buttons=['all','active','queue','review','closed','attention'].map(ad=>({
  dataset:{ad},setAttribute(k,v){this[k]=v}
}))
const root={querySelector:key=>key==='.ad-list'?list:count,querySelectorAll:()=>buttons,
  replaceChildren(){this.innerHTML=''}}
let status=200,hold,reloads=0
const snapshot={ok:true,read_only:true,status:'available',demo:true,
  agents:[{state:'online',tag:'123456789a',kind:'pull'},{state:'<script>',tag:'<script>',kind:'<script>'}],
  counts:{queue:0,attention:1,review:1,closed:0,active:1},
  groups:{queue:[],attention:[{state:'unknown',tag:'<script>'}],review:[{state:'awaiting_review',received:true}],
    active:[{state:'running',delivery:'queued'}],closed:[]}}
let payload=snapshot
const fetch=async(url,opts)=>{
  assert.equal(url,'/matrix/api/dispatch/activity')
  assert.equal(opts.cache,'no-store')
  if(hold)await hold
  return {status,ok:status===200,json:async()=>payload}
}
vm.runInNewContext(fs.readFileSync(require.resolve('../frontend/dispatch.js'),'utf8'),
  {window,fetch,AbortController,location:{reload:()=>reloads++}})
;(async()=>{
  const dispose=window.mountDispatch(root)
  await new Promise(resolve=>setImmediate(resolve))
  assert.match(root.innerHTML,/合成演示/)
  assert.match(list.innerHTML,/等待领取/)
  assert.match(list.innerHTML,/勿重复派发/)
  assert.doesNotMatch(root.innerHTML+list.innerHTML,/<script>/)
  buttons[3].onclick()
  assert.match(list.innerHTML,/已收回执/)
  assert.doesNotMatch(list.innerHTML,/等待领取/)
  await dispose.refresh()
  assert.equal(buttons[3]['aria-pressed'],'true')
  buttons[2].onclick()
  assert.match(list.innerHTML,/暂无符合/)
  status=503
  await dispose.refresh()
  assert.match(root.innerHTML,/不可用/)
  status=200
  payload={ok:true,read_only:true,status:'not_configured'}
  await dispose.refresh()
  assert.match(root.innerHTML,/尚未接入/)
  status=403
  await dispose.refresh()
  assert.equal(root.innerHTML,'')
  assert.equal(reloads,1)
  status=200
  payload=snapshot
  let finish
  hold=new Promise(r=>{finish=r})
  const pending=dispose.refresh()
  dispose();finish();await pending
  assert.equal(root.innerHTML,'')
  console.log('PASS dispatch view, filtering, recovery, revocation, disposed request')
})().catch(e=>{console.error(e);process.exitCode=1})
