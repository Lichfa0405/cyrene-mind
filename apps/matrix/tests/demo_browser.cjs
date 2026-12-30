// Only start a fresh synthetic instance. Never take an external URL or a real token.
const assert=require('node:assert/strict')
const fs=require('node:fs')
const os=require('node:os')
const path=require('node:path')
const {once}=require('node:events')
const {spawn,execFileSync}=require('node:child_process')
const {chromium}=require('playwright')
async function demoBrowser({work=false,body=false,reflection=false,dispatch=false,orders=false},check){
  const root=path.resolve(__dirname,'..')
  const temp=fs.mkdtempSync(path.join(os.tmpdir(),'matrix-ui-'))
  const demo=path.join(temp,'demo')
  const env={PATH:process.env.PATH,HOME:temp,MATRIX_COOKIE_SECURE:'1'}
  if(body)env.MATRIX_MEMORY_BODY_ENABLED='1'
  const options={cwd:root,env}
  let proc,browser
  try{
    if(orders){
      env.PYTHONPATH=process.env.MATRIX_B03_COMPONENTS||path.resolve(root,'../../components')
      env.MATRIX_DISPATCH_CONTROL_DIR=path.join(demo,'work-orders')
      execFileSync('python3',['docs/make_orders_demo.py',demo],options)
    }else execFileSync('python3',['docs/make_memory_demo.py',demo,dispatch?'--dispatch':reflection?'--reflection':work?'--work':'--thinker'],options)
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
    await check(page)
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
module.exports=demoBrowser
