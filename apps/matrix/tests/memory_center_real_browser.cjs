/* Full local HTTP/browser acceptance with a newly generated synthetic database.
 * Requires Playwright and Chromium; never opens production config or a real source.
 * MATRIX_ROOT overrides the apps/matrix directory for an independent checkout.
 * MATRIX_CHROMIUM=/path/to/chromium MATRIX_SCREENSHOTS=/tmp/shots node tests/memory_center_real_browser.cjs
 */
const assert=require('node:assert/strict')
const fs=require('node:fs')
const os=require('node:os')
const path=require('node:path')
const http=require('node:http')
const crypto=require('node:crypto')
const {spawn,spawnSync}=require('node:child_process')
const {chromium}=require('playwright')
const matrix=path.resolve(process.env.MATRIX_ROOT||path.join(__dirname,'..'))
const tmp=fs.mkdtempSync(path.join(os.tmpdir(),'matrix-browser-synthetic-'))
const demo=path.join(tmp,'demo')
const screenshots=process.env.MATRIX_SCREENSHOTS
const delay=ms=>new Promise(r=>setTimeout(r,ms))
function screenshot(page,name){
 if(!screenshots)return Promise.resolve()
 fs.mkdirSync(screenshots,{recursive:true})
 return page.screenshot({path:path.join(screenshots,name)})
}
function digest(){
 const data=path.join(demo,'data')
 return Object.fromEntries(fs.readdirSync(data).filter(x=>x.endsWith('.db')).map(x=>[x,crypto.createHash('sha256').update(fs.readFileSync(path.join(data,x))).digest('hex')]))
}
;(async()=>{
 let browser,proc,logs=''
 try{
  const gen=spawnSync(process.env.MATRIX_PYTHON||'python3',[path.join(matrix,'docs/make_memory_demo.py'),demo],{encoding:'utf8'})
  assert.equal(gen.status,0,gen.stderr)
  const before=digest()
  const portServer=http.createServer()
  await new Promise(resolve=>portServer.listen(0,'127.0.0.1',resolve))
  const port=portServer.address().port
  await new Promise(resolve=>portServer.close(resolve))
  const url='http://localhost:'+port
  const env={...process.env,MATRIX_COOKIE_SECURE:'1',MATRIX_MEMORY_BODY_ENABLED:'1',MATRIX_REVOKE_FILE:path.join(demo,'token.revoke')}
  for(const key of ['MATRIX_ACCESS_TOKEN','MATRIX_PILOT_OWNER_NAMESPACE','MATRIX_DEPLOY_COMMIT_FILE'])delete env[key]
  proc=spawn(process.env.MATRIX_PYTHON||'python3',[path.join(matrix,'backend/server.py'),'--host','127.0.0.1','--port',String(port),'--db-dir',path.join(demo,'data'),'--prod-config',path.join(demo,'demo.json'),'--token-file',path.join(demo,'token'),'--allowed-hosts','localhost:'+port+',127.0.0.1:'+port],{env,cwd:matrix})
  proc.stdout.on('data',x=>logs+=x);proc.stderr.on('data',x=>logs+=x)
  const base='http://127.0.0.1:'+port
  let started=false
  for(let i=0;i<100;i++){
   try{if((await fetch(base)).ok){started=true;break}}catch(e){}
   await delay(50)
  }
  assert.ok(started,'synthetic Matrix startup')
  const token=fs.readFileSync(path.join(demo,'token'),'utf8').trim()
  browser=await chromium.launch({...(process.env.MATRIX_CHROMIUM?{executablePath:process.env.MATRIX_CHROMIUM}:{}),headless:true,args:['--no-sandbox']})
  const page=await browser.newPage({viewport:{width:1440,height:1000},locale:'zh-CN'})
  const errors=[];page.on('pageerror',e=>errors.push(e.message))
  let dialogs=0;page.on('dialog',d=>{dialogs++;d.dismiss()})
  const urlLeaks=[],searchPayloads=[]
  page.on('request',r=>{
   if(r.url().includes('?')||r.url().includes(encodeURIComponent('英语')))urlLeaks.push(r.url())
   if(r.url().endsWith('/memory-center/search'))searchPayloads.push(JSON.parse(r.postData()))
  })
  await page.goto(url)
  await page.getByLabel('访问令牌').fill(token)
  await page.getByRole('button',{name:'进入 Matrix'}).click()
  await page.getByRole('heading',{name:'矩阵总览',exact:true}).waitFor()
  const session=(await page.context().cookies()).find(x=>x.name==='matrix_session')
  assert.ok(session?.httpOnly&&session?.secure&&session.sameSite==='Strict')
  await page.locator('aside nav').getByText('记忆中心',{exact:true}).click()
  const center=page.locator('#memory-center')
  await center.locator('.mem-record').first().waitFor()
  await center.getByLabel('关键词').fill('英语')
  await center.getByRole('button',{name:'查询',exact:true}).click()
  await center.locator('mark').first().waitFor()
  assert.equal(await center.locator('.mem-record').count(),20)
  assert.equal(await center.getByRole('button',{name:'下一页'}).isEnabled(),true)
  assert.doesNotMatch(await center.textContent(),/FOREIGN_SENTINEL/)
  await screenshot(page,'matrix-02c-http-desktop.png')
  await center.getByRole('button',{name:'下一页'}).click()
  await center.getByText(/首次计数 .* · 第 2 页/).waitFor()
  assert.equal(searchPayloads.at(-1).pagination,'cursor')
  assert.ok(searchPayloads.at(-1).cursor)
  assert.equal(Object.hasOwn(searchPayloads.at(-1),'page'),false)
  await center.getByRole('button',{name:'下一页'}).click()
  await center.getByText(/首次计数 .* · 第 3 页/).waitFor()
  const thirdCursor=searchPayloads.at(-1).cursor
  await center.getByRole('button',{name:'上一页'}).click()
  await center.getByText(/首次计数 .* · 第 2 页/).waitFor()
  assert.notEqual(searchPayloads.at(-1).cursor,thirdCursor)
  await center.getByRole('button',{name:'上一页'}).click()
  await center.getByText(/首次计数 .* · 第 1 页/).waitFor()
  assert.equal(searchPayloads.at(-1).cursor,null)
  await center.getByLabel('关键词').fill('FOREIGN_SENTINEL')
  await center.getByRole('button',{name:'查询',exact:true}).click()
  await center.getByText('没有符合条件的记忆。请调整筛选范围。').waitFor()
  await center.getByLabel('关键词').fill('<img')
  await center.getByRole('button',{name:'查询',exact:true}).click()
  await center.locator('.mem-record').first().waitFor()
  assert.match(await center.textContent(),/<img src=x onerror=alert\(1\)>/)
  assert.equal(await center.locator('img,script').count(),0)
  await center.getByLabel('记忆类型').selectOption('event_stream')
  await center.getByRole('button',{name:'查询',exact:true}).click()
  await center.getByText('首次计数 1 条 · 第 1 页').waitFor()
  await center.getByRole('button',{name:'查看详情'}).click()
  await center.locator('.mem-full-text').waitFor()
  await center.getByRole('button',{name:/已核验原文\/事件 · 原始日志 · 101/}).waitFor()
  assert.match(await center.locator('.mem-full-text').textContent(),/<img/)
  await screenshot(page,'matrix-02c-http-detail.png')
  await center.getByRole('button',{name:/已核验原文\/事件 · 原始日志 · 101/}).click()
  await center.getByRole('button',{name:/已核验原文\/事件 · 原始事件 · 1/}).waitFor()
  assert.equal(dialogs,0)
  await center.getByRole('button',{name:'返回查询结果'}).click()
  await center.getByRole('button',{name:'清空筛选'}).click()
  await center.locator('.mem-record').first().waitFor()
  await page.setViewportSize({width:390,height:844})
  assert.equal(await page.evaluate(()=>document.documentElement.scrollWidth<=innerWidth),true)
  await screenshot(page,'matrix-02c-http-mobile.png')
  await center.locator('.mem-record').first().scrollIntoViewIfNeeded()
  await screenshot(page,'matrix-02c-http-mobile-results.png')
  // Active config changes: real server denies detail and UI discards preceding list.
  fs.writeFileSync(path.join(demo,'demo.json'),JSON.stringify({owner_user_id:'demo-other',subject_id:'demo-other'}))
  await center.getByRole('button',{name:'查看详情'}).first().click()
  await center.getByText('正文授权不可用，已清除正文与筛选内容。').waitFor()
  assert.equal(await center.locator('.mem-record,input,.mem-full-text').count(),0)
  assert.equal(await page.evaluate(()=>localStorage.length+sessionStorage.length),0)
  assert.deepEqual(urlLeaks,[])
  assert.ok(searchPayloads.every(p=>p.pagination==='cursor'&&!Object.hasOwn(p,'page')))
  assert.deepEqual(before,digest(),'database files unchanged')
  assert.deepEqual(errors,[])
  assert.equal(logs.includes(token),false)
  assert.equal(logs.includes('FOREIGN_SENTINEL'),false)
  assert.equal(logs.includes('onerror=alert'),false)
  console.log('PASS: real Matrix Python HTTP + Chromium login/Secure HttpOnly SameSite cookie; synthetic scope, keyword, pagination, true raw/event links, literal HTML, mobile, owner authorization denial clears UI, no URL/storage/log leaks, byte-identical DBs')
 }finally{
  if(browser)await browser.close()
  if(proc&&proc.exitCode===null){proc.kill('SIGTERM');await Promise.race([new Promise(r=>proc.once('exit',r)),delay(2500)]);if(proc.exitCode===null)proc.kill('SIGKILL')}
  fs.rmSync(tmp,{recursive:true,force:true})
 }
})().catch(e=>{console.error(e);process.exitCode=1})
