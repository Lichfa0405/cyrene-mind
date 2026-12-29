const assert=require('node:assert/strict')
const fs=require('node:fs')
const path=require('node:path')
const demoBrowser=require('./demo_browser.cjs')
demoBrowser({},async page=>{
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
 }).catch(e=>{console.error(e);process.exitCode=1})
