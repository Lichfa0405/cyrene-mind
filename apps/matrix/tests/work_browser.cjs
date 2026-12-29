const assert=require('node:assert/strict')
const fs=require('node:fs')
const path=require('node:path')
const demoBrowser=require('./demo_browser.cjs')

async function run(body){
  await demoBrowser({work:true,body},async page=>{
    const searches=[]
    page.on('request',r=>{
      if(r.url().endsWith('/memory-center/search'))searches.push(r.postDataJSON())
    })
    await page.locator('nav a[href="#work"]').click()
    const root=page.locator('#work-records')
    await page.getByText(/1 个项目有版本记录/).waitFor()
    assert.deepEqual(await page.locator('.work-count strong').allTextContents(),['23','1','1','1','2','2'])
    if(!body){
      await root.getByText(/记忆正文接口未启用/).waitFor()
      assert.equal(searches.length,0)
      assert.equal(await root.locator('.mem-record').count(),0)
      assert.equal(await root.getByText('查看详情').count(),0)
      assert.doesNotMatch(await page.locator('main').innerText(),/展览筹备|hidden-other/)
      console.log('PASS summary only')
      return
    }
    const choose=async (state,count)=>{
      await root.getByLabel('任务状态').selectOption(state)
      await root.getByRole('button',{name:'查询',exact:true}).click()
      await root.locator('.mem-status').filter({hasText:'首次计数 '+count+' 条'}).waitFor()
    }
    const records=root.locator('.mem-record')
    await root.locator('.mem-status').filter({hasText:'首次计数 26 条'}).waitFor()
    await records.first().waitFor()
    assert.equal(await records.count(),20)
    assert.match(await records.first().innerText(),/展览筹备/)
    assert.equal(searches[0].kind,'tasks')
    assert.doesNotMatch(await root.innerText(),/hidden-other/)
    console.log('PASS body-on records appear: 26 total, 20 rendered')
    await choose('active',23)
    await root.getByRole('button',{name:'下一页'}).click()
    await root.locator('.mem-status').filter({hasText:'第 2 页'}).waitFor()
    assert.equal(await root.locator('.mem-record').count(),3)
    await root.getByText('查看详情').first().click()
    await root.locator('.mem-full-text').waitFor()
    await root.getByText('返回查询结果').click()
    for(const state of ['other','done','paused']){
      await choose(state,1)
      assert.equal(await root.locator('.mem-record').count(),1)
      assert.equal(searches.at(-1).task_status,state)
    }
    await root.getByLabel('关键词').fill('展览筹备')
    await choose('active',22)
    await root.locator('mark').first().waitFor()
    const first=await records.locator('.mem-preview').allTextContents()
    assert.equal(first.length,20)
    await root.getByRole('button',{name:'下一页'}).click()
    await root.locator('.mem-status').filter({hasText:'第 2 页'}).waitFor()
    const second=await records.locator('.mem-preview').allTextContents()
    assert.equal(second.length,2)
    assert.equal(new Set([...first,...second]).size,22)
    assert.ok([...first,...second].every(x=>x.includes('展览筹备')))
    await records.first().getByText('查看详情').click()
    await root.locator('.mem-full-text').waitFor()
    assert.match(await root.locator('.mem-full-text').innerText(),/展览筹备[\s\S]*核对展签与展位/)
    await root.getByText('返回查询结果').click()
    await root.getByRole('button',{name:'上一页'}).click()
    await root.locator('.mem-status').filter({hasText:'第 1 页'}).waitFor()
    assert.deepEqual(await records.locator('.mem-preview').allTextContents(),first)
    console.log('PASS combined search: 20 + 2 distinct, detail, return')
    assert.ok(searches.every(q=>q.kind==='tasks'))
    assert.doesNotMatch(await root.innerText(),/hidden-other/)
    const out=process.env.MATRIX_SCREENSHOTS
    if(out)fs.mkdirSync(out,{recursive:true})
    for(const [device,width,height] of [['desktop',1440,950],['mobile',390,844]]){
      await page.setViewportSize({width,height})
      for(const [name,mode,color] of [['浅色','light','rgb(255, 255, 255)'],['深色','dark','rgb(34, 35, 49)']]){
        await page.locator('#appearance').click()
        await page.locator('#theme-modes').getByText(name,{exact:true}).click()
        await page.locator('#theme-done').click()
        const actual=await page.evaluate(()=>[document.documentElement.dataset.mode,
          getComputedStyle(document.querySelector('#work-records .card')).backgroundColor,
          document.documentElement.scrollWidth<=innerWidth])
        assert.deepEqual(actual,[mode,color,true])
        await page.evaluate(()=>window.scrollTo(0,0))
        if(out)await page.screenshot({path:path.join(out,device+'_'+mode+'_work.png'),fullPage:true})
        console.log('PASS',device,mode,...actual)
      }
    }
    await page.evaluate(()=>{location.hash='db'})
    await page.locator('#memory-center .mem-record').first().waitFor()
    assert.equal(searches.at(-1).kind,'all')
    assert.equal(await root.count(),0)
  })
}
run(false).then(()=>run(true)).catch(e=>{console.error(e);process.exitCode=1})
