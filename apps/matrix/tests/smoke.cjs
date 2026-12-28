const fs=require("node:fs"),vm=require("node:vm"),assert=require("node:assert/strict");
const nodes={},handlers={};
function node(sel){return nodes[sel]||=({
 innerHTML:"",value:"",hidden:false,open:false,download:"",
 classList:{remove(){},toggle(){}},close(){this.open=false},showModal(){this.open=true},focus(){},click(){handlers.download=this.download}
})}
const document={title:"",hidden:false,querySelector:node,querySelectorAll:()=>[],createElement:node,addEventListener:(n,f)=>handlers[n]=f};
const location={hash:"#home",reload(){handlers.reloaded=true}};
const window={scrollTo(){},addEventListener(){}};
const live={ok:true,demo:false,generated_at:"2026-12-28T20:40:04+08:00",stale:false,degraded:false,unavailable:[],memory:{layers:{l0:76,l1:53,l2:311,relationship:1,layers_total:440},streams:{events:15649,raw_logs:66,auto_facts:2178,embeddings:4657},latest_updates:{events:"2026-12-28T20:40:02+08:00"}},tasks:{active:23,paused:8,done:251,other:0,total:282,latest_update:"2026-12-28T16:56:26+08:00"},reflection:{total:177,states:{committed:177},mode:"thinker_review",active_work:0,latest_update:"2026-12-27T12:58:53+08:00"},archives:{total:129,states:{committed:129},latest_update:"2026-12-27T16:14:05+08:00"},core:{available:true,memories:268,memory_kinds:{episodic:223,semantic:45},events:4925,event_kinds:{chat:3115,tool:1810},latest_memory:null,latest_event:null},commitments:{confirmed:0,available:true},thinker:{available:true,jobs:0,archive_count:0,attempts:0,job_states:{},latest_update:null},projects:{available:true,projects:1,state_versions:2},runtime:{matrix:{status:"up",commit:"abc1234",started_at:"2026-12-28T20:40:04+08:00",uptime_seconds:1,listen:"127.0.0.1:18766"},memory_standalone:{status:"up",endpoint:"127.0.0.1:8765"},astrbot:{status:"up"},data:{read_only:true,databases:{memory:"ok",core:"ok",thinker:"ok"}},deployed_commit:"camp",thinker_review_preserved:true}};
let mode="live";
const fetchImpl=()=>Promise.resolve({status:200,ok:true,json:()=>Promise.resolve(live)}).then(()=>mode==="live"?{status:200,ok:true,json:()=>Promise.resolve(live)}:{status:503,ok:false,json:()=>Promise.resolve({ok:false,error:"data_source_unavailable"})});
const ctx=vm.createContext({document,location,window,Blob,URL,setTimeout:f=>f(),fetch:fetchImpl});
for(const name of ["snapshot","landscape","matrix"])vm.runInContext(fs.readFileSync("frontend/"+name+".js","utf8"),ctx);
const run=c=>vm.runInContext(c,ctx);
(async()=>{
 await new Promise(r=>setTimeout(r,20));
 assert.match(node("main").innerHTML,/实时数据/);assert.match(node("main").innerHTML,/440/);assert.match(node("main").innerHTML,/23/);assert.match(node("main").innerHTML,/thinker_review/);
 assert.doesNotMatch(node("main").innerHTML,/合成示例|>800</);
 for(const id of run("Object.keys(pages)")){location.hash="#"+id;run("render()");const html=node("main").innerHTML;assert.ok(html.includes(run("pages['"+id+"']")));assert.doesNotMatch(html,/NaN|undefined/)}
 location.hash="#flag";run("render();fill('next')");assert.match(node("#results").innerHTML,/03B/);assert.doesNotMatch(node("#results").innerHTML,/03A/);
 location.hash="#alert";run("render();fill('P0')");assert.equal((node("#results").innerHTML.match(/class="item"/g)||[]).length,3);
 location.hash="#db";run("render()");assert.match(node("main").innerHTML,/4,657/);assert.match(node("main").innerHTML,/268/);
 location.hash="#star";run("render()");assert.match(node("main").innerHTML,/验收记录/);assert.match(node("main").innerHTML,/42\.6%/);
 location.hash="#book";run("render()");assert.match(node("main").innerHTML,/HttpOnly/);assert.doesNotMatch(node("main").innerHTML,/NaN|undefined/);
 run("search()");node("input").value="03A";node("input").oninput();assert.match(node("#matches").innerHTML,/复查/);
 run("detail('s5');detail('i1')");assert.ok(node("#popup").innerHTML.length>20);
 handlers.click({target:{closest:()=>({dataset:{},id:"download",matches:()=>false})}});assert.match(handlers.download,/matrix-live-/);
 mode="fail";await run("loadData()");location.hash="#home";run("render()");const err=node("main").innerHTML;
 assert.match(err,/接口异常/);assert.match(err,/数据过期/);assert.match(err,/440/);assert.doesNotMatch(err,/合成示例|>800</);
 console.log("PASS: server-gated live dashboard, static acceptance separation, all views, filters, search, detail, export and stale error state");
})().catch(e=>{console.error(e);process.exit(1)});
