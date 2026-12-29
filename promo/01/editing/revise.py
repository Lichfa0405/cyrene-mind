from pathlib import Path
import json,zipfile,re,base64
p=Path('/mnt/data')
h=Path('Cyrene-Real-Storyboard.html').read_text()
a,b=h.split('const d=',1)
d,k=json.JSONDecoder().raw_decode(b)
labels='据真实对话改编 据真实对话改编 项目介绍 据真实对话改编 工作过程示意 据真实对话改编 据真实对话改编 据真实对话改编 分工示意 插件机制示意 已验证流程·授权私聊试点 规划中 规划中 规划中 规划中 观众互动 招募测试'.split()
changes={3:'这就是 Cyrene Mind 想接住的事。',6:'服务器重启后，我担心显示器有问题。她帮我查了启动日志。',7:'又连不上了。顺着上次的线索，这回查到了网络出口。',9:'AstrBot 接入对话与工具，外部助手执行任务，Cyrene Mind 记住并关联上下文。'}
beats="""引语淡入|亮起「跑完了」|浮出下方疑问，切至同一句气泡
保留原句，移入右侧气泡|左侧回答分两行出现|强调「关键帧」，带出上次聊到的事
品牌标志显现|显出「接得上上一次」|接入说明淡入，切至试卷问题
先显示选卷问题|回答落下，突出「填空题」|点亮「二十分钟」，显示复习计划
左侧问题出现|依次展开考点和题型|停在「二十分钟做填空」，切回深色聊天
右侧重启问题出现|先显「先不用」再展开依据|突出「没再看到相关报错」，保留日志说明
上次的连接问题入场|依次显示客户端和连接状态|强调「网络出口」，停留后切下一问
先出现进度询问|显示「八份报告」|点亮「值得再查」，引出分工
第一行 AstrBot 随旁白亮起|第二行外部 Agent 亮起|第三行 Cyrene Mind 亮起，三行同屏保留
回放开场原句|突出没有项目名，展开当前任务|亮起「复查关键帧」，切至试点
先显示授权私聊范围和确认条件|出现重启后换窗找回的结果|补出其他账号及群聊限制，保留至切镜
首帧显示规划标注和主句|左侧即时对话显现|右侧后台整理显现，两侧并列
委托原句显现|先亮主对话里的高数题|再亮后台宣传片进度，两线停留
问题和临时决定出现|原计划降亮，新提议亮起|强调「等你确认」，不演成已执行
先亮进展标题|展示已整理的分镜|突出待选择的开场画面，切至提问
第一行淡入|补出下半句|只留问题，切净后再上网址
标志和网址首帧可见|邀请语轻淡入|静置到末帧，网址不淡出""".splitlines()
assert len(beats)==len(d)==len(labels)==17
brief="""# Cyrene Mind 90 秒宣传片 · dsh 动画交接稿

沿用 1920×1080、30 fps、2700 帧。静态画面是每镜结束时的构图参考。使用 SVG 拆分文字、气泡和标志，PNG 用于比对。保持字号与位置，禁止整页推拉、逐字蹦跳或连续闪光。每次淡入用 6–9 帧，小幅位移不超过 12 px。角标从首帧保留至切镜。最后一个动作完成后留出阅读时间，下一镜从边界帧开始，避免文字叠化。

旁白由使用者讲述，称昔涟为「她」。气泡按发言人自称「我」。不朗读角标和网址。对话仅为脱敏改编，不能据此断言每次都触发了记忆检索。分工、机制、已验证试点与未来规划各保留独立标注。第 11 镜仅指授权私聊中的承诺找回。第 12–15 镜全程保留「规划中」。

以下为全片绝对帧，首尾均含。先做 01–03、09、16A–16B 的无声动态样片，检查 1080p 和 360px 宽度。第 09 镜包含两个英文名称，六秒可能偏紧，最终按真实 TTS 波形对齐三行。必要时从第 10 镜借时，保持总时长，勿强行加速。字幕避开正文，片尾问题不重复烧录。配乐最后加入。样片待审，不发布。
"""
for i,x in enumerate(d):
 x[3]=labels[i];x[4]=changes.get(i+1,x[4])
 s,e=map(int,re.search(r'(\d+)–(\d+) 秒',x[0]).groups());f=s*30;n=(e-s)*30
 cues=[f,f+round(.31*n),f+round(.59*n)] if i!=16 else [f,f+9,f+24]
 brief+='\n## '+x[0]+'\n\n'+x[3]+'　｜　'+x[4]+'\n\n'+''.join(f'- f{t:04}　{u}\n' for t,u in zip(cues,beats[i].split('|')))
html=a+'const d='+json.dumps(d,ensure_ascii=False)+b[k:]
(p/'Cyrene-Static-v3.html').write_text(html)
(p/'Cyrene-dsh-v3.md').write_text(brief)
with zipfile.ZipFile('Cyrene-Real-Frames.zip') as z,zipfile.ZipFile(p/'Cyrene-Production-v3.zip','w',8) as out:
 for name in z.namelist():
  data=z.read(name)
  if name=='建议旁白.txt':data='\n\n'.join(x[4] for x in d).encode()
  if name=='制作说明.md':data+=('\n\n01 为同一对话的开场摘句。05 工作过程示意，09 分工示意，10 插件机制示意。人称和节拍见 Cyrene-dsh-v3.md。').encode()
  out.writestr(name,data)
 out.writestr('Cyrene-dsh-v3.md',brief)
with zipfile.ZipFile(p/'Cyrene-Production-v3.zip') as z:
 assert not z.testzip()
 assert all(base64.b64decode(x[1].split(',')[1])==z.read(n) for x,n in zip(d,sorted(n for n in z.namelist() if n.endswith('.png'))))
 assert len(z.read('建议旁白.txt').decode().split('\n\n'))==17
 assert '记忆系统保留上下文' not in html+brief
 print('OK',len(z.namelist()))
