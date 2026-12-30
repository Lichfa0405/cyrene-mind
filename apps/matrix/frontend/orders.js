// Only mounted for explicit management deployments. Text from executors is inert.
;(() => {
  const types = {text_review:'文本评审',python_syntax:'Python 语法检查'}
  const actions = {pause:'暂停',resume:'恢复排队',assign:'改派',append:'追加要求',
    cancel:'取消任务',approve:'审核通过',rework:'退回返工',create:'创建任务'}
  const states = {queued:'排队中',paused:'已暂停',running:'已派发',awaiting_review:'待审核',
    needs_user:'需人工核实',rework:'等待返工',completed:'已完成',failed:'失败',
    cancelling:'等待停止确认',cancelled:'已取消'}
  const label=(map,k)=>Object.hasOwn(map,k)?map[k]:'未知'
  function el(tag,text,cls){
    const node=document.createElement(tag)
    if(text!==undefined)node.textContent=text
    if(cls)node.className=cls
    return node
  }
  function button(text,handler,cls){
    const node=el('button',text,cls)
    node.type='button'
    node.onclick=handler
    return node
  }
  function field(parent,name,kind='input',max=2000){
    const label=el('label',name)
    const input=el(kind)
    input.required=true
    if(kind!=='select')input.maxLength=max
    input.autocomplete='off'
    input.spellcheck=false
    label.append(input)
    parent.append(label)
    return input
  }
  function option(select,name,value){
    const opt=el('option',name)
    opt.value=value
    select.append(opt)
  }
  window.mountOrders=(root,refresh)=>{
    let controller,watch,busy=false,dirty=false,generation=0,agents=[],offset=0
    const box=el('dialog',undefined,'ord-dialog')
    box.setAttribute('aria-labelledby','ord-heading')
    const heading=el('h2','任务管理')
    heading.id='ord-heading'
    const content=el('div',undefined,'ord-content')
    const notice=el('p','','ord-note')
    notice.setAttribute('role','status')
    const top=el('div',undefined,'ord-bar')
    const close=button('关闭',()=>box.close())
    top.append(heading,close)
    box.append(top,notice,content)
    document.body.append(box)
    const entry=button('管理任务',open,'ord-open')
    root.append(entry)
    const clear=()=>{
      generation++
      controller?.abort()
      clearInterval(watch)
      agents=[]
      busy=false
      close.disabled=false
      content.replaceChildren()
      notice.textContent=''
    }
    function reset(title){
      heading.textContent=title
      content.replaceChildren()
      notice.textContent=''
    }
    function locked(value){
      busy=value
      close.disabled=value
      for(const node of content.querySelectorAll('button,input,textarea,select'))node.disabled=value
    }
    async function request(body){
      const res=await fetch('/matrix/api/dispatch/desk',{method:'POST',credentials:'same-origin',cache:'no-store',
        headers:{'Content-Type':'application/json','X-Matrix-Desk':'1'},signal:controller.signal,body:JSON.stringify(body)})
      if([401,403].includes(res.status)){
        if(box.open){clear();box.close();location.reload()}
        throw Error('revoked')
      }
      if(!res.ok)throw Error(String(res.status))
      const data=await res.json()
      if(data.ok!==true)throw Error('unknown')
      return data
    }
    async function perform(body,onSuccess,write=false){
      if(busy||!box.open)return
      const seq=generation
      locked(true)
      notice.textContent=write?'正在提交…':'正在读取…'
      if(write)dirty=true
      try{
        const data=await request(body)
        if(seq!==generation||!box.open)return
        locked(false)
        notice.textContent=''
        onSuccess(data)
      }catch(err){
        if(seq!==generation||!box.open)return
        locked(false)
        reset('需要重新核对')
        notice.textContent=err.message==='409'?'任务、授权或操作凭据已变化，请重新打开任务。':
          err.message==='400'?'提交内容不符合要求，请核对后再操作。':
          write?'提交结果未确认，请先核对任务列表，切勿重复提交。':'暂时无法读取任务。'
        content.append(button('重新读取列表',()=>list()))
      }
    }
    function open(){
      controller=new AbortController()
      offset=0
      dirty=false
      box.showModal()
      list()
      const seq=generation
      watch=setInterval(async()=>{
        try{await request({op:'ping'})}
        catch{if(seq===generation&&box.open){clear();box.close()}}
      },20000)
    }
    box.oncancel=e=>{if(busy)e.preventDefault()}
    box.onclose=()=>{
      clear()
      if(dirty){dirty=false;refresh()}
    }
    function list(message=''){
      reset('任务管理')
      perform({op:'list',offset},data=>{
        agents=data.agents
        notice.textContent=message||'只列出网页创建的独立任务，待审核任务优先。'
        const bar=el('div',undefined,'ord-bar')
        const add=button('新建任务',create,'primary')
        add.disabled=!agents.length
        bar.append(el('b','第 '+(offset/100+1)+' 页'),add)
        content.append(bar)
        if(!agents.length)content.append(el('p','暂无已授权且支持当前任务类型的领取式执行器。'))
        if(!data.orders.length)content.append(el('p','此页暂无任务。'))
        for(const row of data.orders){
          const item=button('',()=>detail(row.order),'ord-item')
          item.append(el('span',row.title),el('small','#'+row.tag+' · '+label(states,row.state)))
          content.append(item)
        }
        const pages=el('div',undefined,'ord-actions')
        if(offset)pages.append(button('上一页',()=>{offset-=100;list()}))
        if(data.more)pages.append(button('下一页',()=>{offset+=100;list()}))
        content.append(pages)
      })
    }
    function pick(select,profile,current){
      select.replaceChildren()
      option(select,'请选择执行器','')
      for(const a of agents){
        if(a.tag!==current&&a.profiles.includes(profile))option(select,a.tag,a.handle)
      }
    }
    function submit(form,text,fn){
      const next=el('button',text,'primary')
      next.type='submit'
      const bar=el('div',undefined,'ord-actions')
      bar.append(button('返回列表',()=>list()),next)
      form.append(bar)
      form.onsubmit=e=>{
        e.preventDefault()
        if(!busy&&form.reportValidity())fn()
      }
    }
    function create(){
      reset('新建任务')
      const form=el('form')
      content.append(form)
      const title=field(form,'标题','input',120)
      const profile=field(form,'任务类型','select')
      for(const k of Object.keys(types))if(agents.some(a=>a.profiles.includes(k)))option(profile,types[k],k)
      const executor=field(form,'执行器短编号','select')
      profile.onchange=()=>pick(executor,profile.value)
      profile.onchange()
      const description=field(form,'评审材料或待检查的 Python 源码','textarea',4000)
      form.append(el('small','只提交允许交给该执行器的内容。语法检查不会执行代码。创建后进入队列，交付后须人工审核。'))
      const key=crypto.randomUUID().replaceAll('-','')
      submit(form,'核对任务',()=>{
        if(!title.value.trim()||!description.value.trim()){notice.textContent='请填写标题和内容。';return}
        const body={op:'create',key,title:title.value,profile:profile.value,executor:executor.value,description:description.value}
        confirmOrder(body, title.value+' · '+label(types,profile.value)+' · '+executor.selectedOptions[0].textContent,description.value)
      })
      title.focus()
    }
    function confirmOrder(body,title,extra){
      reset('确认'+label(actions,body.op))
      content.append(el('b',title))
      if(extra)content.append(el('pre',extra))
      const warnings={cancel:'已领取的任务需等执行器确认停止。未领取的任务将停止派发。',
        approve:'确认已核对本次交付。通过后该任务将结束。',rework:'退回会结束这次审核。达到尝试上限后需人工处理。',
        create:'任务将进入调度队列，可能被已授权的执行器领取。'}
      notice.textContent=warnings[body.op]||'确认对当前版本应用此次变更。'
      const bar=el('div',undefined,'ord-actions')
      const back=button('放弃并返回列表',()=>list())
      bar.append(back,button('确认'+label(actions,body.op),()=>perform(body,data=>{
        offset=0
        list((data.replayed?'已找到原任务':'操作已提交')+' · #'+data.tag+'，请核对当前状态。')
      },true),'primary'))
      content.append(bar)
      back.focus()
    }
    function detail(order){
      perform({op:'detail',order},item=>{
        reset('任务详情')
        const name='#'+item.tag+' · '+item.title
        content.append(el('b',name),el('small',label(states,item.state)+' · '+label(types,item.profile)+' · 执行器 '+item.executor+' · 尝试 '+item.attempt+' 次'),
          el('h3','提交内容'),el('pre',item.description))
        for(const req of item.requirements)content.append(el('h3','补充要求'),el('pre',req))
        if(item.summary||item.tests.length){
          content.append(el('h3','第 '+item.attempt+' 次交付 · 仅作审核依据'),el('pre',item.summary))
          for(const t of item.tests)content.append(el('small',t.name+' · 退出码 '+t.exit_code))
        }
        if(item.state==='needs_user')content.append(el('p','请在调度端核对原尝试，网页不提供强制重派。'))
        const bar=el('div',undefined,'ord-actions')
        bar.append(button('返回列表',()=>list()))
        const editor=el('div')
        content.append(bar,editor)
        for(const op of item.actions){
          if(!Object.hasOwn(actions,op))continue
          bar.append(button(actions[op],()=>{
            const body={op,ticket:item.ticket}
            if(!['append','assign','rework'].includes(op))return confirmOrder(body,name+' · 尝试 '+item.attempt+' 次')
            const form=el('form')
            editor.replaceChildren(form)
            const assign=op==='assign'
            const input=field(form,assign?'新执行器':op==='append'?'新增要求':'返工原因',assign?'select':'textarea')
            if(assign)pick(input,item.profile,item.executor)
            submit(form,'核对'+actions[op],()=>{
              if(!input.value.trim()){notice.textContent='请填写有效内容。';return}
              body[assign?'executor':'text']=input.value
              confirmOrder(body,name,assign?input.selectedOptions[0].textContent:input.value)
            })
            input.focus()
          },op==='approve'?'primary':''))
        }
      })
    }
    return ()=>{dirty=false;clear();box.onclose=null;if(box.open)box.close();box.remove()}
  }
})()
