// One authorized snapshot per refresh. Only presentation state stays in this tab.
window.mountThinker = function(root) {
  const names = {queued:'排队中',accepted:'已接收',running:'运行中',cancelling:'取消中',
    completed:'已完成',insufficient:'证据不足',failed:'失败',timed_out:'超时',
    interrupted:'已中断',cancelled:'已取消',review:'待复核',unknown:'未知状态'}
  const sources = {panel:'面板',reflection:'反思',schedule:'定时计划',other:'其他来源'}
  const kinds = {think:'思考',probe:'探测',reflection:'反思',other:'其他任务'}
  const reasons = {
    dispatch_result_unknown:'请求可能已经发出，执行结果尚未确认。请核对宿主记录，避免重复提交。',
    lease_expired_before_dispatch:'请求发出前，执行租约已到期。',
    cancelled_after_lease_expiry:'取消请求在执行租约到期后生效。',
    human_confirmed_retry:'已由人工确认重试。',reconciled_archive:'任务状态已按运行档案校正。'
  }
  const help = {
    insufficient:'已有证据不足以得出结论。',timed_out:'任务超过宿主设定的时限。',
    interrupted:'本次执行中途停止，未正常结束。',failed:'执行失败，具体原因请核对宿主记录。',
    review:'结果仍需人工核实，请先检查宿主记录。',unknown:'宿主返回了未识别的状态。'
  }
  // The host timestamps have second precision. Do not extrapolate stale jobs.
  function duration(row) {
    const active=['running','cancelling'].includes(row.status) && !row.ended
    const end=active?data.generated_at:row.ended
    if(!row.started||!end)return ''
    const seconds=(Date.parse(end)-Date.parse(row.started))/1000
    if(!Number.isFinite(seconds)||seconds<0)return ''
    const mins=Math.floor(seconds/60)
    const elapsed=seconds===0?'不足 1 秒':(mins?mins+' 分 ':'')+Math.floor(seconds%60)+' 秒'
    return ' · '+(active?'截至快照已运行 ':'耗时 ')+elapsed
  }
  const groups = [
    ['全部',Object.keys(names)], ['进行中',['accepted','running','cancelling']],
    ['排队',['queued']], ['需关注',['review','interrupted','failed','timed_out','insufficient','unknown']],
    ['已完成',['completed']], ['已取消',['cancelled']]
  ]
  const add = (parent,tag,cls,text='') => {
    const el=document.createElement(tag)
    el.className=cls
    el.textContent=text
    parent.append(el)
    return el
  }
  const time = s => s ? new Date(s).toLocaleString('zh-CN',{hour12:false}) : '未记录'
  const label = (dict,key) => Object.hasOwn(dict,key) ? dict[key] : '未知'
  const flag = (parent,key) => add(parent,'span','tag '+(
    key==='completed'?'green':['review','failed','timed_out','interrupted'].includes(key)?'red':
    key==='insufficient'?'gold':''),label(names,key))
  const panel=add(root,'section','card activity')
  const top=add(panel,'div','row')
  add(top,'h2','','德谬歌 · 调度记录')
  const link=add(top,'a','link','查看独立评测')
  link.href='#star'
  const note=add(panel,'p','activity-note')
  note.setAttribute('role','status')
  const filters=add(panel,'div','tabs activity-filters')
  const refine=add(panel,'div','activity-refine')
  const list=add(panel,'div','activity-list')
  let specific=''
  let selected=0, data=null, pending=null, alive=true
  const expanded=new Set()
  function show(){
    filters.replaceChildren()
    refine.replaceChildren()
    list.replaceChildren()
    groups.forEach(([name,states],i)=>{
      const count=states.reduce((n,k)=>n+(data.counts[k]||0),0)
      const button=add(filters,'button',i===selected?'selected':'',name+' · '+count)
      button.setAttribute('aria-pressed',String(i===selected))
      button.onclick=()=>{selected=i;specific='';show();filters.children[i].focus()}
    })
    if(selected===3){
      const labelEl=add(refine,'label','','按状态细分 ')
      const select=add(labelEl,'select','')
      add(select,'option','','全部需关注').value=''
      for(const state of groups[selected][1]){
        add(select,'option','',names[state]+' · '+(data.counts[state]||0)).value=state
      }
      select.value=specific
      select.onchange=()=>{
        specific=select.value
        show()
        refine.children[0].children[0].focus()
      }
      if(specific)add(refine,'span','',help[specific])
    }
    const rows=data.items.filter(item=>specific?item.status===specific:groups[selected][1].includes(item.status))
    if(!rows.length) {
      add(list,'p','activity-empty',data.items.length?'当前列表中没有符合筛选条件的任务。':'当前主体暂无调度任务。')
      return
    }
    for(const item of rows){
      const block=add(list,'details','activity-job')
      block.open=expanded.has(item.label)
      block.ontoggle=()=>{
        if(!block.isConnected)return
        if(block.open)expanded.add(item.label)
        else expanded.delete(item.label)
      }
      const summary=add(block,'summary','')
      flag(summary,item.status)
      add(summary,'strong','',label(kinds,item.kind)+' · '+item.label).title='任务短编号，仅用于区分列表项'
      add(summary,'small','',label(sources,item.source)+' · '+time(item.created)+duration(item))
      const body=add(block,'div','activity-body')
      if(Object.hasOwn(reasons,item.reason))add(body,'p','activity-reason',reasons[item.reason])
      else if(Object.hasOwn(help,item.status))add(body,'p','activity-reason',help[item.status])
      const times=add(body,'ol','activity-times')
      for(const [name,value] of [['提交',item.created],['开始',item.started],['结束',item.ended]]){
        const entry=add(times,'li',value?'recorded':'')
        add(entry,'b','',name)
        add(entry,'small','',time(value))
      }
      add(body,'b','','执行尝试 · 最新在前')
      if(!item.attempts.length)add(body,'p','activity-note','暂无执行尝试记录。')
      for(const attempt of item.attempts){
        const line=add(body,'div','activity-attempt')
        add(line,'span','','第 '+(attempt.number??'—')+' 次')
        flag(line,attempt.status)
        add(line,'span','','运行档案 · '+(attempt.archive?label(names,attempt.archive):'无可见记录'))
        add(line,'small','',time(attempt.started)+' → '+time(attempt.ended)+duration(attempt))
      }
      if(item.older_attempts)add(body,'small','','仅显示最近 5 次尝试。')
    }
  }
  async function refresh(){
    if(!alive || pending)return
    pending=new AbortController()
    if(!data)note.textContent='正在读取调度记录…'
    try{
      const res=await fetch('/matrix/api/thinker/activity',{
        signal:pending.signal,cache:'no-store',credentials:'same-origin',redirect:'error'})
      if(!alive)return
      if(res.status===401||res.status===403){stop();location.reload();return}
      if(!res.ok)throw Error()
      const result=await res.json()
      if(!alive)return
      if(!result.ok||!Array.isArray(result.items)||!result.counts)throw Error()
      data=result
      for(const id of expanded)if(!data.items.some(record=>record.label===id))expanded.delete(id)
      note.textContent=(data.demo?'合成演示':'只读快照')+' · '+time(data.generated_at)+
        ' · 计数覆盖全部任务，列表最多 50 条，运行和排队优先。时间按本机显示。短编号仅用于区分任务。'
      show()
    }catch{
      if(!alive)return
      data=null
      expanded.clear()
      filters.replaceChildren()
      refine.replaceChildren()
      list.replaceChildren()
      note.textContent='调度记录不可用。请检查宿主数据库与授权，然后刷新。'
    }finally{pending=null}
  }
  function stop(){
    alive=false
    pending?.abort()
    data=null
    expanded.clear()
    root.replaceChildren()
  }
  stop.refresh=refresh
  refresh()
  return stop
}
