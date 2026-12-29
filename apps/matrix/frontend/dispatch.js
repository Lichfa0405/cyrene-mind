// Read-only project projection. Only render known labels, typed numbers and opaque tags.
;(() => {
  const groups={active:'进行中',queue:'等待中',review:'待审核',attention:'需处理',closed:'已结束'}
  const states={queued:'排队',blocked:'等待依赖',paused:'已暂停',running:'执行中',awaiting_acceptance:'等待接单',
    dispatching:'派发中',cancelling:'正在取消',awaiting_review:'等待审核',unknown:'结果未知',needs_user:'待决定',
    failed:'执行失败',rework:'待返工',completed:'已完成',cancelled:'已取消'}
  const delivery={running:'已领取',queued:'待领取',succeeded:'已交付',failed:'已报错',cancelled:'已停止'}
  const kinds={pull:'本机领取',manual_handoff:'人工交接',synthetic:'合成执行器',fixed_script:'固定脚本',loopback_http:'回环测试'}
  const links={online:'在线',offline:'离线',stale:'心跳过期'}
  const label=(map,k)=>typeof k==='string'&&Object.hasOwn(map,k)?map[k]:'未知'
  const tag=v=>typeof v==='string'&&/^[a-f0-9]{10}$/.test(v)?v:'—'
  const num=v=>Number.isSafeInteger(v)&&v>=0?v:'—'
  function date(v){
    if(typeof v!=='string'||!Number.isFinite(Date.parse(v)))return '—'
    return new Date(v).toLocaleString('zh-CN',{month:'2-digit',day:'2-digit',hour:'2-digit',minute:'2-digit'})
  }
  function row(t){
    const state=t.state==='running'&&t.delivery==='queued'?'等待领取':label(states,t.state)
    const note=t.state==='unknown'?'先核实原执行记录，勿重复派发':t.received===true?'已收回执':
      t.delivery?label(delivery,t.delivery):'暂无回执'
    return '<li><div><b>#'+tag(t.tag)+'</b><span class="ad-pill">'+state+'</span></div>'+
      '<div><small>'+(tag(t.agent)==='—'?'未显示执行器':'执行器 '+tag(t.agent))+
      ' · 尝试 '+num(t.attempt)+' 次</small><small>'+date(t.updated)+'</small></div><small>'+note+'</small></li>'
  }
  function agent(a){
    const cls=a.state==='online'?'good':a.state==='stale'?'warn':''
    return '<li><div><b>'+tag(a.tag)+'</b><span class="ad-pill '+cls+'">'+label(links,a.state)+'</span></div>'+
      '<small>'+label(kinds,a.kind)+' · 并发上限 '+num(a.slots)+'</small><small>最近心跳 '+date(a.heartbeat)+'</small></li>'
  }
  window.mountDispatch=root=>{
    let orders,current,closed=false,filter='all',snapshot
    function select(next){
      filter=next
      const keys=next==='all'?Object.keys(groups):[next]
      const rows=keys.flatMap(k=>snapshot.groups[k]).sort((a,b)=>(Date.parse(b.updated)||0)-(Date.parse(a.updated)||0))
      const total=keys.reduce((n,k)=>n+snapshot.counts[k],0)
      for(const button of root.querySelectorAll('[data-ad]')){
        button.setAttribute('aria-pressed',String(button.dataset.ad===filter))
      }
      root.querySelector('.ad-list').innerHTML=rows.map(row).join('')||'<li>暂无符合条件的任务</li>'
      root.querySelector('.ad-count').textContent='显示 '+rows.length+' / '+total+' 项'
    }
    function show(d){
      if(d?.ok!==true||d.read_only!==true)throw Error()
      if(d.status==='not_configured'){
        root.innerHTML='<div class="card rf-empty"><h2>尚未接入 Agent 调度库</h2><p>配置主体和项目授权后，可在此查看执行器、任务及回执状态。</p></div>'
        return
      }
      const keys=Object.keys(groups)
      if(d.status!=='available'||!Array.isArray(d.agents)||keys.some(k=>num(d.counts[k])==='—'||!Array.isArray(d.groups[k])))throw Error()
      snapshot=d
      const agents=d.agents.map(agent).join('')
      root.innerHTML=(d.demo===true?'<p class="rf-demo">合成演示 · 不连接真实执行器</p>':'')+
        '<div class="card ad-summary"><div><strong>项目任务</strong><small>快照 '+date(d.generated_at)+'</small></div>'+
        '<div class="ad-filters">'+keys.map(k=>'<button data-ad="'+k+'" aria-pressed="false">'+groups[k]+'<b>'+num(d.counts[k])+'</b></button>').join('')+'</div></div>'+
        '<div class="ad-columns"><div class="card"><div class="ad-title"><h2>任务进度</h2><button data-ad="all">全部</button></div>'+
        '<small class="ad-count" aria-live="polite"></small><ul class="ad-list"></ul><small>按更新时间排列，每组最多 40 项。快照仅供查看。</small></div>'+
        '<div class="card"><h2>执行器 · '+num(d.agents.length)+'</h2><small>仅显示本项目授权的执行器。心跳超过 120 秒标为过期。</small>'+
        '<ul class="ad-agents">'+(agents||'<li>暂无授权执行器</li>')+'</ul></div></div>'
      for(const b of root.querySelectorAll('[data-ad]'))b.onclick=()=>select(b.dataset.ad)
      select(filter)
      if(d.management===true&&window.mountOrders){
        orders=window.mountOrders(root.querySelector('.ad-summary'),refresh)
      }
    }
    async function refresh(){
      if(closed)return
      orders?.();orders=null
      current?.abort()
      const controller=current=new AbortController()
      snapshot=null
      root.innerHTML='<div class="card" role="status">正在读取调度记录…</div>'
      try{
        const response=await fetch('/matrix/api/dispatch/activity',{credentials:'same-origin',cache:'no-store',signal:controller.signal})
        if(controller.signal.aborted)return
        if([401,403].includes(response.status)){root.replaceChildren();location.reload();return}
        if(!response.ok)throw Error()
        const data=await response.json()
        if(!controller.signal.aborted)show(data)
      }catch{
        if(!controller.signal.aborted)root.innerHTML='<div class="card rf-empty" role="alert">调度记录不可用，请核对数据源和授权后刷新。</div>'
      }
    }
    const dispose=()=>{closed=true;orders?.();orders=null;current?.abort();snapshot=null;root.replaceChildren()}
    dispose.refresh=refresh
    refresh()
    return dispose
  }
})()
