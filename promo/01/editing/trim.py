import json,subprocess as sp
s=json.load(open("t33.json"))["shots"]
cuts={'01':6,'02':15,'03':32,'04':23,'05':18,'06':21,'13':24,'14':12}
assert sum(cuts.values())==151
v=[];a=[];start=0;out=0
for x in s:
 end=x['endExclusive'];skip=cuts.get(x['id'],0)
 print(x['id'],out,out+end-start-skip,skip)
 if skip:
  v.append(f'between(n,{end-skip},{end-1})')
  a.append((end-skip,end))
 out+=end-start-skip;start=end
last=0;af=[]
for l,r in a+[(2851,2851)]:
 af.append(f'[0:a]atrim=start={last/30:.9f}:end={l/30:.9f},asetpts=PTS-STARTPTS[a{len(af)}]')
 last=r
filters=';'.join(af)+';'+''.join(f'[a{i}]' for i in range(len(af)))+f'concat=n={len(af)}:v=0:a=1[a];'+f"[0:v]select='not({'+'.join(v)})',setpts=N/(30*TB)[v]"
sp.run(['ffmpeg','-v','error','-i','v33.mp4','-filter_complex',filters,'-map','[v]','-map','[a]','-c:v','libx264','-preset','veryfast','-crf','15','-threads','6','-c:a','aac','-b:a','160k','-movflags','+faststart','-y','/mnt/data/Cyrene-V3.3-90s.mp4'],check=True)
