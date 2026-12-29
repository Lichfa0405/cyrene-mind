import glob,zipfile,json,subprocess as sp, numpy as np,io,re
from PIL import Image
z=zipfile.ZipFile('Cyrene-Production-v3.1.zip')
shots=json.loads(z.read('timeline-v3.1.json'))['shots']
for letter,offset,count in [('A',0,420),('B',1320,180),('C',2490,210)]:
 p=sp.Popen(['ffmpeg','-loglevel','error','-i',glob.glob('/tmp/sample-'+letter+'*mp4')[0],'-pix_fmt','rgb24','-f','rawvideo','-'],stdout=sp.PIPE)
 prev=None;delta=[];lum=[]
 for f in range(offset,offset+count):
  a=np.frombuffer(p.stdout.read(1080*1920*3),np.uint8).reshape(1080,1920,3)
  s=next(x for x in shots if x['startFrame']<=f<x['endExclusive'])
  b=a[::4,::4].astype('int16');lum.append(b.mean())
  if prev is not None:delta.append((f,abs(b-prev).mean()))
  prev=b
  if f==s['holdFrom']:hold=b
  if f==s['endExclusive']-1:
   name=next(n for n in z.namelist() if n.endswith('f%04d.png'%f))
   r=np.array(Image.open(io.BytesIO(z.read(name))).convert('RGB'))
   print(f,round(abs(a.astype('int16')-r).mean(),3),round(abs(b-hold).mean(),3),re.findall('font-size="(.*?)"',z.read(name.replace('静态设计','矢量源文件').replace('.png','.svg')).decode())[:12])
  if f in [41,200,213,223,119,120,269,270,2609,2610,2699]:Image.fromarray(a).save('/tmp/q%d.png'%f)
 print(letter,round(min(lum),2),sorted(delta,key=lambda x:-x[1])[:4],[(f,round(v,3)) for f,v in delta if f in [120,270,2610]])
 assert not p.stdout.read() and p.wait()==0
