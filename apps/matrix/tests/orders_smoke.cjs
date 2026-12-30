// Real loopback HTTP + SQLite + production orders.js, with a minimal DOM for Node.
const fs=require('node:fs')
const os=require('node:os')
const path=require('node:path')
const vm=require('node:vm')
const {once}=require('node:events')
const {spawn,execFileSync}=require('node:child_process')
const assert=require('node:assert/strict')
class Element{
  constructor(tag){this.tag=tag;this.children=[];this.text='';this.className=''}
  set textContent(v){this.text=String(v);this.children=[]}
  get textContent(){return this.text+this.children.map(c=>c.textContent).join('')}
  set innerHTML(_){throw Error('unexpected HTML interpolation')}
  get value(){return this.selected??this.children[0]?.value??''}
  set value(v){this.selected=v}
  get selectedOptions(){return this.children.filter(c=>c.value===this.value)}
  append(...items){for(const item of items){item.parent=this;this.children.push(item)}}
  replaceChildren(...items){this.children=[];delete this.selected;this.append(...items)}
  nodes(){return [this,...this.children.flatMap(c=>c.nodes())]}
  querySelectorAll(tags){return this.nodes().filter(n=>tags.split(',').includes(n.tag))}
  showModal(){this.open=true}
  close(){this.open=false;this.onclose?.()}
  remove(){this.parent.children=this.parent.children.filter(c=>c!==this)}
  setAttribute(k,v){this[k]=v}
  reportValidity(){return true}
  focus(){}
}
const root=new Element('body')
const document={body:root,createElement:t=>new Element(t)}
async function wait(check){
  for(let i=0;i<200;i++){
    const val=check()
    if(val)return val
    await new Promise(r=>setTimeout(r,10))
  }
  throw Error('Timed out: '+root.textContent.slice(0,250))
}
async function click(text){
  const b=await wait(()=>root.nodes().find(n=>n.tag==='button'&&!n.disabled&&
    (n.textContent===text||n.className==='ord-item'&&n.textContent.startsWith(text))))
  if(b.type==='submit')b.parent.parent.onsubmit({preventDefault(){}})
  else b.onclick()
}
function field(label){
  const input=root.nodes().find(n=>n.tag==='label'&&n.text===label).children[0]
  return input
}
async function detail(title){
  await click(title)
  await wait(()=>root.textContent.includes('任务详情'))
}
async function confirm(name){
  await click('确认'+name)
  await wait(()=>root.textContent.includes('操作已提交'))
}
async function smoke(){
  const temp=fs.mkdtempSync(path.join(os.tmpdir(),'b03-'))
  const cwd=path.resolve(__dirname,'..')
  const demo=path.join(temp,'demo')
  const env={HOME:temp,PATH:process.env.PATH,PYTHONPATH:process.env.MATRIX_B03_COMPONENTS||path.resolve(cwd,'../../components'),
    MATRIX_COOKIE_SECURE:'1',MATRIX_DISPATCH_CONTROL_DIR:path.join(demo,'work-orders')}
  let proc,dispose
  try{
    execFileSync('python3',['docs/make_orders_demo.py',demo],{cwd,env})
    proc=spawn('python3',['backend/server.py','--host','127.0.0.1','--port','0',
      '--prod-config',path.join(demo,'demo.json'),'--db-dir',path.join(demo,'data'),
      '--token-file',path.join(temp,'token')],{cwd,env,stdio:['ignore','pipe','inherit']})
    const [line]=await once(proc.stdout,'data',{signal:AbortSignal.timeout(10000)})
    const origin=String(line).match(/http:\/\/127\.0\.0\.1:\d+/)?.[0]
    assert.ok(origin)
    const login=await fetch(origin+'/matrix/auth/login',{method:'POST',redirect:'manual',headers:{Origin:origin},
      body:new URLSearchParams({token:fs.readFileSync(path.join(temp,'token'),'utf8').trim()})})
    const cookie=login.headers.get('set-cookie').split(';')[0]
    let reloads=0,refreshes=0
    const window={}
    const api=(p,opts)=>{
      assert.equal(p,'/matrix/api/dispatch/desk')
      assert.equal(opts.cache,'no-store')
      return fetch(origin+p,{...opts,headers:{...opts.headers,Origin:origin,Cookie:cookie}})
    }
    vm.runInNewContext(fs.readFileSync(path.join(cwd,'frontend/orders.js'),'utf8'),
      {document,window,crypto:require('node:crypto'),setInterval,clearInterval,AbortController,
       location:{reload:()=>reloads++},fetch:api})
    dispose=window.mountOrders(root,()=>refreshes++)
    await click('管理任务')
    await detail('样例评审 1')
    assert.match(root.textContent,/<b>纯文本<\/b>/)
    await click('审核通过')
    await confirm('审核通过')
    assert.match(root.textContent,/已完成/)
    await detail('样例评审 2')
    await click('退回返工')
    field('返工原因').value='核对来源'
    await click('核对退回返工')
    await confirm('退回返工')
    assert.match(root.textContent,/等待返工/)
    await click('新建任务')
    field('标题').value='新任务'
    field('执行器短编号').value=field('执行器短编号').children[1].value
    field('评审材料或待检查的 Python 源码').value='<img src=x>'
    await click('核对任务')
    await confirm('创建任务')
    await detail('新任务')
    assert.match(root.textContent,/<img src=x>/)
    await click('暂停')
    await confirm('暂停')
    await detail('新任务')
    await click('改派')
    field('新执行器').value=field('新执行器').children[1].value
    await click('核对改派')
    await confirm('改派')
    await detail('新任务')
    await click('追加要求')
    field('新增要求').value='补充说明'
    await click('核对追加要求')
    await confirm('追加要求')
    await detail('新任务')
    assert.match(root.textContent,/补充说明/)
    await click('恢复排队')
    await confirm('恢复排队')
    await detail('新任务')
    await click('取消任务')
    await confirm('取消任务')
    assert.match(root.textContent,/已取消/)
    await click('关闭')
    assert.doesNotMatch(root.textContent,/新任务/)
    assert.equal(refreshes,1)
    assert.equal(reloads,0)
    await click('管理任务')
    await detail('新任务')
    dispose()
    assert.doesNotMatch(root.textContent,/新任务/)
    console.log('PASS orders: Node DOM + real Matrix session, HTTP and dispatch SQLite')
  }finally{
    dispose?.()
    if(proc?.pid&&proc.exitCode===null&&!proc.signalCode){const exit=once(proc,'exit');proc.kill();await exit}
    fs.rmSync(temp,{recursive:true,force:true})
  }
}
smoke().catch(e=>{console.error(e);process.exitCode=1})
