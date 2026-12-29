// 镜 05 v2（600–749，20–25 秒）：登记原话。
// v2 重做（f0674）：镜 5–7 连成一个私聊窗口（UnifiedChatWindow 承载），
// 看得见发送者的 /cyrene_commit 周五，一起看星星。和回复
// 「已登记，待确认候选 C7」，下方保留原话、确认方式；移除「手动登记这句话」空按钮。
// 本文件只负责镜 5 期间的窗口内容调度（实际绘制在 UnifiedChatWindow）。

import React from 'react';
import { UnifiedChatWindow } from './UnifiedChatWindow';

export const Scene05: React.FC<{ frame: number; range: readonly [number, number] }> = ({
  frame,
}) => {
  void frame;
  return <UnifiedChatWindow frame={frame} />;
};