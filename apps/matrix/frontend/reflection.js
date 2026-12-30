// Reflection ledger: no evidence text, operator controls or persistent client cache.
;(() => {
  const reviews = {pending:'待审核',hold:'暂挂',deferred:'已延后',accepted_for_followup:'已接受待跟进',rejected:'已拒绝',superseded:'已替代'}
  const categories = {preference:'偏好',fact:'事实',duplicate_or_contradiction:'重复或矛盾',stale_info:'过期信息',unfinished_item:'未完成事项',relationship_change:'关系变化',stage_experience:'阶段经历',self_behavior:'自身行为',answer_quality:'回答质量'}
  const risks = {low:'低风险',medium:'中风险',high:'高风险'}
  const batches = {pending:'等待领取',reserved:'已领取',dispatched:'已派发',candidate_stored:'已生成候选',no_change:'无需调整',insufficient:'证据不足',unknown:'结果未知',discarded:'已丢弃',held:'已暂挂',failed_undispatched:'派发前失败',cancelled:'已取消',abandoned:'已放弃'}
  const label = (dict,key) => Object.hasOwn(dict,key) ? dict[key] : '未知'
  const number = n => Number.isSafeInteger(n) && n>=0 ? n.toLocaleString('zh-CN') : '—'
  function date(t){
    if(!t || !Number.isFinite(Date.parse(t)))return '暂无记录'
    return new Date(t).toLocaleString('zh-CN',{year:'numeric',month:'2-digit',day:'2-digit',hour:'2-digit',minute:'2-digit'})
  }
  const sum = rows => rows.reduce((n,r)=>n+r.count,0)
  window.mountReflection = root => {
    let request, current, filter='all', high=false
    function draw(){
      const d=current
      const demo=d.demo?'<p class="rf-demo">合成演示 · 所有记录均为虚构</p>':''
      if(d.status==='uninitialized'){
        root.innerHTML=demo+'<div class="card rf-empty"><h2>尚未初始化自动反思</h2><p>当前主体没有自动反思控制记录。旧版反思批次仍可在总览查看。</p><a href="#home" class="rf-link">返回矩阵总览 →</a></div>'
        return
      }
      if(d.status!=='available'||!Array.isArray(d.groups)||!Array.isArray(d.batches))throw Error()
      const control=label({running:'运行中',paused:'已暂停',stopped:'已停止'},d.control)
      const groups=d.groups
      const queue=groups.filter(r=>r.review==='pending'||r.review==='hold')
      const risky=sum(queue.filter(r=>r.risk==='high'))
      const accepted=sum(groups.filter(r=>r.review==='accepted_for_followup'))
      const cards=[['待审核与暂挂',sum(queue)],['其中高风险',risky],['已接受待跟进',accepted],['累计批次',d.batch_total]]
      const rows=d.batches.map(b=>'<li><strong>'+label(batches,b.state)+'</strong><span>'+date(b.created)+'</span><small>模型调用 '+number(b.calls)+' 次 · '+(b.settled?'结算于 '+date(b.settled):'未结算')+'</small></li>').join('')
      root.innerHTML=demo+'<div class="card rf-summary"><div class="rf-status"><strong>自动反思 · '+control+'</strong><small>账本快照　'+date(d.generated_at)+'</small></div>'+
        '<div class="rf-metrics">'+cards.map(([k,v])=>'<div>'+k+'<b>'+number(v)+'</b></div>').join('')+'</div>'+
        '<div class="rf-status"><small>最近成功　'+date(d.last_success)+'</small><small>最近失败　'+date(d.last_failure)+'</small></div></div>'+
        '<div class="rf-cols"><div class="card"><h2>候选分布</h2><p>已接受的建议仍需后续跟进，尚未写入正式记忆。</p>'+
        '<div class="rf-controls"><select aria-label="审核状态">'+Object.entries({all:'全部状态',...reviews,other:'未知'}).map(([key,name])=>'<option value="'+key+'">'+name+' · '+number(sum(groups.filter(r=>key==='all'||r.review===key)))+'</option>').join('')+'</select>'+
        '<button type="button" aria-pressed="false">仅看高风险</button></div><div class="rf-groups" aria-live="polite"></div></div>'+
        '<div class="card"><h2>最近批次</h2><p>按创建时间倒序，最多显示 30 批。</p><ol class="rf-timeline">'+rows+'</ol>'+(rows?'':'<p>暂无自动反思批次</p>')+'</div></div>'
      const select=root.querySelector('select'), button=root.querySelector('button')
      select.value=filter
      function update(){
        button.setAttribute('aria-pressed',String(high))
        const list=groups.filter(r=>(filter==='all'||filter===r.review)&&(!high||r.risk==='high'))
        list.sort((a,b)=>b.count-a.count)
        const total=sum(list)
        root.querySelector('.rf-groups').innerHTML='<small>共 '+number(total)+' 条候选</small>'+ (list.map(r=>
          '<div class="rf-group"><div class="rf-status"><strong>'+label(categories,r.category)+'</strong><b>'+number(r.count)+'</b></div>'+
          '<small>'+label(reviews,r.review)+' · '+label(risks,r.risk)+'</small><progress max="'+Number(total)+'" value="'+Number(r.count)+'" aria-label="候选数量"></progress></div>'
        ).join('')||'<p>'+(groups.length?'没有符合筛选条件的候选':'暂无候选记录')+'</p>')
      }
      select.onchange=()=>{filter=select.value;update()}
      button.onclick=()=>{high=!high;update()}
      update()
    }
    async function refresh(){
      request?.abort()
      const controller=request=new AbortController()
      current=null
      root.innerHTML='<div class="card" role="status">正在读取反思账本…</div>'
      try{
        const response=await fetch('/matrix/api/reflection/activity',{credentials:'same-origin',cache:'no-store',signal:controller.signal})
        if(controller.signal.aborted)return
        if([401,403].includes(response.status)){root.replaceChildren();location.reload();return}
        if(!response.ok)throw Error()
        const data=await response.json()
        if(controller.signal.aborted)return
        if(data.ok!==true)throw Error()
        current=data
        draw()
      }catch{
        if(!controller.signal.aborted)root.innerHTML='<div class="card rf-empty" role="alert">反思账本暂不可用，请稍后刷新。</div>'
      }
    }
    refresh()
    function dispose(){request?.abort();current=null;root.replaceChildren()}
    dispose.refresh=refresh
    return dispose
  }
})()
