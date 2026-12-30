const assert=require('node:assert/strict')
const demoBrowser=require('./demo_browser.cjs')
demoBrowser({reflection:true},async page=>{
  const errors=[]
  page.on('pageerror',e=>errors.push(e.message))
  await page.locator('nav a[href="#reflect"]').click()
  const metrics=page.locator('.rf-metrics b')
  await metrics.first().waitFor()
  assert.deepEqual(await metrics.allTextContents(),['6','2','3','5'])
  assert.equal(await page.locator('.rf-timeline li').count(),5)
  assert.ok(!(await page.content()).includes('private-sentinel'))
  for(const width of [1440,390]){
    await page.setViewportSize({width,height:900})
    for(const [mode,name] of [['light','浅色'],['dark','深色']]){
      await page.locator('#appearance').click()
      await page.locator('#theme-modes').getByText(name,{exact:true}).click()
      await page.locator('#theme-done').click()
      assert.deepEqual(await page.evaluate(()=>[document.documentElement.dataset.mode,
        document.documentElement.scrollWidth<=innerWidth]),[mode,true])
      if(process.env.MATRIX_SCREENSHOTS)await page.screenshot({path:process.env.MATRIX_SCREENSHOTS+'/'+width+'-'+mode+'.png',fullPage:true})
    }
  }
  await page.getByRole('button',{name:'仅看高风险'}).click()
  assert.equal(await page.locator('.rf-group').count(),1)
  await page.locator('.rf-controls select').selectOption('pending')
  await page.getByText('没有符合筛选条件的候选').waitFor()
  await page.locator('#refresh').click()
  await page.getByText('没有符合筛选条件的候选').waitFor()
  const api='**/matrix/api/reflection/activity'
  await page.route(api,r=>r.fulfill({status:503,body:'{}'}))
  await page.locator('#refresh').click()
  await page.locator('#reflection-root [role=alert]').waitFor()
  assert.equal(await metrics.count(),0)
  await page.unroute(api)
  await page.locator('#refresh').click()
  await metrics.first().waitFor()
  assert.deepEqual(errors,[])
  console.log('PASS reflection: filters, desktop/mobile, light/dark, failure and recovery')
}).catch(e=>{console.error(e);process.exitCode=1})
