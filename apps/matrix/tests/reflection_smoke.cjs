const assert=require('node:assert/strict')
const fs=require('node:fs')
const vm=require('node:vm')
const window={}
let reloads=0,status=200,hold
const select={},button={setAttribute(k,v){this[k]=v}},groups={}
const root={querySelector:key=>({'select':select,'button':button,'.rf-groups':groups})[key],
  replaceChildren(){this.innerHTML=''}}
let payload={ok:true,status:'available',control:'stopped',demo:true,batch_total:2,
  groups:[{review:'pending',category:'preference',risk:'low',count:3},
          {review:'hold',category:'relationship_change',risk:'high',count:1}],
  batches:[{state:'candidate_stored',calls:1},{state:'<script>',calls:null}]}
const fetch=async (url,opts)=>{
  assert.equal(url,'/matrix/api/reflection/activity')
  assert.equal(opts.cache,'no-store')
  if(hold)await hold
  return {status,ok:status===200,json:async()=>payload}
}
vm.runInNewContext(fs.readFileSync(require.resolve('../frontend/reflection.js'),'utf8'),
  {window,fetch,AbortController,location:{reload:()=>reloads++}})
;(async()=>{
  const dispose=window.mountReflection(root)
  await new Promise(resolve=>setImmediate(resolve))
  assert.match(root.innerHTML,/自动反思 · 已停止/)
  assert.match(root.innerHTML,/合成演示/)
  assert.doesNotMatch(root.innerHTML,/<script>/)
  assert.match(groups.innerHTML,/共 4 条/)
  button.onclick()
  assert.match(groups.innerHTML,/共 1 条/)
  assert.doesNotMatch(groups.innerHTML,/偏好/)
  select.value='pending';select.onchange()
  await dispose.refresh()
  assert.match(groups.innerHTML,/没有符合筛选条件/)
  button.onclick()
  assert.match(groups.innerHTML,/共 3 条/)
  payload={...payload,groups:[],batches:[]}
  await dispose.refresh()
  assert.match(groups.innerHTML,/暂无候选/)
  assert.match(root.innerHTML,/暂无自动反思批次/)
  payload={ok:true,status:'uninitialized'}
  await dispose.refresh()
  assert.match(root.innerHTML,/尚未初始化/)
  status=503;await dispose.refresh()
  assert.match(root.innerHTML,/暂不可用/)
  status=403;await dispose.refresh()
  assert.equal(reloads,1);assert.equal(root.innerHTML,'')
  let release
  status=200;hold=new Promise(resolve=>{release=resolve})
  const pending=dispose.refresh()
  dispose();release();await pending
  assert.equal(root.innerHTML,'')
  console.log('PASS reflection metadata, filtering, empty, unavailable, revoke, navigation')
})().catch(e=>{console.error(e);process.exitCode=1})
