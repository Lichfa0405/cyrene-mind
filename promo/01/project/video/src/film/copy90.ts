// CyreneFilm90 v2 全片文案（BRIEF-v2 + Cyrene-90s-v2 第二轮返工单）。
// 所有聊天均为虚构演示（常驻「流程示意」），不出现真实账号/数据库/令牌。
// 插件回复文本逐字取自 cyrene-memory main.py（fa3948d）：
//   cyrene_commit → 「已登记，待确认候选 {id}\n原话：{text}\n用 /cyrene_confirm {id} 确认」
//   cyrene_confirm → 「已确认承诺 {id}\n{text}」
//   cyrene_commitments → 「没有找到已确认的承诺。」/「【已确认承诺】\n1. {text}  ← 出处 {refs}」
//   群聊/未授权 → 「这里不方便谈这类事，私聊找我吧。」
// C7、A17#42、M9 均为虚构标识（样张口径）。

export const FILM_COPY = {
  // 主标题与品牌
  title: '换个窗口，她还记得吗？',
  brand: 'Cyrene Mind',
  brandSub: '给 AI 的长期记忆',
  brandLine: '让一次确认，跨过下一次对话',
  repo: 'github.com/Lichfa0405/cyrene-mind',
  cta: '查看代码 · 参与讨论',

  // 角标
  scenarioLabel: '情景演示',
  flowLabel: '流程示意 · 授权私聊',
  futureLabel: '未来预览 · 规划中',
  groupTag: '权限边界示意',
  pilotTag: '授权私聊试点',

  // 镜 01：对方的话与新会话问句
  herLine: '那就说好了？',
  userLine: '周五，一起看星星。',
  newChat: '新对话',
  newSession: '新会话',
  question: '换个窗口，她还记得吗？',
  emptyHint: '（空白会话）',

  // 镜 02：星中倒影
  promise: '「周五，一起看星星。」',
  promisePlain: '周五，一起看星星。',
  hintLine: '这句话，是怎么留下来的？',

  // 镜 04：并排选择（人选中的那句）
  candidateAuto: '有空去看星星吧',
  candidateHuman: '周五，一起看星星。',
  selectHint: '由人选中，系统不自行判断',

  // 镜 05–07：登记 / 查询 / 确认（统一私聊窗口）
  commitCmd: '/cyrene_commit',
  confirmCmd: '/cyrene_confirm',
  queryCmd: '/cyrene_commitments',
  candidateId: 'C7',
  commitmentId: 'M9',
  sourceRef: 'A17#42',
  commitReplyL1: '已登记，待确认候选 C7',
  commitReplyL2: '原话：周五，一起看星星。',
  commitReplyL3: '用 /cyrene_confirm C7 确认',
  confirmReplyL1: '已确认承诺 M9',
  confirmReplyL2: '周五，一起看星星。',
  emptyResult: '没有找到已确认的承诺。',
  listTitle: '【已确认承诺】',
  listLine1: '1. 周五，一起看星星。',
  listLine2: '← 出处 A17#42',
  cmdUser: '我',
  cmdBot: '昔涟',
  pendingTag: '待确认',
  confirmedTag: '已确认',

  // 镜 08–09：重启换窗（同一授权账号、新会话）
  restart: '服务重启中…',
  restartDone: '服务已重启',
  sameAccount: '同一授权账号',
  oldMsgTag: '原消息 · 周一晚',
  newSessionTag: '新会话 · 查询结果',
  waiting: '查询中…',

  // 镜 10：来源
  sourceTag: '来源示意',

  // 镜 11：权限边界
  otherAccount: '另一测试账号 · 无记录',
  groupChat: '群聊',
  onlyOwnRecords: '只查自己的记录',
  groupRefusal: '这里不方便谈这类事，私聊找我吧。',

  // 镜 12：接入链路（一条消息依次经过三个名称）
  chainAstrBotName: 'AstrBot 私聊',
  chainAstrBotRole: '聊天窗口',
  chainPluginName: 'Cyrene Memory',
  chainPluginRole: '插件 · 连接宿主',
  chainCoreName: 'Cyrene Mind',
  chainCoreRole: '记忆核心',
  msgTicket: '一句话',

  // 镜 13–15：未来预览
  futureSort: '后台整理记忆',
  pendingCheck: '待核对',
  futureUserLine: '周五有雨，改周六吧。',
  futureReply: '好，我先记下这个提议。',
  oldPromise: '周五 · 原约定',
  newPromisePending: '周六 · 待确认',
  listTaskAsk: '帮我准备观星清单',
  listTaskResult: '红光手电、保暖衣、星图',

  // 镜 16：收尾（两屏）
  closingLine1: '如果是你，',
  closingLine2: '最想让她记住哪一句话？',
} as const;

/** 演示数据单一来源：全片所有界面从这一份数据生成，不给每镜单独编记录。 */
export const DEMO_DATA = {
  /** 登记时的原话（镜 01 用户消息 = 镜 05 登记内容 = 镜 09 查询结果）。 */
  promiseText: '周五，一起看星星。',
  /** 待确认候选号（虚构）。 */
  candidateId: 'C7',
  /** 确认后记录号（虚构）。 */
  commitmentId: 'M9',
  /** 出处标记：会话#消息（虚构，示意数据）。 */
  sourceRef: 'A17#42',
} as const;