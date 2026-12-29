import numpy as np,subprocess as sp,json,zipfile
from pathlib import Path
shots=json.load(open('t33.json'))['shots']
ref=json.loads(zipfile.ZipFile('Cyrene-Production-v3.1.zip').read('timeline-v3.1.json'))['shots']
old=[0,114,249,367,524,656,845,1025,1225,1432,1632,1815,1965,2121,2289,2440,2560,2700]
extra=[4,8,19,10,8,9,10,15,19,16,16,16,10,10,10,0,0]
starts=[0];sample=lambda f:round(f*32000/30)
src=np.frombuffer(sp.check_output(['ffmpeg','-v','error','-i','v33.mp4','-f','f32le','-']),'<f4')
voice=[];frames=[]
for i,(s,r,e) in enumerate(zip(shots,ref,extra)):
 a=s['startFrame'];n=old[i+1]-old[i]+e;u=starts[-1];starts.append(u+n)
 ns=sample(u+n)-sample(u)
 buf=src[sample(a):min(sample(a)+ns,sample(s['endExclusive']))]
 assert max(abs(buf[-640:]))<.005
 voice.append(np.pad(buf,(0,ns-len(buf))))
 motion=np.minimum(np.arange(n,dtype=float),s['durationInFrames']-1)
 for j,c in enumerate(r['cues']):
  if (i,j) in [(0,1),(15,2),(16,0),(16,2)]:continue
  t=c['frame']-r['startFrame'];d=9 if i==2 and j==0 else 8
  length=14 if 7<=i<=11 else 12
  motion[t:t+length+1]=np.linspace(t,t+d,length+1)
 frames.extend(motion+a)
print(starts,flush=True)
np.concatenate(voice).tofile('/tmp/vis.f32')
exec(open('srt.py').read().replace('starts=[0,','unused=[0,').replace('Cyrene-V3.3-90s','Cyrene-V3.4-visual'))
v='/mnt/data/Cyrene-V3.4-visual.mp4'
r=sp.Popen(['ffmpeg','-v','error','-i','v33.mp4','-f','rawvideo','-pix_fmt','yuv420p','-'],stdout=sp.PIPE)
w=sp.Popen(['ffmpeg','-v','error','-y','-f','rawvideo','-s','1920x1080','-pix_fmt','yuv420p','-r','30','-i','-','-f','f32le','-ar','32000','-ac','1','-i','/tmp/vis.f32','-c:v','libx264','-crf','15','-preset','veryfast','-threads','6','-c:a','aac','-b:a','160k','-movflags','faststart',v],stdin=sp.PIPE)
k=-1;b=None
for f in frames:
 while k<np.ceil(f):
  a=b;b=r.stdout.read(3110400);k+=1
 if k==f:w.stdin.write(b)
 else:
  x=round((k-f)*128)
  w.stdin.write(((np.frombuffer(a,'u1').astype('uint16')*x+np.frombuffer(b,'u1').astype('uint16')*(128-x)+64)>>7).astype('uint8').tobytes())
w.stdin.close();assert r.wait()==w.wait()==0
