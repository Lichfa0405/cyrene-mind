// Layered alpine lake, deterministically drawn for every viewport.
function landscape(){
 let seed=54
 const rand=()=>((seed=seed*16807%2147483647)/2147483647)
 let s='<svg class="art" aria-hidden="true" viewBox="0 0 1120 252" preserveAspectRatio="none"><defs>'
 for(const [id,a,b,x] of [['sky','#b3b0f5','#ffdfec',0],['water','#fff0ef','#9b99e2',0],['veil','#eeeaff','#eeeaff00',1]]){
 s+='<linearGradient id="'+id+'" x2="'+x+'" y2="'+(1-x)+'"><stop stop-color="'+a+'"/><stop offset="1" stop-color="'+b+'"/></linearGradient>'
 }
 s+='<radialGradient id="glow"><stop stop-color="#fff2d5"/><stop offset="1" stop-color="#ffd9ef" stop-opacity="0"/></radialGradient></defs><path fill="url(#sky)" d="M0 0H1120V175H0Z"/><ellipse cx="816" cy="114" rx="301" ry="175" fill="url(#glow)"/><circle cx="816" cy="111" r="59" fill="#fff8eb"/>'
 for(let i=0;i<52;i++)s+='<ellipse cx="'+(390+rand()*730)+'" cy="'+(54+rand()*90)+'" rx="'+(rand()*95)+'" ry="'+(rand()*2.1)+'" fill="#fff6ee" opacity=".27"/>'
 for(let i=0;i<3;i++)s+='<ellipse cx="816" cy="111" rx="'+(105+i*68)+'" ry="'+(104+i*42)+'" fill="none" stroke="#fff" opacity=".46"/>'
 for(let i=0;i<72;i++){
 let x=420+rand()*700,y=rand()*115
 s+='<path transform="translate('+x+' '+y+') scale('+(i%10===0?1.3:rand()*.53)+')" d="M0 -6Q0 0 5 0Q0 0 0 6Q0 0 -5 0Q0 0 0 -6" fill="white"/>'
 }
 s+='<path fill="url(#water)" d="M0 174H1120V252H0Z"/>'
 for(let i=0;i<210;i++){
 let y=rand()*78,x=816+(rand()-.5)*(96+y*2)
 s+='<path stroke="#fff8df" opacity=".61" d="M'+x+' '+(174+y)+'h'+(rand()*22)+'"/>'
 }
 const colors=['#dac4e3','#b6a7db','#a499d8','#857ec4','#655daa','#494889','#353669']
 for(let l=0;l<7;l++){
 for(let side of [-1,1]){
 let start=816+side*[-30,24,64,102,158,210,255][l],base=174+Math.max(0,l-1)*16
 if(side<0)start-=l*19
 let d='M'+start+' '+base, trees='',offset=0
 for(let j=0;j<720;j+=2){
 let x=start+side*j
 if(x>1140||x<150)break
 offset=offset*.86+(rand()-.5)*4
 let y=base-Math.min(j/85,1)*(18+13*Math.sin(j/31+l*7)+7*Math.sin(j/11+l)+offset)-j*(side>0?.26:.19)
 d+=' L'+x+' '+y.toFixed(1)
 if(l>=3&&j>20&&rand()>.24){
 let h=(rand()*.8+.2)*(l-2)*8*Math.min(j/90,1)
 trees+='M'+(x-h*.16)+' '+(y+3)+'l'+h*.16+' -'+h+'l'+h*.16+' '+h+'Z'
 }}
 s+='<path fill="'+colors[l]+'" d="'+d+'V'+base+'Z'+trees+'"/>'
 }}
 for(let [x,y,z] of [[702,64,1],[729,47,.71],[685,51,.56],[927,80,.63]])s+='<path transform="translate('+x+' '+y+') scale('+z+')" fill="#595386" d="M-12 -4Q-5 -4 0 0Q5 -7 14 -6Q6 -4 1 3Q-4 -2 -12 -4"/>'
 return s+'<path fill="#eeeaff" d="M0 0H310V252H0Z"/><path fill="url(#veil)" d="M309 0H753V252H309Z"/></svg>'
}
