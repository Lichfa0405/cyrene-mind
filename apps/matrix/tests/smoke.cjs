const fs=require("node:fs"),vm=require("node:vm"),assert=require("node:assert/strict");
const nodes={},handlers={};
function node(sel){return nodes[sel]||=({
 innerHTML:"",value:"",hidden:false,open:false,download:"",
 classList:{remove(){},toggle(){}},close(){this.open=false},showModal(){this.open=true},focus(){},click(){handlers.download=this.download}
})}
const document={title:"",hidden:false,querySelector:node,querySelectorAll:()=>[],createElement:node,addEventListener:(n,f)=>handlers[n]=f};
const location={hash:"#home",reload(){handlers.reloaded=true}};
const window={scrollTo(){},addEventListener(){}};
// Synthetic demo fixture for frontend tests only.
const live={ok:true,demo:false,generated_at:"2026-01-01T00:00:00+08:00",stale:false,degraded:false,unavailable:[],memory:{layers:{l0:4,l1:3,l2:8,relationship:1,layers_total:15},streams:{events:120,raw_logs:10,auto_facts:20,embeddings:30},latest_updates:{events:"2026-01-01T00:00:00+08:00"}},tasks:{active:2,paused:1,done:5,other:0,total:8,latest_update:"2026-01-01T00:00:00+08:00"},reflection:{total:6,states:{committed:6},mode:"example_review",active_work:0,latest_update:"2026-01-01T00:00:00+08:00"},archives:{total:3,states:{committed:3},latest_update:"2026-01-01T00:00:00+08:00"},core:{available:true,memories:7,memory_kinds:{episodic:5,semantic:2},events:11,event_kinds:{chat:8,tool:3},latest_memory:null,latest_event:null},commitments:{confirmed:0,available:true},thinker:{available:true,jobs:0,archive_count:0,attempts:0,job_states:{},latest_update:null},projects:{available:false,status:"not_configured",source:"pilot_canary",projects:null,state_versions:null,reason:"not_configured"},runtime:{matrix:{status:"up",commit:"demo000",started_at:"2026-01-01T00:00:00+08:00",uptime_seconds:1,listen:"127.0.0.1:18080"},memory_standalone:{status:"up",endpoint:"127.0.0.1:18081"},astrbot:{status:"up"},data:{read_only:true,databases:{memory:"ok",core:"ok",thinker:"ok"}},deployed_commit:"demo",thinker_review_preserved:true}};
let mode="live";
const fetchImpl=()=>Promise.resolve({status:200,ok:true,json:()=>Promise.resolve(live)}).then(()=>mode==="live"?{status:200,ok:true,json:()=>Promise.resolve(live)}:{status:503,ok:false,json:()=>Promise.resolve({ok:false,error:"data_source_unavailable"})});
const ctx=vm.createContext({document,location,window,Blob,URL,setTimeout:f=>f(),fetch:fetchImpl});
for(const name of ["snapshot","landscape","matrix"])vm.runInContext(fs.readFileSync(require("node:path").join(__dirname,"..","frontend",name+".js"),"utf8"),ctx);
const run=c=>vm.runInContext(c,ctx);
(async()=>{
 await new Promise(r=>setTimeout(r,20));
 assert.match(node("main").innerHTML,/实时数据/);assert.match(node("main").innerHTML,/15/);assert.match(node("main").innerHTML,/example_review/);
 assert.doesNotMatch(node("main").innerHTML,/合成示例|>800</);
 for(const id of run("Object.keys(pages)")){location.hash="#"+id;run("render()");const html=node("main").innerHTML;assert.ok(html.includes(run("pages['"+id+"']")));assert.doesNotMatch(html,/NaN|undefined/)}
 location.hash="#work";run("render()")
 assert.match(node("main").innerHTML,/任务记忆/)
 assert.match(node("main").innerHTML,/work-records/)
 assert.match(run("workView()"),/项目试点/)
 assert.equal(run("(()=>{const old=memoryCenter.fields;try{memoryCenter.fields={q:{value:' xxx '},start:{value:''},end:{value:''},taskStatus:{value:'paused'}};const q=memQuery();return [q.kind,q.task_status,q.q].join('+')}finally{memoryCenter.fields=old}})()"),"tasks+paused+xxx")
 location.hash="#flag";run("render();fill('next')");assert.match(node("#results").innerHTML,/03B/);assert.doesNotMatch(node("#results").innerHTML,/03A/);
 location.hash="#alert";run("render();fill('P0')");assert.equal((node("#results").innerHTML.match(/class="item"/g)||[]).length,3);
 location.hash="#db";run("render()");assert.match(node("main").innerHTML,/30/);assert.match(node("main").innerHTML,/7/);
 location.hash="#star";run("render()");assert.match(node("main").innerHTML,/验收记录/);assert.match(node("main").innerHTML,/25\.0%/);
 location.hash="#grid";run("render()");assert.match(node("main").innerHTML,/未配置/);assert.doesNotMatch(node("main").innerHTML,/NaN|undefined/);
 run("state.live.projects={available:false,status:'unavailable',source:'pilot_canary',projects:null,state_versions:null,reason:'source_unavailable'};render()");assert.match(node("main").innerHTML,/不可用/);assert.doesNotMatch(node("main").innerHTML,/NaN|undefined/);
 run("state.live.projects={available:false,status:'not_configured',source:'pilot_canary',projects:null,state_versions:null,reason:'not_configured'};render()");
 location.hash="#book";run("render()");assert.match(node("main").innerHTML,/HttpOnly/);assert.doesNotMatch(node("main").innerHTML,/NaN|undefined/);
 run("search()");node("#popup input").value="03A";node("#popup input").oninput();assert.match(node("#matches").innerHTML,/复查/);
 run("detail('s5');detail('i1')");assert.ok(node("#popup").innerHTML.length>20);
 handlers.click({target:{closest:()=>({dataset:{},id:"download",matches:()=>false})}});assert.match(handlers.download,/matrix-live-/);
 mode="fail";await run("loadData()");location.hash="#home";run("render()");const err=node("main").innerHTML;
 assert.match(err,/接口异常/);assert.match(err,/数据过期/);assert.match(err,/15/);assert.doesNotMatch(err,/合成示例|>800</);
 console.log("PASS: server-gated live dashboard, static acceptance separation, all views, filters, search, detail, export and stale error state");
})().catch(e=>{console.error(e);process.exit(1)});
