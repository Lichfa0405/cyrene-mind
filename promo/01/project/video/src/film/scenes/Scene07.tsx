// 镜 07 v2（900–1049，30–35 秒）：确认成约。
// v2 重做（f0950）：发送 /cyrene_confirm C7，回复「已确认承诺 M9」与原话；
// 候选号 C7 和记录号 M9 各用各的；字幕说确认时屏幕不能还是 0 条
// （v2 无数字面板，状态变化靠回复与星点呈现）；取消数字面板。
// 出处标记「出处 A17#42 · 原消息 · 周一晚（示意）」在确认后出现（重启前可读）。

import React from 'react';
import { UnifiedChatWindow } from './UnifiedChatWindow';

export const Scene07: React.FC<{ frame: number; range: readonly [number, number] }> = ({
  frame,
}) => {
  void frame;
  return <UnifiedChatWindow frame={frame} />;
};