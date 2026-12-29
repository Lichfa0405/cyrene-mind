const assert=require('node:assert/strict')
const demoBrowser=require('./demo_browser.cjs')
demoBrowser({dispatch:true},async page=>{
  const errors=[]
  page.on('pageerror',e=>errors.push(e.message))
  await page.locator('nav a[href="#dispatch"]').click()
  const rows=page.locator('.ad-list li')
  await rows.first().waitFor()
  assert.equal(await rows.count(),8)
  assert.equal(await page.locator('.ad-agents li').count(),3)
  assert.deepEqual(await page.locator('.ad-filters b').allTextContents(),['2','2','1','1','2'])
  assert.doesNotMatch(await page.content(),/private-sentinel|exec0|task0/)
  for(const width of [1440,390]){
    await page.setViewportSize({width,height:900})
    for(const [mode,name] of [['light','浅色'],['dark','深色']]){
      await page.locator('#appearance').click()
      await page.locator('#theme-modes').getByText(name,{exact:true}).click()
      await page.locator('#theme-done').click()
      assert.deepEqual(await page.evaluate(()=>[document.documentElement.dataset.mode,
        document.documentElement.scrollWidth<=innerWidth]),[mode,true])
      if(process.env.MATRIX_SCREENSHOTS)await page.screenshot({path:process.env.MATRIX_SCREENSHOTS+'/dispatch-'+width+'-'+mode+'.png',fullPage:true})
    }
  }
  await page.locator('[data-ad="review"]').click()
  assert.equal(await rows.count(),1)
  await page.locator('.ad-list').getByText('已收回执').waitFor()
  await page.locator('[data-ad="attention"]').click()
  await page.locator('#refresh').click()
  await page.locator('.ad-list').getByText(/勿重复派发/).waitFor()
  const api='**/matrix/api/dispatch/activity'
  await page.route(api,r=>r.fulfill({status:503,body:'{}'}))
  await page.locator('#refresh').click()
  await page.locator('#dispatch-root [role=alert]').waitFor()
  assert.equal(await rows.count(),0)
  await page.unroute(api)
  await page.locator('#refresh').click()
  await rows.first().waitFor()
  await page.evaluate(()=>{location.hash='home'})
  await page.locator('#dispatch-root').waitFor({state:'detached'})
  assert.deepEqual(errors,[])
  console.log('PASS dispatch desktop/mobile, themes, filtering, failure, recovery, navigation')
}).catch(e=>{console.error(e);process.exitCode=1})
