// Only start a fresh synthetic instance. Never take an external URL or a real token.
const assert=require('node:assert/strict')
const fs=require('node:fs')
const os=require('node:os')
const path=require('node:path')
const {once}=require('node:events')
const {spawn,execFileSync}=require('node:child_process')
const {chromium}=require('playwright')
async function run(){
  const root=path.resolve(__dirname,'..')
  const temp=fs.mkdtempSync(path.join(os.tmpdir(),'thinker-ui-'))
  const demo=path.join(temp,'demo')
  const env={PATH:process.env.PATH,HOME:temp,MATRIX_COOKIE_SECURE:'1'}
  const options={cwd:root,env}
  let proc,browser
  try{
    execFileSync('python3',['docs/make_memory_demo.py',demo,'--thinker'],options)
    proc=spawn('python3',['backend/server.py','--host','127.0.0.1','--port','0',
      '--prod-config',path.join(demo,'demo.json'),'--db-dir',path.join(demo,'data'),
      '--token-file',path.join(temp,'token')],{...options,stdio:['ignore','pipe','inherit']})
    const [line]=await once(proc.stdout,'data',{signal:AbortSignal.timeout(10000)})
    const url=String(line).match(/http:\/\/127\.0\.0\.1:\d+\//)?.[0]
    assert.ok(url)
    browser=await chromium.launch({executablePath:process.env.MATRIX_CHROMIUM||undefined})
    const page=await browser.newPage({locale:'zh-CN'})
    page.setDefaultTimeout(8000)
    await page.goto(url)
    await page.getByLabel('访问令牌').fill(fs.readFileSync(path.join(temp,'token'),'utf8').trim())
    await page.getByRole('button',{name:'进入 Matrix'}).click()
    await page.locator('nav a[href="#thinker"]').click()
    await page.locator('.activity-job').first().waitFor()
    assert.equal(await page.locator('.activity-job').count(),9)
    const out=process.env.MATRIX_SCREENSHOTS
    if(out)fs.mkdirSync(out,{recursive:true})
    for(const [device,width,height] of [['desktop',1440,950],['mobile',390,844]]){
      await page.setViewportSize({width,height})
      for(const [mode,name,card,bg] of [
        ['light','浅色','rgb(255, 255, 255)','rgb(247, 248, 252)'],
        ['dark','深色','rgb(34, 35, 49)','rgb(22, 23, 34)']]){
        await page.locator('#appearance').click()
        await page.locator('#theme-modes').getByText(name,{exact:true}).click()
        await page.locator('#theme-done').click()
        const check=async suffix=>{
          const actual=await page.evaluate(()=>[
            document.documentElement.dataset.mode,
            getComputedStyle(document.querySelector('.activity')).backgroundColor,
            getComputedStyle(document.body).backgroundColor,
            document.documentElement.scrollWidth<=innerWidth])
          assert.deepEqual(actual,[mode,card,bg,true])
          if(out)await page.screenshot({path:path.join(out,device+'_'+mode+'_thinker'+suffix+'.png'),fullPage:true})
          console.log('PASS',device,mode,suffix,...actual)
        }
        await check('')
        await page.getByRole('button',{name:/需关注/}).click()
        await page.locator('.activity-refine select').selectOption('review')
        const job=page.locator('.activity-job')
        assert.equal(await job.count(),1)
        await job.locator('summary').click()
        await job.locator('.activity-body').waitFor()
        assert.match(await job.innerText(),/耗时/)
        await check('_expanded')
        await job.locator('summary').click()
        await page.locator('.activity-filters button').first().click()
      }
    }
  }finally{
    if(browser)await browser.close()
    if(proc?.pid && proc.exitCode===null && !proc.signalCode){
      const exit=once(proc,'exit')
      proc.kill()
      await exit
    }
    fs.rmSync(temp,{recursive:true,force:true})
  }
}
run().catch(e=>{console.error(e);process.exitCode=1})
