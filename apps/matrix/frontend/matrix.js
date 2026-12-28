const $=s=>document.querySelector(s)
const icons={
 home:'M3 3h7v7H3z M14 3h7v7h-7z M3 14h7v7H3z M14 14h7v7h-7z',
 db:'M4 6a8 3 0 1 0 16 0a8 3 0 1 0-16 0v12a8 3 0 0 0 16 0V6M4 12a8 3 0 0 0 16 0',
 star:'M11 3Q11 12 2 13Q11 13 11 22Q12 13 20 13Q11 12 11 3ZM19 2v6m-3-3h6',
 flag:'M5 21V4C11 0 14 8 21 4v10c-7 4-10-4-16 0',
 grid:'M9 7h6M12 7v6M5 17v-4h14v4M3 17h5v4H3zM16 17h5v4h-5zM9 3h6v5H9z',
 book:'M5 3h14v18H5zM9 8h6M9 12h4',
 search:'M17 10a7 7 0 1 1-14 0a7 7 0 1 1 14 0M15 15l6 6',
 info:'M22 12a10 10 0 1 1-20 0a10 10 0 1 1 20 0M12 11v6M12 7v.5',
 menu:'M3 5h18M3 12h18M3 19h18',close:'M5 5l14 14M5 19L19 5',check:'M4 12l5 5L20 6',
 date:'M4 5h16v16H4zM8 3v4M16 3v4M4 10h16',
 chart:'M4 20v-6M10 20V4M16 20V9M22 20H2',
 focus:'M21 12a9 9 0 1 1-18 0a9 9 0 1 1 18 0M16 12a4 4 0 1 1-8 0a4 4 0 1 1 8 0',
 shield:'M12 2L3 6v5q0 7 9 11q9-4 9-11V6ZM8 12l3 3 5-6',
 alert:'M12 3L2 21H22ZM12 10v4M12 17v.1',cloud:'M7 18a5 5 0 0 1-1-10a7 7 0 0 1 13 2a4 4 0 0 1-1 8z'}
function icon(k,size=20){return '<svg aria-hidden="true" width="'+size+'" height="'+size+'" viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="1.8" stroke-linecap="round" stroke-linejoin="round"><path d="'+icons[k]+'"/></svg>'}
const pages={home:'矩阵总览',flag:'项目进度',grid:'模块矩阵',db:'记忆中心',star:'德谬歌评测',alert:'待解决问题',book:'数据来源'}
const d=snapshot, total=d.positive+d.negative,count=d.memory.reduce((a,b)=>a+b,0), mode=d.demo?'示例数据':'验收快照'
const stages=[
 ['R2.4','思考内核','已合并','思考、记忆读取与模型调用组件已进入 Mind 主线。'],
 ['R2.5-00','独立宿主接入','已合并','Memory #34 已合并。新入口默认关闭，可单独接入只读记忆快照。'],
 ['R2.5-01','实机隔离验收','已通过','在隔离宿主使用合成记忆和模拟模型，验证任务、引用、取消、重启恢复和权限隔离。'],
 ['R2.5-02','真实记忆检索','已通过','完成本地快照检索与隔离测试。旧记录和相似事件的排序仍需优化。'],
 ['R2.5-03','真实模型试运行','待整改','已跑通真实模型调用。首次评测暴露引用和多证据综合问题，重新设计评分口径。'],
 ['R2.5-03A','评测与稳定性复查','已复验','新批次固定并发并限制在途任务。提交拒绝已消除，首次执行仍有异常。'],
 ['R2.5-03B','证据与推理整改','待启动','优先验证每条关键结论是否有证据支持，补足多证据综合和无依据拒答。'],
 ['R2.5-03C','评测基准完善','待启动','建立可复用的对照题集，区分评分误差、检索遗漏与运行异常。'],
 ['R2.5-04','日常入口接入','暂缓','等待能力整改及下一轮验收。生产接入与自动写回均未授权。']]
const issues=[
 ['无依据时仍给出结论','P0','无依据题中有 '+d.fabricated+'/'+d.negative+' 被评为编造。样本有限，优先扩充错误前提、相似经历和部分缺失场景。','R2.5-03B'],
 ['多条证据未完整引用','P0',d.multi.join('/')+' 道多证据题引用了全部目标证据。需要分别检查检索覆盖和结论支持关系。','R2.5-03B'],
 ['首次执行不稳定','P0','首轮失败 '+d.first[1]+' 题，中断 '+d.first[3]+' 题。后续重试完成 '+d.retry+' 题，不能用重试结果替换首次状态。','R2.5-03C'],
 ['严格与宽松评分分歧','P1','严格要求引用集合完全相同，宽松允许多余引用。需要复核额外证据是否相关。','R2.5-03C'],
 ['旧记忆排序遗漏','P1','关键词匹配按时间倒序截断，较早的相关记录可能被近期内容挤出。建议做独立排序对照实验。','检索实验']]
