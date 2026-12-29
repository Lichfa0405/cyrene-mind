const assert=require('node:assert/strict')
const vm=require('node:vm')
const fs=require('node:fs')
class Node {
  children=[]
  isConnected=true
  append(child){this.children.push(child)}
  replaceChildren(){this.children=[]}
  setAttribute(k,v){this[k]=v}
  focus(){}
  set innerHTML(_){throw Error('Use textContent')}
  get text(){return [this.textContent,...this.children.map(x=>x.text)].join(' ')}
}
const window={}
const root=new Node()
let status=200, reloads=0, hold
const payload={ok:true,demo:true,counts:{review:1,queued:1},items:[
  {label:'demo-1',source:'panel',kind:'think',status:'review',started:'2026-01-01T00:00:00Z',ended:'2026-01-01T00:01:05Z',reason:'dispatch_result_unknown',
   attempts:[{number:1,status:'review',archive:'interrupted'}]},
  {label:'demo-2',source:'panel',kind:'probe',status:'queued',attempts:[]}]}
let result=payload
const fetch=async (url,opts)=>{
  assert.equal(url,'/matrix/api/thinker/activity')
  assert.equal(opts.cache,'no-store')
  if(hold)await hold
  return {status,ok:status===200,json:async()=>result}
}
vm.runInNewContext(fs.readFileSync(__dirname+'/../frontend/thinker.js','utf8'),{
  window,fetch,document:{createElement:()=>new Node()},AbortController,location:{reload(){reloads++}}
})
const tick=()=>new Promise(resolve=>setImmediate(resolve))
async function main(){
  const stop=window.mountThinker(root)
  await tick()
  const [,note,filters,refine,list]=root.children[0].children
  assert.match(note.text,/合成演示/)
  assert.match(list.text,/运行档案 · 已中断/)
  assert.match(list.text,/避免重复提交/)
  filters.children[3].onclick()
  assert.equal(list.children.length,1)
  assert.match(list.text,/耗时 1 分 5 秒/)
  const choose=value=>{
    const select=refine.children[0].children[0]
    select.value=value
    select.onchange()
  }
  choose('timed_out')
  assert.match(refine.text,/超过宿主设定/)
  assert.match(list.text,/没有符合/)
  choose('review')
  const job=list.children[0]
  job.open=true
  job.ontoggle()
  await stop.refresh()
  assert.equal(list.children[0].open,true)
  filters.children[0].onclick()
  assert.match(list.text,/暂无执行尝试/)
  result={ok:true,counts:{running:1},generated_at:'2026-01-01T00:00:12Z',
    items:[{...payload.items[0],status:'running',ended:null}]}
  await stop.refresh()
  assert.match(list.text,/截至快照已运行 12 秒/)
  result.generated_at='2025-01-01T00:00:00Z'
  await stop.refresh()
  assert.doesNotMatch(list.text,/已运行|耗时/)
  result={ok:true,counts:{},items:[]}
  await stop.refresh()
  assert.match(list.text,/暂无调度任务/)
  result=payload
  await stop.refresh()
  status=503
  await stop.refresh()
  assert.match(note.text,/不可用/)
  assert.equal(list.children.length,0)
  status=403
  await stop.refresh()
  assert.equal(reloads,1)
  assert.equal(root.children.length,0)
  status=200
  let done
  hold=new Promise(resolve=>{done=resolve})
  const leave=window.mountThinker(root)
  leave()
  done()
  await tick()
  assert.equal(root.children.length,0)
  console.log('PASS thinker state, attempts, filters, refresh, empty, unavailable, revoke, navigation')
}
main().catch(e=>{console.error(e);process.exitCode=1})
