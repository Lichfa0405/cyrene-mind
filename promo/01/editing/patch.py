import json,re,zipfile,csv,io
from pathlib import Path
p=Path('/mnt/data')
old='Cyrene-dsh-v3.md'
new='Cyrene-dsh-v3.1.md'
z=zipfile.ZipFile(p/'Cyrene-Production-v3.zip')
s=(p/old).read_text()
assert s==z.read(old).decode()
parts=s.split('\n## ')[1:]
intro="""# Cyrene Mind · V3.1 无声样片任务书

本轮交付三段独立的无声 MP4。沿用 V3 静态稿和旁白，1920×1080，30 fps，全片参考时间轴共 2700 帧。先交样片与边界检查图，等审片反馈。暂不渲染全片、不合成语音、不加配乐或烧录字幕、不发布。

| 样片 | 镜头 | 全片绝对帧（含首尾） | 帧数 | 时长 |
|---|---|---|---:|---:|
| A | 01–03 | f0000–f0419 | 420 | 14 秒 |
| B | 09 | f1320–f1499 | 180 | 6 秒 |
| C | 16A–16B | f2490–f2699 | 210 | 7 秒 |

## 唯一切镜规则

以包内 timeline-v3.1.json 为准。每镜只在 startFrame ≤ f < endExclusive 时可见。镜内帧号只触发当前镜的元素动作。每镜最后一个动作在 9 帧内完成，恢复 PNG 的终态构图并保持到末帧（含）。禁止提前退场、跨镜叠化、插黑帧或让下一镜元素预先出现。下一镜首帧直接换景。样片截断处停在本镜末帧，勿补下一镜。f2700 不输出。

按全片绝对帧截取。若单独合成，样片局部帧加该段首帧即全片帧。用 SVG 拆分气泡、标志与文字，沿用字号和位置。每次淡入用 6–9 帧，小幅位移不超过 12 px。禁止整页推拉、逐字蹦跳或连续闪光。角标从首帧保持至末帧。

## 对照检查

交三段成片及 f0119/0120、f0269/0270、f0419、f1320、f1499、f2489 后的样片首帧 f2490、f2609/2610、f2699 的截图。每镜末帧与对应 PNG 对照，首帧检查上一镜无残留。另按 360px 宽检查字距、角标和网址。报告每段帧数、时长、无音轨检查及差异。

## 名称与展示范围

Cyrene Mind 是项目名。03 中的 Cyrene Memory 指接入 AstrBot 的记忆插件。09 画面的「外部 Agent」与旁白的「外部助手」指同一执行方。冻结版保留画面和旁白用词，勿自行加括号或增加说明层。

""".replace('f2489 后的样片首帧 f2490','f2490')+s.split('\n\n')[2]+"""

## 后续配音

本轮严格按下表帧号。配音阶段使用相同音色和语速逐镜合成，填写 TTS时长表.csv，按真实波形记录有效时长和停顿。先通看全片余量，再决定精简文案或重排边界。09 和 10 分别测量，不预先借时，不强行加速。调整后另出时间轴，保留 90 秒总长。字幕避开正文，片尾不重复烧录问题，配乐最后加入。

"""
mapping={'，切至同一句气泡':'','，切至试卷问题':'','，切回深色聊天':'','，停留后切下一问':'','，引出分工':'，保留本镜分工说明','，切至试点':'','，切至提问':'','只留问题，切净后再上网址':'完整保留两行提问，不出现网址','第一行 AstrBot 随旁白亮起':'第一行 AstrBot 亮起','保留至切镜':'保留到本镜末帧'}
for k in mapping:assert s.count(k)>=1
tab=io.StringIO();w=csv.writer(tab);w.writerow(['镜头','可用秒数','旁白','音色','语速','实测有效秒数','保留停顿秒数','余量秒数（负数为超时）'])
shots=[];start=0
for i,part in enumerate(parts):
 for k,v in mapping.items():part=part.replace(k,v)
 title,body=part.split('\n',1);id=title.split()[0];end=int(title[-4:])+1
 cues=[dict(frame=int(f),action=t) for f,t in re.findall(r'- f(\d+)　(.+)',body)]
 assert len(cues)==3 and cues[0]['frame']==start and cues[-1]['frame']+9<=end and '切' not in str(cues)
 hold=cues[-1]['frame']+(0 if id in ('16A','16B') else 9)
 shots.append(dict(id=id,startFrame=start,endExclusive=end,durationInFrames=end-start,holdFrom=hold,cues=cues))
 row=i+2
 w.writerow([id,(end-start)//30,body.split('｜　')[1].splitlines()[0],'','','','',f'=IF(COUNT(F{row}:G{row})=2,B{row}-F{row}-G{row},"")'])
 edge=f'全片 f{end:04} 才进入 {parts[i+1].split()[0]} 镜。' if end<2700 else '全片结束。'
 intro+='## '+title[:-5]+f'f{start:04}–f{end-1:04}\n'+body.strip('\n')+f'\n\n终态保持 f{hold:04}–f{end-1:04}。'+edge+'\n\n'
 start=end
assert start==2700 and len(shots)==17
assert [f for x in shots for f in range(x['startFrame'],x['endExclusive'])]==list(range(2700))
assert z.read('建议旁白.txt').decode().split('\n\n')==[r[2] for r in list(csv.reader(io.StringIO(tab.getvalue())))[1:]]
(p/new).write_text(intro)
dst=p/'Cyrene-Production-v3.1.zip'
with zipfile.ZipFile(dst,'w',8) as out:
 for n in z.namelist():
  if n!=old:out.writestr(n,z.read(n).replace(old.encode(),new.encode()) if n.endswith('.md') else z.read(n))
 out.writestr(new,intro);out.writestr('timeline-v3.1.json',json.dumps(dict(fps=30,totalFrames=2700,shots=shots),ensure_ascii=False,indent=2));out.writestr('TTS时长表.csv',tab.getvalue().encode('utf-8-sig'))
with zipfile.ZipFile(dst) as o:
 assert not o.testzip() and o.read(new)==(p/new).read_bytes()
 assert all(o.read(n)==z.read(n) for n in z.namelist() if not n.endswith('.md'))
 print(intro.split('## 01')[1][:210],len(o.namelist()))