const measures=['自主追加检索','追加检索成功','结论匹配 · 宽松','引用包含目标证据','最终正确 · 宽松','最终正确 · 严格','多证据完整引用']
const notes=['主动请求进一步取材。','按回执口径统计追加检索成功，命中材料不保证最终回答正确。','依据词项或引文相似度判定，尚未进行人工语义核验。','引用覆盖目标集合，允许包含额外引用。','宽松结论与宽松引用同时满足。','结论词项匹配且引用集合完全一致。','仅统计需要两条独立证据的问题。']
const sources=['事件记录 · Event','长期画像 · L0','工作记忆 · L1','情节记忆 · L2','任务 · Task','关系状态 · Relationship']
const fmt=n=>n.toLocaleString('en-US'), pct=(n,m=d.positive)=>(100*n/m).toFixed(1)+'%'
const chip=(t,c='')=>'<span class="tag '+c+'">'+t+'</span>'
const title=(name,to,label='查看全部')=>'<div class="top"><h2>'+name+'</h2>'+(to?'<a class="link" href="#'+to+'">'+label+'</a>':'')+'</div>'
const card=(t,body,link,label)=>'<div class="card">'+title(t,link,label)+body+'</div>'
function navLink(k){return '<a href="#'+k+'">'+icon(k)+pages[k]+'</a>'}
$('nav').innerHTML='<small>工作空间</small>'+['home','flag','grid'].map(navLink).join('')+'<small>分析与复查</small>'+['db','star','alert'].map(navLink).join('')
$('#foot').innerHTML=navLink('book')+'<div class="data">'+icon('cloud',18)+mode+' · 只读</div>'
$('#find').innerHTML=icon('search',17)+'<span>搜索矩阵</span><kbd>/</kbd>'
$('#info').innerHTML=icon('info');$('#menu').innerHTML=icon('menu')
function step(i){
 const [code,name,state]=stages[i]
 return '<button class="step" data-detail="s'+i+'"><span class="node '+(i<4?'done':i===5?'now':'')+'">'+(i<4?icon('check',14):'')+'</span><b><small>'+code+'</small> '+name+'</b>'+chip(state,i<4?'green':i===5?'':i===4?'gold':'grey')+'</button>'
}
function metric(i){
 const [x,n]=i===6?d.multi:[d.metrics[i],d.positive],v=pct(x,n)
 return '<button class="bar '+(x/n<.2?'low':'')+'" data-detail="m'+i+'"><span class="row"><span>'+measures[i]+'</span><b>'+v+'</b></span><span class="track"><i style="width:'+v+'"></i></span></button>'
}
function stat([to,k,t,v,caption],i){
 return '<a class="stat" href="#'+to+'"><span class="row"><span class="icon i'+i+'">'+icon(k,19)+'</span>'+t+'</span><span class="value">'+v+'</span><small>'+caption+'</small></a>'
}
const stats=a=>'<div class="stats">'+a.map(stat).join('')+'</div>'
const cols=(a,b)=>'<div class="cols">'+a+b+'</div>'
const note=t=>'<div class="note">'+t+'</div>'
function issue(i){
 const [name,p,,task]=issues[i]
 return '<button class="item" data-detail="i'+i+'">'+chip(p,p==='P0'?'red':'gold')+'<strong>'+name+'</strong><small>'+task+'</small></button>'
}
function home(){
 return '<div class="hero">'+landscape()+'<div class="pill">'+icon('star',16)+'R2.5-03A　·　复验完成</div><h2>德谬歌真实模型复验</h2><p>检索链路已跑通，下一步优先解决无依据回答和多证据引用。</p><a href="#star" class="btn">'+icon('book',17)+'查看复验报告</a></div>'+
 stats([['db','db','可读记忆',fmt(count),'6 类来源 · R2.5-02'],['star','book','复验题目',total,d.positive+' 道有效题 · '+d.negative+' 道无依据题'],['star','focus','追加检索成功率',pct(d.metrics[1]),d.metrics[1]+' / '+d.positive+' 道有效题'],['alert','alert','优先整改',issues.filter(x=>x[1]==='P0').length,'P0 问题 · 待处理']])+
 cols(card('主线进度',[2,3,4,5,6].map(step).join(''),'flag','全部阶段'),card('能力评测',[0,1,4,6].map(metric).join(''),'star','查看详情'))+
 card('优先处理',[0,1,2].map(issue).join(''),'alert')
}
function tabs(options){
 return '<div class="tabs">'+Object.entries(options).map(([k,v],i)=>'<button class="'+(i?'':'selected')+'" data-filter="'+k+'">'+v+'</button>').join('')+'</div><div id="results"></div>'
}
function fill(k){
 $('#results').innerHTML=location.hash==='#flag'?stages.map((s,i)=>k==='all'||(k==='past'?i<4||i===5:i===4||i>5)?step(i):'').join(''):issues.map((a,i)=>k==='all'||k===a[1]?issue(i):'').join('')
}
function report(){
 return '<div class="card">'+title('R2.5-03A · 固定并发复验','alert','查看问题')+'<p>'+total+' 道题覆盖真实记忆检索、引用和推理。能力指标以 '+d.positive+' 道有效题为基数，多证据题和无依据题单独统计。</p>'+note('评分来自批次汇总。严格口径要求引用集合完全一致，宽松口径可能接受不相关的附加引用。两者均未经过逐题人工复核。')+'</div>'+
 cols(card('能力指标',measures.map((_,i)=>metric(i)).join('')),card('首次执行 · '+total+' 题',
 ['正常完成','失败','证据不足','中断'].map((t,i)=>'<div class="item"><strong>'+t+'</strong>'+d.first[i]+' 题</div>').join('')+note('异常任务重试后完成 '+d.retry+' 题，首次状态单独保留。汇总回执未明确各项评分采用哪个执行版本。')+note('无依据题中 '+d.fabricated+'/'+d.negative+' 被判定为编造。日常接入暂缓。')))
}
function memory(){
 return card('R2.5-02 · 可读记忆分布','<p>快照中共有 '+fmt(count)+' 条可读取记录。这里只展示分类数量，未加载任何记忆正文。</p>'+sources.map((s,i)=>'<div class="item"><strong>'+s+'</strong>'+fmt(d.memory[i])+' 条'+chip(pct(d.memory[i],count),'grey')+'</div>').join('')+note('自动事实和原始日志尚未纳入本轮读取范围。此页保留历史汇总，不连接生产数据库。'))
}
const modules=[['db','Cyrene Memory','独立宿主已合并，实机快照检索通过。','隔离验收'],['star','德谬歌','真实模型已复验，证据与推理仍待整改。','待整改'],['flag','Cyrene Mind Core','心智核心及承诺系统已有独立验收记录。','已验收'],['book','Agent 能力目录','EXP-03 使用合成数据提供候选建议，尚未接入执行器。','离线原型'],['home','Cyrene Matrix','独立只读页面，展示批次记录和阶段进展。','可预览'],['flag','AstrBot 入口','原有插件独立运行，德谬歌日常入口暂缓。','待接入']]
function grid(){return '<p>以下为项目接入进度，未探测在线状态。</p><div class="cols">'+modules.map(([k,t,desc,status])=>'<a href="#'+k+'" class="card"><div class="top"><span class="icon">'+icon(k)+'</span>'+chip(status)+'</div><h2>'+t+'</h2><p>'+desc+'</p></a>').join('')+'</div>'}
function book(){
 return card('关于这个版本','<p>'+(d.demo?'当前为公开演示版。所有评测及记忆数量均为合成示例，阶段说明用于演示导航。':'数据来自昔涟提交的 R2.5-02 与 R2.5-03A 脱敏汇总回执，尚未独立复算逐题原始评分。')+'</p>'+note('此版本不自动刷新。没有接入 AstrBot、模型服务、生产数据库或任务执行器。')+
 [['Mind','cyrene-mind','1ae4bffdea82de55d88e021aefac9c325267ca09'],['Memory','cyrene-memory','183e52bd1ebc5e60adeda0511d9b4e128ad333c3']].map(([t,r,h])=>'<a class="item" rel="noreferrer" target="_blank" href="https://github.com/Lichfa0405/'+r+'/commit/'+h+'"><strong>'+t+' · '+h.slice(0,7)+'</strong>GitHub</a>').join('')+'<button class="btn" id="download">导出当前汇总 JSON</button>')
}
const views={home,db:memory,star:report,grid,book,flag:()=>card('里程碑',tabs({all:'全部',past:'已完成',next:'待处理'})),alert:()=>card('整改清单',tabs({all:'全部',P0:'P0 优先',P1:'P1 后续'}))}
function render(){
 let k=location.hash.slice(1)
 if(!Object.hasOwn(views,k)) k='home'
 $('aside').classList.remove('open')
 $('dialog').close()
 document.querySelectorAll('aside a:not(.brand)').forEach(a=>a.classList.toggle('active',a.hash==='#'+k))
 $('#crumb').innerHTML='Cyrene Mind<span>/</span><b>'+pages[k]+'</b>'
 document.title=pages[k]+' · Cyrene Matrix'
 $('main').innerHTML='<section><div class="heading"><h1>'+pages[k]+'</h1><div class="date">'+icon('date',17)+mode+'　'+d.date.replaceAll('-','.')+'</div></div>'+views[k]()+'<footer>Cyrene Matrix　·　'+mode+'，未连接实时服务</footer></section>'
 if($('#results'))fill('all')
 window.scrollTo(0,0)
}
function popup(t,body){
 $('#popup').innerHTML=title(t).replace('</h2>','</h2><button id="close" aria-label="关闭">'+icon('close')+'</button>')+body
 $('#close').onclick=()=>$('dialog').close()
 if(!$('dialog').open)$('dialog').showModal()
}
function detail(key){
 const i=Number(key.slice(1))
 if(key[0]==='s'){const [c,t,status,desc]=stages[i];popup(c+' · '+t,chip(status)+'<p class="wide">'+desc+'</p>'+(i===5?'<a class="btn" href="#star">查看评测</a>':''))}
 if(key[0]==='m'){let [x,n]=i===6?d.multi:[d.metrics[i],d.positive];popup(measures[i],'<b class="value">'+pct(x,n)+'</b><p>'+x+' / '+n+' 道题</p>'+note(notes[i]))}
 if(key[0]==='i'){const [t,p,body,task]=issues[i];popup(t,chip(p,'red')+'　'+task+'<p class="wide">'+body+'</p>')}
}
function search(){
 popup('搜索矩阵','<input type="search" aria-label="搜索页面、阶段和问题" placeholder="搜索页面、阶段和问题"><div id="matches"></div>')
 const el=$('input')
 const list=[...Object.entries(pages).map(([k,t])=>[t,k]),...stages.map(([c,t],i)=>[c+' · '+t,'s'+i]),...issues.map(([t],i)=>[t,'i'+i]),...modules.map(([k,t])=>[t,k])]
 el.oninput=()=>{$('#matches').innerHTML=list.filter(([t])=>t.toLowerCase().includes(el.value.trim().toLowerCase())).map(([t,k])=>Object.hasOwn(pages,k)?'<a class="item" href="#'+k+'">'+t+'</a>':'<button class="item" data-detail="'+k+'">'+t+'</button>').join('')||note('没有找到匹配项')}
 el.oninput();el.focus()
}
$('#find').onclick=search;$('#info').onclick=()=>location.hash='book';$('#menu').onclick=()=>$('aside').classList.toggle('open')
document.addEventListener('keydown',e=>{if(e.key==='/'&&!$('dialog').open){e.preventDefault();search()}if(e.key==='Escape')$('aside').classList.remove('open')})
document.addEventListener('click',e=>{
 const btn=e.target.closest('button,a')
 if(e.target===$('dialog'))$('dialog').close()
 if(!e.target.closest('aside,#menu')||e.target.closest('a'))$('aside').classList.remove('open')
 if(!btn)return
 if(btn.matches('a'))$('dialog').close()
 if(btn.dataset.detail)detail(btn.dataset.detail)
 if(btn.dataset.filter){
 document.querySelectorAll('.tabs button').forEach(b=>b.classList.toggle('selected',b===btn));fill(btn.dataset.filter)
 }
 if(btn.id==='download'){
 const a=document.createElement('a')
 a.href=URL.createObjectURL(new Blob([JSON.stringify({...d,metrics:Object.fromEntries(measures.slice(0,6).map((t,i)=>[t,d.metrics[i]])),memory:Object.fromEntries(sources.map((s,i)=>[s,d.memory[i]])),firstLabels:['completed','failed','insufficient','interrupted']},null,2)],{type:'application/json'}))
 a.download='matrix-'+d.date+'.json';a.click();setTimeout(()=>URL.revokeObjectURL(a.href),1000)
 }
})
window.addEventListener('hashchange',render)
render()
