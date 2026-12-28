/* Run with an installed Playwright/Chromium:
 *   node tests/memory_center_browser.cjs
 *   MATRIX_SCREENSHOTS=/tmp/matrix-shots node tests/memory_center_browser.cjs
 * Local HTTP stub uses synthetic data only. Production backend HTTP coverage is separate.
 */
const assert=require('node:assert/strict')
const fs=require('node:fs')
const path=require('node:path')
const http=require('node:http')
const {chromium}=require('playwright')
const root=path.resolve(__dirname,'../frontend')
const types=['event_stream','l0','l1','l2','auto_facts','relationship','tasks','reflection','archives','raw_logs','reflection_work']
const categories=types.map(category=>({category,available:category!=='raw_logs',count:category==='l0'?0:category==='event_stream'?43:1}))
const rows=Array.from({length:43},(_,i)=>({
 category:'event_stream',id:i+1,role:i%2?'assistant':'user',source:'fixture-chat',kind:'event_stream',
 preview:i===0?'示例项目 Alpha <img src=x onerror="window.__injected=true">':'示例项目 Alpha · 合成记录 '+(i+1),
 content:'示例项目 Alpha · 完整记录 '+(i+1)+'\n<script>window.__injected=true</script>',
 created_at:i<40?'2026-12-28T08:00:00Z':'2026-12-27T07:00:00Z',updated_at:'2026-12-28T08:00:00Z'
}))
let cursorCapability=true,invalidCursor=false,disabled=false,denied=false,authorityUnavailable=false,delaySearch=false,delayDetail=false,requests=[]
const pending=[]
const cursors=new Map();let tokenCounter=0
const overview={ok:true,generated_at:'2026-12-28T08:00:00Z',degraded:false,memory:{layers:{l0:0,l1:1,l2:1,relationship:1,layers_total:2},streams:{events:23,embeddings:0,auto_facts:1,raw_logs:0},latest_updates:{}},core:{available:false},tasks:{total:1,active:1,paused:0,done:0,other:0},reflection:{total:1,mode:'off'},archives:{total:1}}
const server=http.createServer(async(req,res)=>{
 function reply(status,body){res.writeHead(status,{'Content-Type':'application/json','Cache-Control':'no-store'});res.end(JSON.stringify(body))}
 const request={method:req.method,url:req.url};requests.push(request)
 if(req.url==='/matrix/api/overview')return reply(denied?401:200,denied?{ok:false,error:'authentication_required'}:overview)
 if(req.url==='/matrix/api/memory-center/capabilities')return reply(200,{ok:true,enabled:!disabled,...(cursorCapability?{cursor_pagination:true}:{}),kinds:types,categories,sources:['fixture-chat']})
 if(req.url.startsWith('/matrix/api/memory-center/')){
  if(disabled)return reply(403,{ok:false,error:'memory_body_disabled'})
  if(authorityUnavailable)return reply(403,{ok:false,error:'memory_authorization_unavailable'})
  if(denied)return reply(401,{ok:false,error:'authentication_required'})
  assert.equal(req.method,'POST')
  assert.equal(req.headers['content-type'],'application/json')
  const chunks=[];for await(const chunk of req)chunks.push(chunk)
  const body=JSON.parse(Buffer.concat(chunks).toString());request.body=body
  if(req.url.endsWith('/search')){
   if(delaySearch)await new Promise(resolve=>pending.push(resolve))
   let found=rows.filter(r=>(body.kind==='all'||r.category===body.kind)&&(!body.q||r.preview.toLowerCase().includes(body.q.toLowerCase()))&&(!body.source||r.source===body.source)&&(!body.start||r.created_at.slice(0,10)>=body.start)&&(!body.end||r.created_at.slice(0,10)<=body.end))
   if(body.pagination==='cursor'){
    assert.equal(Object.hasOwn(body,'page'),false)
    assert.ok(Object.hasOwn(body,'cursor'))
    const {cursor,pagination,...filters}=body
    const query=JSON.stringify(filters)
    let start=0
    if(cursor!==null){
     const record=cursors.get(cursor)
     if(invalidCursor||!record||record.query!==query)return reply(400,{ok:false,error:'invalid_cursor'})
     start=record.start
    }
    const end=start+body.limit,has_more=end<found.length
    const next_cursor=has_more?'test-opaque-cursor-'+(++tokenCounter):null
    if(next_cursor)cursors.set(next_cursor,{query,start:end})
    return reply(200,{ok:true,items:found.slice(start,end),limit:body.limit,total:cursor===null?found.length:null,
     categories:cursor===null?categories:categories.map(c=>({...c,count:null})),sources:cursor===null?['fixture-chat']:[],has_more,next_cursor})
   }
   assert.equal(cursorCapability,false,'cursor-capable browser must not downgrade to OFFSET')
   return reply(200,{ok:true,items:found.slice((body.page-1)*body.limit,body.page*body.limit),page:body.page,limit:body.limit,total:found.length,categories,sources:['fixture-chat']})
  }
  if(req.url.endsWith('/detail')){
   if(delayDetail)await new Promise(resolve=>pending.push(resolve))
   const row=rows.find(r=>r.id===body.id&&r.category===body.kind)
   return row?reply(200,{ok:true,item:{...row,relations:row.id===1?[{category:'event_stream',id:2,relation:'source_event'}]:[],provenance_status:row.id===1?'verified':'unavailable'}}):reply(404,{ok:false,error:'not_found'})
  }
 }
 const name=req.url==='/'?'index.html':req.url.slice(1)
 if(!['index.html','matrix.css','matrix.js','snapshot.js','landscape.js'].includes(name))return reply(404,{ok:false})
 res.writeHead(200,{'Content-Type':name.endsWith('.js')?'application/javascript':name.endsWith('.css')?'text/css':'text/html','Cache-Control':'no-store'});res.end(fs.readFileSync(path.join(root,name)))
})
;(async()=>{
 await new Promise(resolve=>server.listen(0,'127.0.0.1',resolve))
 const base='http://127.0.0.1:'+server.address().port
 const browser=await chromium.launch({...(process.env.MATRIX_CHROMIUM?{executablePath:process.env.MATRIX_CHROMIUM}:{}),headless:true,args:['--no-sandbox']})
 const page=await browser.newPage({viewport:{width:1440,height:1000}})
 const errors=[];page.on('pageerror',e=>errors.push(e.message))
 const center=page.locator('#memory-center')
 try{
  await page.goto(base+'/#db')
  await center.getByText('首次计数 43 条 · 第 1 页').waitFor()
  assert.equal(await center.locator('.mem-record').count(),20)
  assert.equal(await center.locator('img,script').count(),0)
  assert.equal(await page.evaluate(()=>window.__injected),undefined)
  assert.equal(await center.getByText('原始日志 · 不可用').isDisabled(),true)
  assert.equal(await center.getByText('L0 · 长期画像 · 暂无数据').isEnabled(),true)
  await center.getByLabel('关键词').fill('Alpha')
  await center.getByRole('button',{name:'查询',exact:true}).click()
  await center.locator('mark').first().waitFor()
  assert.equal(await center.locator('mark').first().textContent(),'Alpha')
  await center.getByRole('button',{name:'下一页'}).click()
  await center.getByText('首次计数 43 条 · 第 2 页').waitFor()
  assert.equal(await center.locator('.mem-record').count(),20)
  assert.equal(await center.getByText('原始事件 · 43 条').count(),1,'retain first-page category counts')
  assert.ok(await center.getByLabel('来源',{exact:true}).locator('option[value="fixture-chat"]').count())
  const secondPageToken=requests.filter(x=>x.body?.pagination==='cursor').at(-1).body.cursor
  assert.equal(await center.textContent().then(t=>t.includes(secondPageToken)),false)
  assert.equal(await center.innerHTML().then(t=>t.includes(secondPageToken)),false)
  await center.getByRole('button',{name:'下一页'}).click()
  await center.getByText('首次计数 43 条 · 第 3 页').waitFor()
  assert.equal(await center.locator('.mem-record').count(),3)
  assert.equal(await center.getByRole('button',{name:'下一页'}).isDisabled(),true)
  await center.getByRole('button',{name:'上一页'}).click()
  await center.getByText('首次计数 43 条 · 第 2 页').waitFor()
  assert.equal(requests.filter(x=>x.body?.pagination==='cursor').at(-1).body.cursor,secondPageToken,'previous page replays its cursor')
  await center.getByRole('button',{name:'上一页'}).click()
  await center.getByText('首次计数 43 条 · 第 1 页').waitFor()
  assert.equal(requests.filter(x=>x.body?.pagination==='cursor').at(-1).body.cursor,null)
  invalidCursor=true
  await center.getByRole('button',{name:'下一页'}).click()
  await center.getByText('游标已失效，已清除筛选和正文。请重新从第一页查询。').waitFor()
  assert.equal(await center.locator('.mem-record').count(),0)
  assert.equal(await center.getByLabel('关键词').inputValue(),'')
  assert.deepEqual(await page.evaluate(()=>[memoryCenter.query,memoryCenter.cursorHistory.length,memoryCenter.cursorNext]),[null,0,null])
  invalidCursor=false
  await center.getByRole('button',{name:'重新查询'}).click()
  await center.getByText('首次计数 43 条 · 第 1 页').waitFor()
  assert.equal(requests.filter(x=>x.body?.pagination==='cursor').at(-1).body.cursor,null)
  await center.getByLabel('关键词').fill('Alpha')
  await center.getByRole('button',{name:'查询',exact:true}).click()
  await center.locator('mark').first().waitFor()
  await center.getByRole('button',{name:'查看详情'}).first().click()
  await center.locator('.mem-full-text').waitFor()
  assert.match(await center.locator('.mem-full-text').textContent(),/<script>/)
  assert.equal(await center.locator('.mem-detail script').count(),0)
  await center.getByRole('button',{name:/来源事件 · 原始事件 · 2/}).click()
  await center.getByText('没有可确认的来源或关联记录。不根据相似内容推测关系。').waitFor()
  await center.getByRole('button',{name:'返回查询结果'}).click()
  assert.equal(await center.locator('.mem-record').first().isVisible(),true)
  await center.getByLabel('开始日期（含）').fill('2026-12-27')
  await center.getByLabel('结束日期（含）').fill('2026-12-27')
  await center.getByLabel('来源',{exact:true}).selectOption('fixture-chat')
  await center.getByRole('button',{name:'查询',exact:true}).click()
  await center.getByText('首次计数 3 条 · 第 1 页').waitFor()
  assert.equal(await center.locator('.mem-date').textContent(),'2026-12-27')
  await center.getByText('L0 · 长期画像 · 暂无数据').click()
  await center.getByText('没有符合条件的记忆。请调整筛选范围。').waitFor()
  await center.getByRole('button',{name:'清空筛选'}).click()
  await center.getByText('首次计数 43 条 · 第 1 页').waitFor()
  // Periodic overview rendering retains the live subtree and private filter form.
  await center.getByLabel('关键词').fill('Alpha')
  await page.evaluate(()=>loadData())
  assert.equal(await center.getByLabel('关键词').inputValue(),'Alpha')
  await center.getByRole('button',{name:'查询',exact:true}).click()
  await center.locator('mark').first().waitFor()
  if(process.env.MATRIX_SCREENSHOTS){
   fs.mkdirSync(process.env.MATRIX_SCREENSHOTS,{recursive:true})
   await page.screenshot({path:path.join(process.env.MATRIX_SCREENSHOTS,'matrix-02c-desktop.png')})
  }
  await page.setViewportSize({width:390,height:844})
  assert.equal(await page.evaluate(()=>document.documentElement.scrollWidth<=innerWidth),true)
  await center.getByLabel('关键词').fill('Alpha')
  await center.getByRole('button',{name:'查询',exact:true}).click()
  await center.locator('mark').first().waitFor()
  if(process.env.MATRIX_SCREENSHOTS){
   await page.screenshot({path:path.join(process.env.MATRIX_SCREENSHOTS,'matrix-02c-mobile.png'),fullPage:false})
   await center.locator('.mem-record').first().scrollIntoViewIfNeeded()
   await page.screenshot({path:path.join(process.env.MATRIX_SCREENSHOTS,'matrix-02c-mobile-results.png'),fullPage:false})
   await page.evaluate(()=>window.scrollTo(0,0))
  }
  // Delayed response cannot restore content after switching away.
  delayDetail=true
  await center.getByRole('button',{name:'查看详情'}).first().click()
  await page.waitForFunction(()=>document.querySelector('.mem-detail')?.textContent.includes('正在读取详情'))
  await page.evaluate(()=>location.hash='home')
  await page.getByRole('heading',{name:'矩阵总览',exact:true}).waitFor()
  pending.splice(0).forEach(fn=>fn());delayDetail=false
  await page.waitForTimeout(50)
  assert.equal(await page.locator('.mem-full-text').count(),0)
  // A late search response must not revive a closed memory page either.
  await page.evaluate(()=>location.hash='db')
  await center.getByText('首次计数 43 条 · 第 1 页').waitFor()
  delaySearch=true
  await center.getByLabel('关键词').fill('Alpha')
  await center.getByRole('button',{name:'查询',exact:true}).click()
  await center.getByText('正在查询…').waitFor()
  await page.evaluate(()=>location.hash='home')
  await page.getByRole('heading',{name:'矩阵总览',exact:true}).waitFor()
  pending.splice(0).forEach(fn=>fn());delaySearch=false
  assert.equal(await page.locator('.mem-record').count(),0)
  assert.deepEqual(await page.evaluate(()=>[memoryCenter.cursorHistory.length,memoryCenter.cursorNext]),[0,null])
  // Owner authorization mismatch on a detail request destroys the existing hidden list too.
  await page.evaluate(()=>location.hash='db')
  await center.getByText('首次计数 43 条 · 第 1 页').waitFor()
  await center.getByLabel('关键词').fill('Alpha')
  authorityUnavailable=true
  await center.getByRole('button',{name:'查看详情'}).first().click()
  await center.getByText('正文授权不可用，已清除正文与筛选内容。').waitFor()
  assert.equal(await center.locator('.mem-record,input,.mem-full-text').count(),0)
  assert.equal(await center.getByRole('button',{name:'返回查询结果'}).count(),0)
  assert.deepEqual(await page.evaluate(()=>[memoryCenter.cursorHistory.length,memoryCenter.cursorNext]),[0,null])
  authorityUnavailable=false
  await page.evaluate(()=>location.hash='home')
  await page.getByRole('heading',{name:'矩阵总览',exact:true}).waitFor()
  // Disable while a previously enabled browser page has open records.
  await page.evaluate(()=>location.hash='db')
  await center.getByText('首次计数 43 条 · 第 1 页').waitFor()
  disabled=true
  await center.getByRole('button',{name:'查询',exact:true}).click()
  await center.getByText('记忆正文接口未启用。下方统计总览仍可使用。').waitFor()
  assert.equal(await center.locator('input').count(),0)
  assert.equal(await page.locator('main').getByText('真实记忆分布').count(),1)
  // Only an explicitly older capability response allows legacy offset mode.
  await page.evaluate(()=>location.hash='home')
  await page.getByRole('heading',{name:'矩阵总览',exact:true}).waitFor()
  disabled=false;cursorCapability=false
  await page.evaluate(()=>location.hash='db')
  await center.getByText('共 43 条 · 第 1 / 3 页').waitFor()
  assert.equal(requests.filter(x=>x.url.endsWith('/search')).at(-1).body.page,1)
  assert.equal(Object.hasOwn(requests.filter(x=>x.url.endsWith('/search')).at(-1).body,'cursor'),false)
  // No query or ID appears in request URL nor browser storage.
  assert.equal(requests.some(x=>x.url.includes('Alpha')||x.url.includes('?')),false)
  assert.equal(await page.evaluate(()=>localStorage.length+sessionStorage.length),0)
  assert.deepEqual(errors,[])
  console.log('PASS: Chromium desktop/mobile, disabled/empty/unavailable, search, date/category/source, opaque cursor forward/back, expiration, legacy capability fallback, verified relations, untrusted text, stale-response navigation, no URL/storage persistence')
 }finally{
  pending.splice(0).forEach(fn=>fn())
  await browser.close();server.close()
 }
})().catch(e=>{console.error(e);server.close();process.exitCode=1})
