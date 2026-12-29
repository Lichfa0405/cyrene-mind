import numpy as np,re
from pathlib import Path
from scipy.ndimage import gaussian_filter1d,maximum_filter1d
from scipy.signal import butter,sosfilt
R=48000;N=101*R
a,b=[np.fromfile('/tmp/'+n+'.raw','f').reshape(-1,2) for n in '一水']
v=np.zeros(N,'f');v[57600:57600+96*R]=np.fromfile('/tmp/vo','f')[:96*R]
def level(x):
 return np.mean(x.reshape(-1,480)**2,axis=1)
def interp(x):
 return np.interp(np.arange(N)/480,np.arange(len(x)),x).astype('f')
def gain(x):return 10**(x/20)
t=np.arange(N)/R
def music(src,begin,end,at,start,stop):
 y=src[round(begin*R):round(end*R)].copy()
 u=np.arange(len(y))/R
 fade=np.sin(np.clip(u/start,0,1)*np.pi/2)*np.sin(np.clip((end-begin-u)/stop,0,1)*np.pi/2)
 pos=round(at*R)
 bed[pos:pos+len(y)] += y*fade[:,None]
def shift(m):
 n=int(m[1])*60000+int(m[2])*1000+int(m[3])+1200
 return f'00:{n//60000:02}:{n//1000%60:02},{n%1000:03}'
Path('/mnt/data/Cyrene-V3.5.srt').write_text(re.sub(r'00:(\d+):(\d+),(\d+)',shift,Path('Cyrene-V3.4-visual.srt').read_text()))
for tag in ['A','B']:
 bed=np.zeros((N,2),'f')
 music(a,0,16,0,.04,1.95)
 music(a,89.75,127,13.55,1.35,1.75)
 music(b,50.75,63.58,49.25,1.35,.45)
 if tag=='A':
  music(b,159.45,197.6,61.35,.65,2.45)
 else:
  music(b,91.4,129,61.45,1.12,3.4)
 music(a,195.45,202.65,93.8,2.15,.54)
 speech=gaussian_filter1d(maximum_filter1d(np.clip((10*np.log10(level(v)+1e-10)+45)/16,0,1),44),14)
 energy=10*np.log10(gaussian_filter1d(level(bed.mean(1)),105)+1e-10)
 target=np.interp(t,[0,4,15,36,45,60,67,84,89,95,97,98.8,101],[-26,-27,-26,-27,-29,-28,-26,-25,-27,-27,-22,-23,-29])
 db=target-interp(speech)*6.5-interp(np.maximum(energy,-27))
 bed*=gain(db)[:,None]
 band=butter(2,[950,4400],fs=R,btype='bandpass',output='sos')
 bed-=.23*interp(speech)[:,None]*sosfilt(band,bed,axis=0)
 out=bed+v[:,None]
 print(tag, np.max(abs(out)),np.std(bed),np.std(out))
 out*=.89/max(1,np.max(abs(out)))
 out.tofile('/tmp/'+tag+'.raw')
