import numpy as np,subprocess as sp,json,re
v='/mnt/data/Cyrene-V3.4-visual.mp4'
a=np.fromfile('/tmp/vis.f32','<f4')
b=np.frombuffer(sp.check_output(['ffmpeg','-v','error','-i',v,'-f','f32le','-']),'<f4')[:len(a)]
print(len(a),len(b),np.corrcoef(a,b)[0,1])
x=[int(h)*3600000+int(m)*60000+int(s)*1000+int(ms) for h,m,s,ms in re.findall(r'(\d\d):(\d\d):(\d\d),(\d\d\d)',open(v[:-3]+'srt').read())]
assert x==sorted(x) and len(x)==78 and x[-1]<96000
sp.run(['ffprobe','-v','error','-count_frames','-show_entries','stream=duration,nb_read_frames,r_frame_rate','-of','csv',v])
