const $=s=>document.querySelector(s)
let disposeThinker=null
function clearThinker(){
 if(disposeThinker)disposeThinker()
 disposeThinker=null
}
let disposeChat=null
function clearChat(){
 if(disposeChat)disposeChat()
 disposeChat=null
}
const icons={
 work:'M3 5h7l2 2h9v13H3z M7 13l3 3 6-6',
 dispatch:'M3 4h7v6H3z M14 14h7v6h-7z M10 7h7v7 M7 10v7h7',
 reflect:'M12 2a10 10 0 1 1-9 6M2 3v6h6 M12 7v5l3 2',
 thinker:'M3 12h4l3-8 4 16 3-8h4',
 chat:'M4 4h16v13H9l-5 4z M8 9h8 M8 13h5',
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
 alert:'M12 3L2 21H22ZM12 10v4M12 17v.1',cloud:'M7 18a5 5 0 0 1-1-10a7 7 0 0 1 13 2a4 4 0 0 1-1 8z',
 refresh:'M20 12a8 8 0 1 1-2.6-5.9M20 4v5h-5'}
function icon(k,size=20){return '<svg aria-hidden="true" width="'+size+'" height="'+size+'" viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="1.8" stroke-linecap="round" stroke-linejoin="round"><path d="'+(icons[k]||icons.db)+'"/></svg>'}
const esc=v=>String(v??'').replace(/[&<>"']/g,c=>({'&':'&amp;','<':'&lt;','>':'&gt;','"':'&quot;',"'":'&#39;'}[c]))
const pages={home:'矩阵总览',chat:'独立聊天',flag:'项目进度',grid:'模块矩阵',db:'记忆中心',work:'项目与任务',dispatch:'Agent 调度',reflect:'反思中心',thinker:'思考任务',star:'德谬歌评测',alert:'待解决问题',book:'数据来源'}
const acc=window.MATRIX_ACCEPTANCE||{label:'R2.5-03A 验收记录（静态）',date:'2026-12-28',valid:0,absent:0,lenientOutcome:0,strictOutcome:0,lenientCitation:0,strictCitation:0,lenientConclusion:0,strictConclusion:0,multiAll:0,multiAny:0,multiTotal:0,first:{completed:0,failed:0,insufficient:0,interrupted:0},retry:0,fabrication:0,note:'暂无验收记录。'}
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
 ['无依据时仍给出结论','P0',esc(acc.absent)+' 道无依据题中 '+esc(acc.fabrication)+'% 被评为编造。样本有限，优先扩充错误前提、相似经历和部分缺失场景。','R2.5-03B'],
 ['多条证据未完整引用','P0','多证据题全部引用通过率 '+esc(acc.multiAll)+'%，任一证据 '+esc(acc.multiAny)+'%（共 '+esc(acc.multiTotal)+' 题）。需要分别检查检索覆盖和结论支持关系。','R2.5-03B'],
 ['首次执行不稳定','P0','首轮失败 '+esc(acc.first.failed)+' 题，中断 '+esc(acc.first.interrupted)+' 题。后续重试完成 '+esc(acc.retry)+' 题，不能用重试结果替换首次状态。','R2.5-03C'],
 ['严格与宽松评分分歧','P1','严格要求引用集合完全相同，宽松允许多余引用。需要复核额外证据是否相关。','R2.5-03C'],
 ['旧记忆排序遗漏','P1','关键词匹配按时间倒序截断，较早的相关记录可能被近期内容挤出。建议做独立排序对照实验。','检索实验']]
const moduleDefs=[
 ['home','Cyrene Matrix'],['flag','项目进度'],['grid','模块矩阵'],['db','记忆中心'],
 ['work','项目与任务'],['thinker','思考任务'],['dispatch','Agent 调度'],['reflect','反思中心'],['star','德谬歌评测'],['alert','待解决问题'],['book','数据来源']]
const fmt=n=>n==null?'—':Number(n).toLocaleString('en-US')
const pct=(n,m)=>m?((100*Number(n||0))/Number(m)).toFixed(1)+'%':'—'
const chip=(t,c='')=>'<span class="tag '+c+'">'+esc(t)+'</span>'
const title=(name,to,label='查看全部')=>'<div class="top"><h2>'+esc(name)+'</h2>'+(to?'<a class="link" href="#'+to+'">'+esc(label)+'</a>':'')+'</div>'
const card=(t,body,link,label)=>'<div class="card">'+title(t,link,label)+body+'</div>'
function navLink(k){return '<a href="#'+k+'">'+icon(k)+pages[k]+'</a>'}
function fmtTime(v){
 if(!v) return '暂无记录'
 const dt=new Date(v)
 if(Number.isNaN(dt.getTime())) return esc(v)
 return esc(dt.toLocaleString('zh-CN',{year:'numeric',month:'2-digit',day:'2-digit',hour:'2-digit',minute:'2-digit'}))
}
function safePct(n){const x=Number(n);return Number.isFinite(x)?Math.max(0,Math.min(100,x)).toFixed(1)+'%':'0.0%'}
function barRow(label,n,total,extra=''){
 const raw=total?(100*Number(n||0))/Number(total):0
 const v=total?pct(n,total):'—'
 return '<div class="bar"><span class="row"><span>'+esc(label)+'</span><b>'+v+'</b></span><span class="track"><i style="width:'+safePct(raw)+'"></i></span>'+(extra?'<small>'+extra+'</small>':'')+'</div>'
}
function apiState(){
 if(state.loading&&!state.live) return {label:'加载中',cls:'grey'}
 if(state.error) return state.live?{label:state.stale?'数据过期':'刷新失败',cls:'gold'}:{label:'数据异常',cls:'red'}
 if(state.live?.degraded) return {label:'实时 · 部分降级',cls:'gold'}
 if(state.live) return {label:'实时数据',cls:'green'}
 return {label:'尚未加载',cls:'grey'}
}
const state={live:null,error:null,loading:false,stale:false,lastSuccess:null,lastAttempt:null,lastRenderedHash:null}
function loadData(){
 state.loading=true;state.lastAttempt=new Date().toISOString();render()
 return fetch('/matrix/api/overview',{credentials:'same-origin',cache:'no-store'}).then(r=>r.json().catch(()=>null).then(body=>{
  if(r.status===401||r.status===403){clearMemoryCenter();state.live=null;state.loading=false;state.error='authentication_required';state.stale=false;render();if(typeof location.reload==='function')location.reload();return}
  if(!r.ok||!body||body.ok!==true){state.loading=false;state.error=(body&&body.error)?String(body.error):'http_'+r.status;state.stale=!!state.live;render();return}
  state.live=body;state.loading=false;state.error=null;state.stale=false;state.lastSuccess=body.generated_at||new Date().toISOString();render()
 })).catch(()=>{state.loading=false;state.error='network_error';state.stale=!!state.live;render()})
}
function latestOverall(live){
 if(!live)return null
 const vals=[...Object.values(live.memory?.latest_updates||{}),live.tasks?.latest_update,live.reflection?.latest_update,live.archives?.latest_update,live.core?.latest_event,live.core?.latest_memory,live.thinker?.latest_update]
 let best=null,bestT=-Infinity
 for(const v of vals){if(!v)continue;const t=Date.parse(v);if(!Number.isNaN(t)&&t>bestT){bestT=t;best=v}}
 return best
}
function errorBanner(){
 if(state.error){
  const msg=state.error==='network_error'?'无法连接 Matrix 聚合服务。':(state.error==='authentication_required'?'登录已失效，请刷新页面重新登录。':'聚合服务返回异常（'+esc(state.error)+'）。')
  return '<div class="alert-banner bad">'+chip('接口异常','red')+'<span>'+msg+(state.live?' 当前显示上次成功数据，已标记为过期（'+fmtTime(state.lastSuccess)+'）。':' 未展示任何合成数据。')+'</span></div>'
 }
 if(!state.live)return '<div class="alert-banner">'+chip(state.loading?'加载中':'暂无数据','grey')+'<span>'+(state.loading?'正在读取只读聚合统计…':'等待刷新。')+'</span></div>'
 if(state.live.degraded)return '<div class="alert-banner">'+chip('部分降级','gold')+'<span>不可用数据源：'+esc((state.live.unavailable||[]).join('、'))+'。未展示合成数据。</span></div>'
 return ''
}
function emptyLive(label){return '<p>'+esc(label||'暂无实时数据')+'。'+(state.error?'请查看上方接口异常提示。':'请先登录或手动刷新。')+'</p>'}
function stat([to,k,t,v,caption],i){
 return '<a class="stat" href="#'+to+'"><span class="row"><span class="icon i'+i+'">'+icon(k,19)+'</span>'+esc(t)+'</span><span class="value">'+esc(v)+'</span><small>'+esc(caption)+'</small></a>'
}
function stats(a){return '<div class="stats six">'+a.map(stat).join('')+'</div>'}
function cols(a,b){return '<div class="cols">'+a+b+'</div>'}
function note(t){return '<div class="note">'+t+'</div>'}
function hero(){
 const m=apiState(),live=state.live
 return '<div class="hero">'+landscape()+'<div class="pill">'+icon('star',16)+esc(m.label)+'　·　只读聚合</div><h2>昔涟的真实运行现场</h2><p>记忆层、任务、反思与模块状态来自生产只读连接，记忆正文需单独授权，不展示密钥或写回入口。</p><a href="#db" class="btn">'+icon('chart',17)+'查看记忆分布</a></div>'
}
function memoryDist(){
 if(!state.live?.memory)return card('真实记忆分布',emptyLive('暂无实时记忆统计'))
 const l=state.live.memory.layers,s=state.live.memory.streams,total=l.layers_total||0
 return card('真实记忆分布','<p>L0+L1+L2 共 <b>'+fmt(total)+'</b> 条；关系状态 '+fmt(l.relationship)+' 条。事件流、原始日志、自动事实和向量单列，不叠加进记忆层。</p>'+'<div class="mini-bars">'+barRow('L0 · 长期画像',l.l0,total)+barRow('L1 · 工作记忆',l.l1,total)+barRow('L2 · 情节记忆',l.l2,total)+'</div><div class="runtime-list">'+'<div class="item"><span>事件流</span><b>'+fmt(s.events)+'</b></div><div class="item"><span>向量记录（授权主体关联）</span><b>'+fmt(s.embeddings)+'</b></div><div class="item"><span>自动事实</span><b>'+fmt(s.auto_facts)+'</b></div><div class="item"><span>原始日志</span><b>'+fmt(s.raw_logs)+'</b></div></div>', 'db','记忆中心')
}
function taskDist(){
 const t=state.live?.tasks
 if(!t)return card('任务状态分布',emptyLive('暂无实时任务统计'))
 const total=t.total||0
 return card('任务状态分布','<p>共 <b>'+fmt(total)+'</b> 项任务；active / paused / done 互斥统计，其他状态单列。</p><div class="mini-bars">'+barRow('active · 进行中',t.active,total)+barRow('paused · 暂停',t.paused,total)+barRow('done · 已完成',t.done,total)+(t.other?barRow('其他状态',t.other,total):'')+'</div>'+note('最近更新：'+fmtTime(t.latest_update)))
}
function reflectionCard(){
 const r=state.live?.reflection,a=state.live?.archives
 if(!r)return card('反思与归档',emptyLive('暂无实时反思统计'))
 const states=Object.entries(r.states||{}).map(([k,v])=>'<div class="item"><span>'+esc(k)+'</span><b>'+fmt(v)+'</b></div>').join('')||'<p>暂无批次</p>'
 const archStates=Object.entries(a?.states||{}).map(([k,v])=>'<div class="item"><span>'+esc(k)+'</span><b>'+fmt(v)+'</b></div>').join('')||'<p>暂无归档批次</p>'
 return card('反思与归档','<a class="rf-link" href="#reflect">打开反思中心 →</a><p>运行模式：<b>'+esc(r.mode||'未设置')+'</b>；工作区 '+fmt(r.active_work)+' 项。</p><div class="runtime-list"><div class="item"><span>反思批次</span><b>'+fmt(r.total)+'</b></div>'+states+'<div class="item"><span>归档批次</span><b>'+fmt(a?.total)+'</b></div>'+archStates+'</div>'+note('最近反思更新：'+fmtTime(r.latest_update)+'　·　保留生产 thinker_review 配置'))
}
function runtimeStatus(r){
 if(!r)return '未获取'
 const memUp=r.memory_standalone?.status==='up',botUp=r.astrbot?.status==='up'
 if(memUp&&botUp&&!state.live?.degraded)return '正常'
 if(!memUp||!botUp)return '需关注'
 return '部分降级'
}
function runtimeCard(){
 const r=state.live?.runtime
 if(!r)return card('模块运行状态',emptyLive('暂无实时运行状态'))
 const list=[
  ['Cyrene Memory',r.memory_standalone?.status==='up'?'在线':'离线',r.memory_standalone?.endpoint],
  ['AstrBot 入口',r.astrbot?.status==='up'?'在线':'离线','仅探测进程状态'],
  ['Cyrene Matrix','在线',r.matrix?.listen],
  ['数据源',Object.values(r.data?.databases||{}).every(v=>v==='ok')?'全部可读':'存在异常',Object.entries(r.data?.databases||{}).map(([k,v])=>k+' '+v).join(' · ')]
 ]
 return card('模块运行状态','<div class="runtime-list">'+list.map(([n,s,d])=>'<div class="item"><span><strong>'+esc(n)+'</strong><small>'+esc(d||'')+'</small></span>'+chip(s,s==='在线'||s==='全部可读'?'green':'red')+'</div>').join('')+'</div>'+note('Matrix 提交 '+esc(r.matrix?.commit||'unknown')+'　·　部署基线 '+esc((r.deployed_commit||'未记录').slice(0,12))))
}
function taskPendingStat(){
 const alerts=(state.live?.unavailable||[]).length+(state.live?.degraded?0:0)
 const p0=issues.filter(x=>x[1]==='P0').length
 return [String(issues.length),'验收待办（静态）· P0 '+p0+(alerts?' · 运行告警 '+alerts:'')]
}
function home(){
 const live=state.live,l=live?.memory?.layers,t=live?.tasks,r=live?.reflection
 const pending=taskPendingStat()
 return hero()+
 stats([
 ['db','db','记忆资产',l?fmt(l.layers_total):'—',l?('L0 '+fmt(l.l0)+' · L1 '+fmt(l.l1)+' · L2 '+fmt(l.l2)):'等待实时数据'],
 ['date','date','最近更新',live?fmtTime(latestOverall(live)):'—','事件流 / 记忆层 / 任务最近写入'],
 ['work','focus','活跃任务',t?fmt(t.active):'—',t?('暂停 '+fmt(t.paused)+' · 完成 '+fmt(t.done)):'等待实时数据'],
 ['star','star','反思状态',r?esc(r.mode||'未设置'):'—',r?('已提交 '+fmt(r.states?.committed||0)+' 批'):'等待实时数据'],
 ['shield','cloud','模块运行状态',runtimeStatus(live?.runtime),live?.runtime?('Memory '+live.runtime.memory_standalone?.status+' · AstrBot '+live.runtime.astrbot?.status):'等待实时数据'],
 ['alert','alert','待处理事项',pending[0],pending[1]]
 ])+errorBanner()+cols(memoryDist(),taskDist())+cols(reflectionCard(),runtimeCard())
}
function coreCard(){
 const c=state.live?.core
 if(!state.live)return card('Core 与承诺','<p>暂无实时数据。</p>')
 if(!c||c.available===false)return card('Core 与承诺','<p>Core 数据源当前不可用；不展示合成数据。</p>')
 const kinds=Object.entries(c.memory_kinds||{}).map(([k,v])=>esc(k)+' '+fmt(v)).join(' · ')||'暂无'
 const eventKinds=Object.entries(c.event_kinds||{}).map(([k,v])=>esc(k)+' '+fmt(v)).join(' · ')||'暂无'
 const commit=state.live.commitments
 return card('Core 与承诺','<div class="runtime-list"><div class="item"><span><strong>Core 记忆</strong><small>'+kinds+'</small></span><b>'+fmt(c.memories)+'</b></div><div class="item"><span><strong>Core 事件</strong><small>'+eventKinds+'</small></span><b>'+fmt(c.events)+'</b></div><div class="item"><span><strong>确认承诺</strong><small>仅统计授权主体显式确认记录</small></span><b>'+fmt(commit?.confirmed)+'</b></div><div class="item"><span><strong>德谬歌档案</strong><small>任务 '+fmt(state.live.thinker?.jobs)+' · 尝试 '+fmt(state.live.thinker?.attempts)+'</small></span><b>'+fmt(state.live.thinker?.archive_count)+'</b></div></div>'+note('Core 仅精确匹配授权主体；非授权主体事件不计入。'))
}
function memoryView(){
 const live=state.live
 const center='<div id="memory-center" class="memory-center"></div>'
 if(!live?.memory)return errorBanner()+center+'<div id="memory-overview">'+card('记忆统计',emptyLive('暂无实时记忆统计'))+'</div>'
 const l=live.memory.layers,s=live.memory.streams,u=live.memory.latest_updates
 const latestRows=[['事件流',u.events],['L0',u.l0],['L1',u.l1],['L2',u.l2],['任务',u.tasks],['原始日志',u.raw_logs],['自动事实',u.auto_facts],['向量',u.embeddings]].map(([n,v])=>'<div class="item"><span>'+esc(n)+'</span><small>'+fmtTime(v)+'</small></div>').join('')
 return errorBanner()+center+'<div id="memory-overview">'+card('真实记忆分布','<p>以下总览只展示授权主体的聚合数量，不含记忆正文。</p><div class="mini-bars">'+barRow('L0 · 长期画像',l.l0,l.layers_total)+barRow('L1 · 工作记忆',l.l1,l.layers_total)+barRow('L2 · 情节记忆',l.l2,l.layers_total)+'</div>'+note('L0+L1+L2 合计 '+fmt(l.layers_total)+' 条；关系状态 '+fmt(l.relationship)+' 条单独统计。向量仅统计可关联到授权主体的记录 '+fmt(s.embeddings)+' 条。'))+
 cols(card('事件流与辅助记录',['事件流 Event|'+fmt(s.events),'原始日志 Raw Logs|'+fmt(s.raw_logs),'自动事实 Auto Facts|'+fmt(s.auto_facts),'向量记录 Embeddings|'+fmt(s.embeddings)].map(x=>{const [n,v]=x.split('|');return '<div class="item"><span>'+n+'</span><b>'+v+'</b></div>'}).join('')+note('辅助记录不叠加进 L0/L1/L2 合计，避免跨层重复累加。')),card('最近更新时间','<div class="runtime-list">'+latestRows+'</div>'))+
 coreCard()+'</div>'
}
function acceptanceMetrics(){
 return [
  ['结论匹配 · 宽松',acc.lenientOutcome],['结论匹配 · 严格',acc.strictOutcome],
  ['引用包含 · 宽松',acc.lenientCitation],['引用包含 · 严格',acc.strictCitation],
  ['最终正确 · 宽松',acc.lenientConclusion],['最终正确 · 严格',acc.strictConclusion],
  ['多证据完整引用',acc.multiAll],['多证据任一证据',acc.multiAny]
 ]
}
function metricBar(label,value){
 return '<div class="bar"><span class="row"><span>'+esc(label)+'</span><b>'+esc(value)+'%</b></span><span class="track"><i style="width:'+safePct(value)+'"></i></span></div>'
}
function star(){
 const first=acc.first||{}
 return card(acc.label,'<p>批次共 '+(acc.valid+acc.absent)+' 题：'+acc.valid+' 道有效题、'+acc.absent+' 道无依据题。'+esc(acc.note)+'</p>'+
 '<div class="cols">'+card('能力指标',acceptanceMetrics().map(([t,v])=>metricBar(t,v)).join(''))+card('首次执行 · '+(acc.valid+acc.absent)+' 题',[['正常完成',first.completed],['失败',first.failed],['证据不足',first.insufficient],['中断',first.interrupted]].map(([t,v])=>'<div class="item"><span>'+t+'</span><b>'+fmt(v)+' 题</b></div>').join('')+note('异常任务重试后完成 '+fmt(acc.retry)+' 题；无依据题中 '+fmt(acc.fabrication)+'% 被评为编造。属于验收记录，不是实时生产指标。')+'</div>'))
}
function moduleEntries(){
 const live=state.live,rt=live?.runtime
 const db=rt?.data?.databases||{}
 const memStatus=rt?.memory_standalone?.status==='up'?'在线':(rt?'离线':'未获取')
 const botStatus=rt?.astrbot?.status==='up'?'在线':(rt?'离线':'未获取')
 const coreAvail=live?(live.core&&live.core.available!==false):null
 const thinkerAvail=live?(live.thinker&&live.thinker.available!==false&&live.thinker.archive_count!==null):null
 return [
  {to:'db',k:'db',name:'Cyrene Memory',desc:rt?('只读探测 '+rt.memory_standalone.endpoint):'尚未获取运行状态',status:memStatus,cls:memStatus==='在线'?'green':(rt?'red':'grey')},
  {to:'thinker',k:'thinker',name:'德谬歌',desc:live?('档案 '+fmt(live.thinker?.archive_count)+' · 运行模式 '+esc(live.reflection?.mode||'未设置')):'等待实时数据',status:thinkerAvail===null?'未获取':(thinkerAvail?'统计可读':'数据源异常'),cls:thinkerAvail?'green':'red'},
  {to:'db',k:'flag',name:'Cyrene Mind Core',desc:live?('记忆 '+fmt(live.core?.memories)+' · 事件 '+fmt(live.core?.events)):'等待实时数据',status:coreAvail===null?'未获取':(coreAvail?'只读接入':'数据源异常'),cls:coreAvail?'green':'red'},
  {to:'grid',k:'book',name:'Agent 能力目录',desc:'EXP-03 仅离线原型，未接入执行器',status:'尚未接入',cls:'grey'},
  {to:'book',k:'home',name:'Cyrene Matrix',desc:rt?('提交 '+esc(rt.matrix.commit)+' · '+rt.matrix.listen):'独立只读服务',status:rt?'运行中':'未获取',cls:rt?'green':'grey'},
  {to:'grid',k:'grid',name:'AstrBot 入口',desc:'仅探测进程状态，不读取聊天或正文',status:botStatus,cls:botStatus==='在线'?'green':(rt?'red':'grey')},
  {to:'work',k:'cloud',name:'项目试点库',desc:live?(live.projects?.status==='not_configured'?'未配置项目试点授权映射':live.projects?.status==='unavailable'?'已配置但数据源不可用':'项目 '+fmt(live.projects?.projects)+' · 状态版本 '+fmt(live.projects?.state_versions)):'等待实时数据',status:!live?.projects?'未获取':(live.projects.status==='not_configured'?'未配置':(live.projects.status==='unavailable'?'不可用':'只读接入')),cls:live?.projects?.status==='ok'?'green':(live?.projects?.status==='unavailable'?'red':'grey')}
 ]
}
function grid(){
 const entries=moduleEntries()
 return errorBanner()+'<p>以下状态来自只读探测与实时聚合；未接入的模块明确标记，不用合成数据填充。</p><div class="cols">'+entries.map(m=>'<a href="#'+m.to+'" class="card"><div class="top"><span class="icon">'+icon(m.k)+'</span>'+chip(m.status,m.cls)+'</div><h2>'+esc(m.name)+'</h2><p>'+m.desc+'</p></a>').join('')+'</div>'+note('“统计可读”只表示聚合接口可读，不代表德谬歌已恢复日常接入。')
}
function step(i){
 const [code,name,stateLabel]=stages[i]
 return '<button class="step" data-detail="s'+i+'"><span class="node '+(i<4?'done':i===5?'now':'')+'">'+(i<4?icon('check',14):'')+'</span><b><small>'+code+'</small> '+name+'</b>'+chip(stateLabel,i<4?'green':i===5?'':i===4?'gold':'grey')+'</button>'
}
function issue(i){
 const [name,p,,task]=issues[i]
 return '<button class="item" data-detail="i'+i+'">'+chip(p,p==='P0'?'red':'gold')+'<strong>'+name+'</strong><small>'+task+'</small></button>'
}
function tabs(options){return '<div class="tabs">'+Object.entries(options).map(([k,v],i)=>'<button class="'+(i?'':'selected')+'" data-filter="'+k+'">'+v+'</button>').join('')+'</div><div id="results"></div>'}
function fill(k){
 const box=$('#results');if(!box)return
 box.innerHTML=location.hash==='#flag'?stages.map((s,i)=>k==='all'||(k==='past'?i<4||i===5:i===4||i>5)?step(i):'').join(''):issues.map((a,i)=>k==='all'||k===a[1]?issue(i):'').join('')
}
function flagView(){return errorBanner()+note('项目进度为里程碑记录（静态），不是实时探测。')+card('里程碑',tabs({all:'全部',past:'已完成',next:'待处理'}))}
function alertView(){return errorBanner()+note('验收待办来自 '+esc(acc.label)+'；与实时运行状态分开显示。')+card('验收待办',tabs({all:'全部',P0:'P0 优先',P1:'P1 后续'}))}
function book(){
 const live=state.live,rt=live?.runtime,mi=apiState()
 const endpoints=[
  ['GET /matrix/api/overview','总览：记忆资产、任务、反思、归档、Core、承诺、德谬歌、运行状态'],
  ['GET /matrix/api/memory','记忆层与事件流/原始日志/自动事实/向量聚合'],
  ['GET /matrix/api/memory-center/capabilities','正文功能授权状态与可用来源'],
  ['POST /matrix/api/memory-center/search','只读记忆时间轴、分类筛选与搜索（需单独启用）'],
  ['POST /matrix/api/memory-center/detail','只读记忆详情与已验证的来源关系（需单独启用）'],
  ['GET /matrix/api/tasks/summary','任务 active/paused/done 分布'],
  ['GET /matrix/api/dispatch/activity','项目执行器、任务进度与回执状态'],
  ['GET /matrix/api/reflection/activity','反思控制、批次与候选审核统计'],
  ['GET /matrix/api/reflection/summary','反思批次、运行模式与归档批次'],
  ['GET /matrix/api/runtime','Matrix、独立 Memory、AstrBot 与数据源探测'],
  ['GET /matrix/api/health','只读连接与数据源健康状态']
 ]
 return errorBanner()+card('数据边界与来源','<p>当前页面连接 Matrix 只读统计接口，复用生产数据库的固定聚合查询。未登录时服务端只返回独立登录页；登录后使用 HttpOnly、SameSite=Strict 会话 Cookie，令牌不进入前端脚本。API 同时支持 Bearer 供脚本调用。</p>'+
 '<div class="book-grid">'+endpoints.map(([p,d])=>'<div class="book-item"><code>'+esc(p)+'</code><small>'+esc(d)+'</small></div>').join('')+'</div>'+
 note('记忆正文与详情默认关闭，启用后仅显示授权主体数据。禁止正文批量导出、任务执行、删除、编辑、写回；不依赖 AstrBot 页面；不复用生产 bridge token。'))+
 cols(card('当前状态','<div class="runtime-list"><div class="item"><span>数据模式</span>'+chip(mi.label,mi.cls)+'</div><div class="item"><span>最近成功刷新</span><small>'+fmtTime(state.lastSuccess)+'</small></div><div class="item"><span>Matrix 提交</span><small>'+esc(rt?.matrix?.commit||'unknown')+'</small></div><div class="item"><span>部署基线</span><small>'+esc(rt?.deployed_commit||'未记录')+'</small></div><div class="item"><span>数据源</span><small>'+esc(JSON.stringify(rt?.data?.databases||{}))+'</small></div></div>'),card('验收记录与导出','<p>'+esc(acc.label)+' 是静态验收记录，与实时生产数据严格分开；接口异常时不会回退到示例数据。</p><div class="row"><button class="btn" id="download">'+icon('book',17)+'导出当前实时汇总 JSON</button><form method="post" action="/matrix/auth/logout" style="display:inline"><button class="btn" type="submit">'+icon('shield',17)+'退出登录</button></form></div>'+note('导出内容只含当前概览聚合响应，不含令牌、正文或密钥。')))+
 card('关于这个版本','<p>Cyrene Matrix 03D · 统计与记忆浏览只读，聊天需另行开启。生产模式禁止合成数据回退；接口失败时标记异常或数据过期。</p>'+note('阶段和待办文字为项目记录；实时区域只来自受认证的只读聚合接口。'))
}
const taskStates={active:'进行中',paused:'已暂停',done:'已完成',other:'其他状态'}
function workView(){
 const t=state.live?.tasks,p=state.live?.projects
 const counts=t?Object.entries(taskStates).map(([key,label])=>
  '<div class="work-count"><span>'+label+'</span><strong>'+fmt(t[key])+'</strong></div>').join(''):''
 const tasks=t?'<div class="work-counts">'+counts+'</div>'+barRow('已完成占比',t.done,t.total)+
  note('共 '+fmt(t.total)+' 项 · 最近更新 '+fmtTime(t.latest_update)):emptyLive('暂无任务统计')
 let projects=emptyLive('尚未取得项目数据')
 if(p?.status==='not_configured')projects=chip('未配置','grey')+note('尚未配置项目试点授权，任务记忆仍可独立查看。')
 else if(p?.status==='unavailable')projects=chip('不可用','red')+note('项目试点暂时无法读取，请检查授权与数据源。')
 else if(p?.status==='ok')projects='<div class="work-counts"><div class="work-count"><span>授权项目</span><strong>'+
  fmt(p.projects)+'</strong></div><div class="work-count"><span>可核实版本</span><strong>'+fmt(p.state_versions)+
  '</strong></div></div>'+barRow('有可核实版本的项目',p.with_versions,p.projects)+
  note(fmt(p.with_versions)+' 个项目有版本记录。仅统计归属可核实的写入。')
 return errorBanner()+(state.live?.work_demo?note('合成演示 · 项目和任务均为虚构数据。'):'')+
  cols(card('任务记忆',tasks),card('项目试点',projects))+
  note('任务记录没有项目关联字段，两组数据分别统计。项目进度页展示 Cyrene Mind 的研发里程碑。')+
  '<div id="work-records" class="memory-center"></div>'
}
const views={home,dispatch:()=>'<div id="dispatch-root"></div>',reflect:()=>'<div id="reflection-root"></div>',work:workView,thinker:()=>'<div id="thinker-root"></div>',chat:()=>'<div id="chat-root"></div>',db:memoryView,star,grid,book,flag:flagView,alert:alertView}
let disposeDispatch=null
function clearDispatch(){disposeDispatch?.();disposeDispatch=null}
window.addEventListener('pagehide',clearDispatch)
let disposeReflection=null
function clearReflection(){disposeReflection?.();disposeReflection=null}
window.addEventListener('pagehide',clearReflection)
function render(){
 let k=location.hash.slice(1)
 if(!Object.hasOwn(views,k))k='home'
 $('aside').classList.remove('open')
 if(k==='dispatch'&&disposeDispatch&&state.error!=='authentication_required'){
  if(!state.loading)disposeDispatch.refresh()
  return
 }
 clearDispatch()
 if(k==='reflect'&&disposeReflection&&state.error!=='authentication_required'){
  if(!state.loading)disposeReflection.refresh()
  return
 }
 clearReflection()
 if(k==='thinker'&&disposeThinker&&state.error!=='authentication_required'){
  if(!state.loading)disposeThinker.refresh()
  return
 }
 clearThinker()
 if(k==='chat'&&disposeChat&&state.error!=='authentication_required')return
 clearChat()
 const dlg=$('dialog');if(dlg&&dlg.close)dlg.close()
 document.querySelectorAll('aside a:not(.brand)').forEach(a=>a.classList.toggle('active',a.hash==='#'+k))
 const crumb=$('#crumb');if(crumb)crumb.innerHTML='Cyrene Mind<span>/</span><b>'+pages[k]+'</b>'
 document.title=pages[k]+' · Cyrene Matrix'
 const mi=apiState(),live=state.live
 const stamp=live&&live.generated_at?fmtTime(live.generated_at):'—'
 const main=$('main')
 const centerId=k==='db'?'memory-center':k==='work'?'work-records':null
 const previousCenter=centerId&&memoryCenter.root?.id===centerId&&memoryCenter.root.isConnected?memoryCenter.root:null
 if(!previousCenter)clearMemoryCenter()
 main.innerHTML='<section><div class="heading"><h1>'+pages[k]+'</h1><div class="date">'+icon('date',17)+esc(mi.label)+'　'+stamp+'</div></div>'+views[k]()+'<footer>Cyrene Matrix　·　'+(live?'只读聚合 · 最近成功 '+fmtTime(state.lastSuccess):'等待实时数据')+'　·　正文需单独授权，不提供写回</footer></section>'
 if(k==='dispatch'&&state.error!=='authentication_required'&&window.mountDispatch){
  main.querySelector('.heading .date').textContent='调度快照 · 只读'
  main.querySelector('footer').textContent='短编号仅用于本次服务运行期间对照。任务正文、模型输出与领取凭证均不展示。'
  disposeDispatch=window.mountDispatch($('#dispatch-root'))
 }
 if(k==='reflect'&&state.error!=='authentication_required'&&window.mountReflection){
  main.querySelector('.heading .date').textContent='反思账本 · 只读'
  main.querySelector('footer').textContent='仅展示授权主体的统计与批次状态。审核和正式写回均未开放。'
  disposeReflection=window.mountReflection($('#reflection-root'))
 }
 if(k==='thinker'&&state.error!=='authentication_required'&&window.mountThinker){
  const stamp=main.querySelector?.('.heading .date')
  if(stamp)stamp.textContent='思考任务 · 只读'
  disposeThinker=window.mountThinker($('#thinker-root'))
  const footer=main.querySelector?.('footer')
  if(footer)footer.textContent='只显示调度状态与时间，不展示问题、证据正文或模型输出。'
 }
 if(k==='chat'){
  const root=$('#chat-root')
  if(root&&state.error!=='authentication_required'&&window.mountChat)disposeChat=window.mountChat(root)
  const footer=main.querySelector?.('footer')
  if(footer)footer.textContent='Matrix · 会话入口限本次登录和服务运行期，记录由 Memory 宿主管理。'
 }
 if(centerId){
  const target=$('#'+centerId)
  if(target&&typeof target.replaceChildren==='function'){
   if(previousCenter)target.replaceWith(previousCenter)
   else if(state.error==='authentication_required')target.textContent='登录已失效，请重新登录。'
   else mountMemoryCenter(target)
  }
 }
 const ds=$('#data-state');if(ds)ds.innerHTML=icon('cloud',18)+esc(mi.label)+' · 统计只读'
 if($('#results'))fill('all')
 const same=state.lastRenderedHash===k
 state.lastRenderedHash=k
 if(!same)window.scrollTo(0,0)
}
function popup(t,body){
 const p=$('#popup');p.innerHTML=title(t).replace('</h2>','</h2><button id="close" aria-label="关闭">'+icon('close')+'</button>')+body
 const close=$('#close');if(close)close.onclick=()=>$('dialog').close()
 const dlg=$('dialog');if(dlg&&!dlg.open)dlg.showModal()
}
function detail(key){
 const i=Number(key.slice(1))
 if(key[0]==='s'){const [c,t,s,d]=stages[i];popup(c+' · '+t,chip(s)+'<p class="wide">'+d+'</p>')}
 if(key[0]==='i'){const [t,p,body,task]=issues[i];popup(t,chip(p,'red')+'　'+task+'<p class="wide">'+body+'</p>')}
 if(key[0]==='m'){const [label,value]=acceptanceMetrics()[i]||['验收指标',0];popup(label,'<b class="value">'+esc(value)+'%</b>'+note('来自 '+esc(acc.label)+'，不是实时生产数据。'))}
}
function search(){
 popup('搜索矩阵','<input type="search" aria-label="搜索页面、阶段和待办" placeholder="搜索页面、阶段和待办"><div id="matches"></div>')
 const el=$('#popup input');const list=[...Object.entries(pages).map(([k,t])=>[t,k]),...stages.map(([c,t],i)=>[c+' · '+t,'s'+i]),...issues.map(([t],i)=>[t,'i'+i])]
 if(el)el.oninput=()=>{
  const q=(el.value||'').trim().toLowerCase()
  const matches=list.filter(([t])=>t.toLowerCase().includes(q))
  const box=$('#matches');if(box)box.innerHTML=matches.map(([t,k])=>Object.hasOwn(pages,k)?'<a class="item" href="#'+k+'">'+esc(t)+'</a>':'<button class="item" data-detail="'+k+'">'+esc(t)+'</button>').join('')||note('没有找到匹配项')
 }
 if(el){el.oninput();el.focus()}
}
function downloadLive(){
 if(!state.live){popup('暂无可导出数据','<p>实时数据尚未加载，不能导出合成内容。</p>');return}
 const payload={source:'matrix-live-overview',exported_at:new Date().toISOString(),overview:state.live}
 const a=document.createElement('a')
 a.href=URL.createObjectURL(new Blob([JSON.stringify(payload,null,2)],{type:'application/json'}))
 a.download='matrix-live-'+(state.lastSuccess||'current').slice(0,10)+'.json';a.click();setTimeout(()=>URL.revokeObjectURL(a.href),1000)
}
$('nav').innerHTML='<small>工作空间</small>'+['home','chat','thinker','dispatch','reflect','work','flag','grid'].map(navLink).join('')+'<small>分析与复查</small>'+['db','star','alert'].map(navLink).join('')
$('#foot').innerHTML=navLink('book')+'<div class="data" id="data-state"></div>'
$('#find').innerHTML=icon('search',17)+'<span>搜索矩阵</span><kbd>/</kbd>'
$('#info').innerHTML=icon('info');$('#menu').innerHTML=icon('menu');$('#refresh').innerHTML=icon('refresh',18)
$('#find').onclick=search;$('#info').onclick=()=>location.hash='book';$('#menu').onclick=()=>$('aside').classList.toggle('open');$('#refresh').onclick=()=>{if(disposeChat){if(!disposeChat.refresh()){clearChat();render()}return}if(memoryCenter.root)clearMemoryCenter();return loadData()}
document.addEventListener('keydown',e=>{if(e.key==='/'&&!document.querySelector('dialog[open]')&&!e.target?.closest?.('input,textarea,select,[contenteditable=true]')){e.preventDefault();search()}if(e.key==='Escape')$('aside').classList.remove('open')})
document.addEventListener('click',e=>{
 const btn=e.target.closest('button,a')
 if(e.target===$('dialog'))$('dialog').close()
 if(!e.target.closest('aside,#menu')||e.target.closest('a'))$('aside').classList.remove('open')
 if(!btn)return
 if(btn.matches('a'))$('dialog').close()
 if(btn.dataset.detail)detail(btn.dataset.detail)
 if(btn.dataset.filter){document.querySelectorAll('.tabs button').forEach(b=>b.classList.toggle('selected',b===btn));fill(btn.dataset.filter)}
 if(btn.id==='download')downloadLive()
})
window.addEventListener('hashchange',render)
window.addEventListener('pagehide',clearMemoryCenter)
window.addEventListener('pagehide',clearChat)
window.addEventListener('pagehide',clearThinker)
window.addEventListener('pageshow',e=>{if(e.persisted)location.reload()})
document.addEventListener('submit',e=>{if(e.target?.matches?.('form[action*="/matrix/auth/logout"]')){clearDispatch();clearReflection();clearThinker();clearChat();clearMemoryCenter()}})
// Memory text stays in a disposable DOM subtree. No persistent client storage,
// URLs containing queries/IDs, background prefetch, or DOM HTML interpretation.
const memoryKinds={
 all:'全部记忆',event_stream:'原始事件',l0:'L0 · 长期画像',l1:'L1 · 工作记忆',
 l2:'L2 · 情节记忆',auto_facts:'自动事实',relationship:'关系状态',
 tasks:'任务记忆',reflection:'反思记录',archives:'归档记录',
 raw_logs:'原始日志',reflection_work:'反思工作区'
}
const memoryRoles={user:'用户',assistant:'助手',system:'系统',tool:'工具',other:'其他来源'}
const memoryRelations={verified_raw_event:'已核验原文/事件',verified_batch_input:'已核验批次原料',stored_fact_event:'已存事实来源事件',source:'来源事件',source_event:'来源事件',raw:'来源原文',raw_event:'来源原文',related:'关联记忆',reflection:'反思关系',archive:'归档关系'}
const memoryCenter={root:null,generation:0,abort:null,enabled:false,query:null,fields:null,result:null,detail:null,sources:null,status:null,cats:null,cursorMode:false,cursorHistory:[],cursorNext:null,cursorPage:1,cursorTotal:null,cursorCategories:null,cursorSources:null}
function memNode(tag,cls='',value){
 const el=document.createElement(tag)
 if(cls)el.className=cls
 if(value!==undefined)el.textContent=String(value??'')
 return el
}
function memButton(label,fn,cls='mem-secondary'){
 const el=memNode('button',cls,label);el.type='button';el.addEventListener('click',fn);return el
}
function memLabel(parent,label,field){
 const el=memNode('label','mem-field');field.setAttribute('aria-label',label);el.append(memNode('span','',label),field);parent.append(el);return field
}
function memOption(text,value){
 const el=memNode('option','',text);el.value=value;return el
}
function memDate(value){
 if(!value)return null
 const dt=new Date(value)
 return Number.isNaN(dt.getTime())?null:dt.toISOString()
}
function memTime(value){
 const date=memDate(value)
 return date?date.slice(0,10)+' '+date.slice(11,19)+' UTC':'时间未记录'
}
function memKind(value){return Object.hasOwn(memoryKinds,value)?memoryKinds[value]:'其他记忆'}
function memRole(value){return Object.hasOwn(memoryRoles,value)?memoryRoles[value]:'其他来源'}
function memHighlight(el,value,q){
 const source=String(value??'')
 const needle=String(q??'')
 if(!needle){el.textContent=source;return}
 // SQLite's built-in lower() folds ASCII only; match the server search exactly.
 const fold=value=>value.replace(/[A-Z]/g,ch=>ch.toLowerCase())
 const folded=fold(source),target=fold(needle)
 let pos=0,index
 while((index=folded.indexOf(target,pos))!==-1){
  if(index>pos)el.append(document.createTextNode(source.slice(pos,index)))
  el.append(memNode('mark','',source.slice(index,index+needle.length)))
  pos=index+needle.length
 }
 if(pos<source.length)el.append(document.createTextNode(source.slice(pos)))
}
function clearMemoryCenter(){
 memoryCenter.generation++
 memoryCenter.abort?.abort()
 // Clear detached form values and result text before discarding the tree.
 if(memoryCenter.fields)for(const field of Object.values(memoryCenter.fields))field.value=''
 memoryCenter.root?.replaceChildren()
 Object.assign(memoryCenter,{root:null,abort:null,enabled:false,query:null,fields:null,result:null,detail:null,sources:null,status:null,cats:null,cursorMode:false,cursorHistory:[],cursorNext:null,cursorPage:1,cursorTotal:null,cursorCategories:null,cursorSources:null})
}
function memStart(){
 memoryCenter.abort?.abort()
 const controller=new AbortController()
 memoryCenter.abort=controller
 return {generation:++memoryCenter.generation,controller,root:memoryCenter.root}
}
function memCurrent(ticket){
 return memoryCenter.generation===ticket.generation&&memoryCenter.root===ticket.root&&ticket.root?.isConnected
}
async function memRequest(ticket,path,payload){
 const opts={credentials:'same-origin',cache:'no-store',signal:ticket.controller.signal,redirect:'error',referrerPolicy:'no-referrer'}
 if(payload!==undefined){
  opts.method='POST';opts.headers={'Content-Type':'application/json'};opts.body=JSON.stringify(payload)
 }
 const res=await fetch('/matrix/api/memory-center/'+path,opts)
 const body=await res.json().catch(()=>null)
 if(!memCurrent(ticket))return null
 if(res.status===401||res.status===403&&!['memory_body_disabled','memory_authorization_unavailable'].includes(body?.error)){
  clearMemoryCenter();state.live=null;state.error='authentication_required';state.stale=false;render();location.reload();return null
 }
 if(res.status===403&&['memory_body_disabled','memory_authorization_unavailable'].includes(body?.error)){
  const root=memoryCenter.root
  clearMemoryCenter()
  // This old root is still connected, but no private values remain.
  memoryCenter.root=root;memDisabled(root,body?.error==='memory_authorization_unavailable');return null
 }
 if(!res.ok||!body||body.ok!==true){
  const error=new Error('memory_request_failed');error.status=res.status;error.invalidCursor=body?.error==='invalid_cursor';throw error
 }
 return body
}
function memStatus(label){if(memoryCenter.status)memoryCenter.status.textContent=label}
function memDisabled(root,authorizationUnavailable=false){
 const box=memNode('div','card mem-center-card')
 box.append(memNode('h2','',root.id==='work-records'?'任务列表':'个人记忆浏览'),memNode('p','note',authorizationUnavailable?'正文授权不可用，已清除正文与筛选内容。':'记忆正文接口未启用，仍可查看统计。'))
 root.replaceChildren(box)
}
function memStatusFail(root){
 const box=memNode('div','card mem-center-card')
 box.append(memNode('h2','',root.id==='work-records'?'任务列表':'个人记忆浏览'),memNode('p','note','记忆浏览接口不可用。不会显示合成或旧正文。'))
 box.append(memButton('重新检查',()=>{clearMemoryCenter();mountMemoryCenter(root)}))
 root.replaceChildren(box)
}
async function mountMemoryCenter(root){
 memoryCenter.root=root
 const ticket=memStart()
 root.replaceChildren(memNode('div','card mem-center-card','正在检查正文访问授权…'))
 try{
  const response=await memRequest(ticket,'capabilities')
  if(!response||!memCurrent(ticket))return
  if(response.enabled!==true){memDisabled(root);return}
  memoryCenter.enabled=true
  memoryCenter.cursorMode=response.cursor_pagination===true
  if(root.id==='work-records'&&!response.categories?.some(x=>x.category==='tasks'&&x.available)){
   root.replaceChildren(memNode('p','card','任务数据源不可用。'))
   return
  }
  memBuild(root,response)
  await memSearch(1)
 }catch(e){
  if(memCurrent(ticket))memStatusFail(root)
 }
}
function memBuild(root,cap){
 const box=memNode('div','card mem-center-card')
 const top=memNode('div','top')
 const taskOnly=root.id==='work-records'
 if(taskOnly){
  top.append(memNode('h2','','任务列表'),memNode('span','tag green','只读'))
  box.append(top,memNode('p','','按任务标题和摘要搜索，日期按 UTC 创建时间筛选。'))
 }else{
 const topActions=memNode('div','mem-top-actions')
 topActions.append(memButton('查看统计',()=>$('#memory-overview')?.scrollIntoView({behavior:'auto',block:'start'})),memNode('span','tag green','只读正文'))
 top.append(memNode('h2','','个人记忆浏览'),topActions)
 box.append(top,memNode('p','','时间轴 · 分类 · 关键词搜索 · 来源追溯。日期与记录时间均使用 UTC；仅显示当前授权主体。'))
 }
 const cats=memNode('div','mem-categories');box.append(cats)
 box.append(memNode('p','mem-paging-note',memoryCenter.cursorMode?'游标翻页 · 按稳定排序续读，首次计数仅供参考。后续数据变化可能影响结果。':'旧版服务 · 当前使用页码翻页。'))
 const form=memNode('form','mem-filters');form.autocomplete='off'
 const q=memNode('input');q.type='search';q.placeholder='搜索记忆内容';q.maxLength=200;q.autocomplete='off';q.spellcheck=false
 const start=memNode('input');start.type='date';start.autocomplete='off'
 const end=memNode('input');end.type='date';end.autocomplete='off'
 const kind=memNode('select');kind.autocomplete='off'
 for(const [key,label] of Object.entries(memoryKinds))kind.append(memOption(label,key))
 const source=memNode('select');source.autocomplete='off'
 source.append(memOption('全部来源',''))
 const fields={q,start,end,kind,source};memoryCenter.fields=fields
 if(taskOnly){
  q.placeholder='搜索任务标题或摘要'
  kind.value='tasks'
  fields.taskStatus=memNode('select')
  fields.taskStatus.append(memOption('全部状态',''))
  for(const [key,label] of Object.entries(taskStates))fields.taskStatus.append(memOption(label,key))
 }
 memLabel(form,'关键词',q);memLabel(form,'开始日期（含）',start);memLabel(form,'结束日期（含）',end)
 if(taskOnly)memLabel(form,'任务状态',fields.taskStatus)
 else{memLabel(form,'记忆类型',kind);memLabel(form,'来源',source)}
 const actions=memNode('div','mem-actions')
 const submit=memNode('button','btn','查询');submit.type='submit'
 const reset=memButton('清空筛选',()=>{
  for(const f of Object.values(fields))f.value=''
  kind.value=taskOnly?'tasks':'all';memSearch(1)
 })
 actions.append(submit,reset);form.append(actions)
 form.addEventListener('submit',e=>{e.preventDefault();memSearch(1)})
 const status=memNode('p','mem-status');status.setAttribute('role','status')
 const result=memNode('div','mem-results');const detail=memNode('div','mem-detail');detail.hidden=true
 box.append(form,status,result,detail)
 root.replaceChildren(box)
 Object.assign(memoryCenter,{status,result,detail,cats,sources:source})
 memCategories(cap.categories);memSources(cap.sources)
}
function memCategories(categories){
 if(!memoryCenter.cats||memoryCenter.fields?.taskStatus)return
 const list=Array.isArray(categories)?categories:[]
 memoryCenter.cats.replaceChildren()
 for(const [key,label] of Object.entries(memoryKinds)){
  if(key==='all')continue
  const row=list.find(x=>x?.category===key)
  const suffix=!row?'未提供':row.available!==true?'不可用':row.count==null?'可用':row.count===0?'暂无数据':fmt(row.count)+' 条'
  const button=memButton(label+' · '+suffix,()=>{
   memoryCenter.fields.kind.value=key;memSearch(1)
  },'mem-category')
  button.setAttribute('aria-pressed',String(memoryCenter.fields.kind.value===key));button.disabled=row?.available!==true
  memoryCenter.cats.append(button)
 }
}
function memSources(sources){
 if(memoryCenter.fields?.taskStatus||!Array.isArray(sources)||!memoryCenter.sources)return
 const select=memoryCenter.sources;const selected=select.value
 select.replaceChildren(memOption('全部来源',''))
 for(const value of new Set(sources.filter(s=>typeof s==='string'&&s!=='')))select.append(memOption(value,value))
 // Keep active source even if it is absent from the currently filtered facets.
 if(selected&&!Array.from(select.options).some(o=>o.value===selected))select.append(memOption(selected,selected))
 select.value=selected
}
function memQuery(){
 const f=memoryCenter.fields
 if(f.taskStatus)return {q:f.q.value.trim(),start:f.start.value||null,end:f.end.value||null,kind:'tasks',
  ...(f.taskStatus.value?{task_status:f.taskStatus.value}:{}),limit:20}
 return {q:f.q.value.trim(),start:f.start.value||null,end:f.end.value||null,kind:f.kind.value||'all',source:f.source.value||null,limit:20}
}
async function memSearch(page,useCurrent=false){
 if(!memoryCenter.enabled)return
 const query=useCurrent?{...memoryCenter.query}:memQuery()
 const cursorMode=memoryCenter.cursorMode
 // All cursor tokens and count metadata are transient, tied to one exact query.
 // To continue, replay only the server-issued boundary. Never infer a cursor,
 // never fall back to OFFSET on invalid/expired cursor errors.
 let history=memoryCenter.cursorHistory.slice()
 let cursor=null
 if(!useCurrent){
  page=1;history=[null]
  Object.assign(memoryCenter,{cursorHistory:[null],cursorNext:null,cursorPage:1,cursorTotal:null,cursorCategories:null,cursorSources:null})
 }else if(cursorMode){
  if(page===memoryCenter.cursorPage+1&&memoryCenter.cursorNext){
   cursor=memoryCenter.cursorNext
   history=history.slice(0,memoryCenter.cursorPage)
   history.push(cursor)
  }else if(page>0&&page<memoryCenter.cursorPage&&page<=history.length){
   cursor=history[page-1]
   history=history.slice(0,page)
  }else return
 }
 memoryCenter.query=query
 const ticket=memStart()
 memoryCenter.result.replaceChildren();memoryCenter.result.hidden=false
 memoryCenter.detail.replaceChildren();memoryCenter.detail.hidden=true
 if(query.start&&query.end&&query.start>query.end){memStatus('开始日期不能晚于结束日期。');return}
 memStatus('正在查询…')
 try{
  const payload=cursorMode?{...query,pagination:'cursor',cursor}:{...query,page}
  const data=await memRequest(ticket,'search',payload)
  if(!data||!memCurrent(ticket))return
  if(cursorMode){
   if(typeof data.has_more!=='boolean'||(data.has_more?(typeof data.next_cursor!=='string'||data.next_cursor.length===0||data.next_cursor===cursor):data.next_cursor!==null))throw new Error('invalid_cursor_response')
   memoryCenter.cursorPage=page
   memoryCenter.cursorHistory=history
   memoryCenter.cursorNext=data.has_more?data.next_cursor:null
   if(page===1){
    memoryCenter.cursorTotal=Number.isSafeInteger(data.total)&&data.total>=0?data.total:null
    memoryCenter.cursorCategories=Array.isArray(data.categories)?data.categories:[]
    memoryCenter.cursorSources=Array.isArray(data.sources)?data.sources:[]
   }else if(Array.isArray(data.categories)){
    // Continuations report availability only. Retain counts from first page,
    // but do not keep a count for a source that is now unavailable.
    memoryCenter.cursorCategories=data.categories.map(c=>{
     const first=memoryCenter.cursorCategories?.find(x=>x?.category===c.category)
     return c.available===true&&first?.available===true?{...c,count:first.count}:c
    })
   }
   memCategories(memoryCenter.cursorCategories);memSources(memoryCenter.cursorSources)
  }else{memCategories(data.categories);memSources(data.sources)}
  memRenderResults(data,query,page)
  if(useCurrent)memoryCenter.result.scrollIntoView({behavior:'auto',block:'start'})
 }catch(e){
  if(!memCurrent(ticket))return
  if(cursorMode&&e.invalidCursor){
   memoryCenter.cursorHistory=[];memoryCenter.cursorNext=null;memoryCenter.cursorTotal=null
   memoryCenter.cursorCategories=null;memoryCenter.cursorSources=null;memoryCenter.cursorPage=1
   memoryCenter.query=null
   for(const f of Object.values(memoryCenter.fields))f.value=''
   memoryCenter.fields.kind.value=memoryCenter.fields.taskStatus?'tasks':'all'
   memCategories([]);memSources([])
   memStatus('游标已失效，已清除筛选和正文。请重新从第一页查询。')
   memoryCenter.result.append(memButton('重新查询',()=>memSearch(1)))
  }else memStatus(e.status===400?'筛选条件无效，请检查后重试。':'查询失败或数据源不可用。未展示旧正文。')
 }
}
function memRenderResults(data,query,requestedPage){
 const results=memoryCenter.result
 const rows=Array.isArray(data.items)?data.items:[]
 const cursorMode=memoryCenter.cursorMode
 const total=cursorMode?memoryCenter.cursorTotal:Number.isSafeInteger(data.total)&&data.total>=0?data.total:null
 const page=cursorMode?requestedPage:Number.isSafeInteger(data.page)&&data.page>0?data.page:requestedPage
 const limit=Number.isSafeInteger(data.limit)&&data.limit>0?data.limit:query.limit
 const last=total===null?null:Math.max(1,Math.ceil(total/limit))
 if(cursorMode)memStatus((total===null?'当前结果 '+rows.length+' 条':'首次计数 '+fmt(total)+' 条')+' · 第 '+page+' 页')
 else memStatus(total===null?'当前结果 '+rows.length+' 条':'共 '+fmt(total)+' 条 · 第 '+page+' / '+last+' 页')
 if(!rows.length)results.append(memNode('p','note',total===0&&page===1?'没有符合条件的记忆。请调整筛选范围。':'当前页没有记录或当前来源不可用。'))
 let lastDate=''
 for(const row of rows){
  const date=memDate(row.created_at||row.updated_at)?.slice(0,10)||'日期未记录'
  if(date!==lastDate){results.append(memNode('h3','mem-date',date));lastDate=date}
  const item=memNode('article','mem-record')
  const meta=memNode('div','mem-meta')
  meta.append(memNode('span','tag',memKind(row.category)),memNode('span','tag grey',memRole(row.role)),memNode('span','muted',memTime(row.created_at||row.updated_at)),memNode('span','muted',row.source||'来源未记录'))
  if(row.category==='tasks')meta.replaceChildren(memNode('span','tag',Object.hasOwn(taskStates,row.record_type)?taskStates[row.record_type]:taskStates.other),memNode('span','muted','更新于 '+memTime(row.updated_at||row.created_at)))
  else if(row.record_type)meta.append(memNode('span','muted','类型：'+row.record_type))
  if(row.truncated===true)meta.append(memNode('span','tag gold','摘要已截取'))
  const preview=memNode('p','mem-preview')
  memHighlight(preview,row.preview??row.content??'暂无正文',query.q)
  item.append(meta,preview,memButton('查看详情',()=>memOpenDetail(row.category,row.id)))
  results.append(item)
 }
 const nav=memNode('div','mem-pagination')
 const prev=memButton('上一页',()=>memSearch(page-1,true));prev.disabled=page<=1
 const next=memButton('下一页',()=>memSearch(page+1,true));next.disabled=cursorMode?!memoryCenter.cursorNext:last!==null?page>=last:rows.length<limit
 nav.append(prev,memNode('span','muted','第 '+page+' 页'),next);results.append(nav)
}
function memDetailClose(){
 memoryCenter.generation++;memoryCenter.abort?.abort();memoryCenter.abort=null
 memoryCenter.detail.replaceChildren();memoryCenter.detail.hidden=true;memoryCenter.result.hidden=false
 memStatus('已返回查询结果')
 memoryCenter.result.scrollIntoView({behavior:'auto',block:'start'})
}
async function memOpenDetail(kind,id){
 if(!memoryCenter.enabled||!Object.hasOwn(memoryKinds,kind)||kind==='all'||!(typeof id==='string'||Number.isSafeInteger(id)))return
 const ticket=memStart(),box=memoryCenter.detail
 memoryCenter.result.hidden=true;box.hidden=false
 box.replaceChildren(memButton('返回查询结果',memDetailClose),memNode('p','','正在读取详情…'))
 memStatus('正在读取单条授权记录…')
 box.scrollIntoView({behavior:'auto',block:'start'})
 try{
  const res=await memRequest(ticket,'detail',{kind,id})
  if(!res||!memCurrent(ticket))return
  const row=res.item
  if(!row||typeof row!=='object')throw new Error('invalid_detail')
  box.replaceChildren(memButton('返回查询结果',memDetailClose))
  const heading=memNode('h3','',memKind(row.category));box.append(heading)
  const meta=memNode('dl','mem-detail-meta')
  for(const [label,value] of [['记录编号',row.id],['来源',row.source],['记录类型',row.record_type],['角色',memRole(row.role)],['创建时间',memTime(row.created_at)],['更新时间',memTime(row.updated_at)],...(row.event_time?[['事件时间',memTime(row.event_time)]]:[])])meta.append(memNode('dt','',label),memNode('dd','',value??'未记录'))
  box.append(meta)
  const content=memNode('div','mem-full-text')
  memHighlight(content,row.content??row.preview??'暂无正文',memoryCenter.query?.q||'')
  box.append(content)
  if(row.truncated===true)box.append(memNode('p','note','正文超过单条读取上限，当前只显示已截取部分。'))
  box.append(memNode('h3','','来源与关联'))
  if(!Array.isArray(row.relations)||!row.relations.length)box.append(memNode('p','note','没有可确认的来源或关联记录。不根据相似内容推测关系。'))
  else{
   const relationList=memNode('div','mem-relations')
   for(const rel of row.relations){
    if(!rel||!Object.hasOwn(memoryKinds,rel.category)||rel.category==='all'||!(typeof rel.id==='string'||Number.isSafeInteger(rel.id)))continue
    const label=Object.hasOwn(memoryRelations,rel.relation)?memoryRelations[rel.relation]:'已确认关联'
    relationList.append(memButton(label+' · '+memKind(rel.category)+' · '+rel.id,()=>memOpenDetail(rel.category,rel.id)))
   }
   if(relationList.childNodes.length)box.append(relationList)
   else box.append(memNode('p','note','没有可确认的来源或关联记录。'))
  }
  memStatus('已读取单条详情')
 box.scrollIntoView({behavior:'auto',block:'start'})
 }catch(e){
  if(!memCurrent(ticket))return
  box.replaceChildren(memButton('返回查询结果',memDetailClose),memNode('p','note',e.status===404?'记录不存在或没有访问权限。':'详情不可用。未展示旧正文。'))
  memStatus('详情读取失败')
 }
}


function boot(){
 render()
 loadData()
 if(typeof setInterval==='function')setInterval(()=>{if(!document.hidden)loadData()},60000)
}
boot()
