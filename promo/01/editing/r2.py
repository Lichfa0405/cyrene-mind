import glob,zipfile,json,subprocess as sp, numpy as np,io,re
from PIL import Image
z=zipfile.ZipFile('Cyrene-Production-v3.1.zip')
shots=json.loads(z.read('timeline-v3.1.json'))['shots']
p=sp.Popen(['ffmpeg','-v','error','-xerror','-i','/mnt/data/Cyrene-V3.2-review.mp4','-pix_fmt','rgb24','-f','rawvideo','-'],stdout=sp.PIPE)
for s in shots:
 t=s['id'];d=[];l=[];prev=None
 for f in range(s['startFrame'],s['endExclusive']):
  a=np.frombuffer(p.stdout.read(1080*1920*3),np.uint8).reshape(1080,1920,3)
  b=a[::6,::6].astype('int16');l.append(b.mean())
  if prev is not None and abs(b-prev).mean()>.02:d.append(f)
  prev=b
  if f==s['holdFrom']:hold=b
  if f in [41,58,200,208,217,269,210,214]:Image.fromarray(a).save('/tmp/q%d.png'%f)
  if f in [c['frame']+10 for c in s['cues']]+[s['endExclusive']-1]:
   Image.fromarray(a).resize((360,203)).save('/tmp/r2/%s-%04d.png'%(t,f))
  if f==s['endExclusive']-1:
   name=next(n for n in z.namelist() if n.endswith('f%04d.png'%f))
   r=np.array(Image.open(io.BytesIO(z.read(name))).convert('RGB'))
   print(t,round(abs(a.astype('int16')-r).mean(),3),round(abs(b-hold).mean(),3),int(min(l)),[len([u for u in d if 0<=u-c['frame']<10]) for c in s['cues']],flush=True)
assert not p.stdout.read() and p.wait()==0
