import json,zipfile,re
from pathlib import Path
lines=zipfile.ZipFile('Cyrene-Production-v3.1.zip').read('建议旁白.txt').decode().strip().split('\n\n')
shots=json.load(open('t33.json'))['shots']
starts=[0,114,249,367,524,656,845,1025,1225,1432,1632,1815,1965,2121,2289,2440,2560]
splits=[[],[5.56],[],[17.1],[],[28.97],[34,35.86],[41.04,42.92],[46.94,48.68],[53.5,54.82,56.59],[59.89,61.67],[67.5],[71.56],[77.7,79.42],[82.65,84.59],[88.4],[92.1]]
def clock(t):
 n=round(t*1000)
 return f'00:{n//60000:02}:{n//1000%60:02},{n%1000:03}'
out=[]
for i,(x,line,cuts) in enumerate(zip(shots,lines,splits)):
 delta=(x['startFrame']-starts[i])/30
 ts=[x['audioStartFrame']/30]+cuts+[x['audioStartFrame']/30+x['effectiveSeconds']+.15]
 parts=re.findall('[^。，？]+[。，？]?',line)
 if i in [3,5,11]:parts=[parts[0]+parts[1]]+parts[2:]
 if i==16:parts=[parts[0],parts[1]+parts[2]]
 if not cuts:parts=[line]
 assert len(parts)==len(ts)-1,(i,parts)
 for a,b,t in zip(ts,ts[1:],parts):out.append(f'{len(out)+1}\n{clock(a-delta)} --> {clock(b-delta)}\n{t}')
Path('/mnt/data/Cyrene-V3.3-90s.srt').write_text('\n\n'.join(out)+'\n',encoding='utf-8-sig')
print(len(out))
