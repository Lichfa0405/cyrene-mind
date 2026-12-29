// 镜 06 v2（750–899，25–30 秒）：未确认查不到。
// v2 重做：保留待确认提示（统一窗口内引用条与回复卡仍在），再发
// /cyrene_commitments，出现「没有找到已确认的承诺。」只出现一次。
// 旁白改为「还没确认，这句话就不会出现在约定里。」（captions90 已同步）。
// 禁止出现统计面板（v1 的「0 条」面板已删除）。

import React from 'react';
import { UnifiedChatWindow } from './UnifiedChatWindow';

export const Scene06: React.FC<{ frame: number; range: readonly [number, number] }> = ({
  frame,
}) => {
  void frame;
  return <UnifiedChatWindow frame={frame} />;
};