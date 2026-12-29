import subprocess as sp, numpy as np, re,pathlib
p=pathlib.Path('/mnt/data')
v=str(p/'Cyrene-V3.3-90s.mp4');o=str(p/'Cyrene-V3.3-calm')
F=[0,1025,1225,1432,1632,1815,1965,2700]
add=[0,13,13,13,12,9,0];pad=[0,6,6,6,6,0,0]
def sample(f):return round(f*32000/30)
audio=np.frombuffer(sp.check_output(['ffmpeg','-v','error','-i',v,'-f','f32le','-']),'<f4')
af=[];vf=[];offset=0
for i,(a,b) in enumerate(zip(F,F[1:])):
 dur=b-a; n=dur+add[i]; s=audio[sample(a):sample(b)]
 if add[i]:
  x=np.frombuffer(sp.check_output(['ffmpeg','-v','error','-f','f32le','-ar','32000','-ac','1','-i','-','-af',f'rubberband=tempo={dur/n}:pitch=1:formant=preserved','-f','f32le','-'],input=s.tobytes()),'<f4')
  print(i,len(x)/32000,n/30,np.max(abs(x[-1600:])),np.max(abs(x)),flush=True);s=x
 count=sample(a+offset+n)-sample(a+offset)
 af.extend([np.pad(s[:count],(0,max(0,count-len(s)))),np.zeros(sample(a+offset+n+pad[i])-sample(a+offset+n),'<f4')])
 vf.extend([a+int(j*dur/n) for j in range(n)]+[b-1]*pad[i]);offset+=pad[i]+add[i]
np.concatenate(af).tofile('/tmp/voice.f32')
def retime(m):
 h,mi,ss,ms=map(int,m.groups());f=(h*3600+mi*60+ss+ms/1000)*30
 i=next(i for i in range(len(add)) if F[i]<=f<F[i+1])
 t=round((f+sum(add[:i])+sum(pad[:i])+add[i]*(f-F[i])/(F[i+1]-F[i]))*1000/30)
 return f'00:{t//60000:02}:{t//1000%60:02},{t%1000:03}'
pathlib.Path(o+'.srt').write_text(re.sub(r'(\d+):(\d+):(\d+),(\d+)',retime,(p/'Cyrene-V3.3-90s.srt').read_text()))
from collections import Counter
c=Counter(vf)
r=sp.Popen(['ffmpeg','-v','error','-i',v,'-f','rawvideo','-pix_fmt','yuv420p','-'],stdout=sp.PIPE)
w=sp.Popen(['ffmpeg','-v','error','-y','-f','rawvideo','-s','1920x1080','-pix_fmt','yuv420p','-r','30','-i','-','-f','f32le','-ar','32000','-ac','1','-i','/tmp/voice.f32','-c:v','libx264','-crf','15','-preset','veryfast','-c:a','aac','-b:a','160k','-movflags','faststart',o+'.mp4'],stdin=sp.PIPE)
for i in range(2700):
 x=r.stdout.read(3110400);assert len(x)==3110400
 w.stdin.write(x*c[i])
w.stdin.close();assert w.wait()==r.wait()==0
