import React from 'react';
import { AbsoluteFill, useCurrentFrame } from 'remotion';
import { SkyBackdrop } from './components/SkyBackdrop';
import { StoryLabel } from './components/StoryLabel';
import { COLORS, SEED } from './layout';
import { MemoryRipple } from './effects/MemoryRipple';
import { BrandLockupScene } from './scenes/BrandLockupScene';
import { QuestionScene } from './scenes/QuestionScene';
import { ReplyScene } from './scenes/ReplyScene';
import { TaglineScene } from './scenes/TaglineScene';

/**
 * CyreneTeaser · 星落成涟 15 秒无声概念样片。
 * 单条时间线 0–449，绝对帧由本组件取帧后逐层传入。
 * 叠放顺序（共用接口约定）：底图 → 特效 → 聊天框和正文 → 组合标 → 角标。
 */
export const CyreneTeaser: React.FC = () => {
  const frame = useCurrentFrame();
  return (
    <AbsoluteFill style={{ backgroundColor: COLORS.night }}>
      <SkyBackdrop />
      <AbsoluteFill>
        <MemoryRipple frame={frame} seed={SEED} />
      </AbsoluteFill>
      <QuestionScene frame={frame} />
      <ReplyScene frame={frame} />
      <TaglineScene frame={frame} />
      <BrandLockupScene frame={frame} />
      <StoryLabel frame={frame} />
    </AbsoluteFill>
  );
};
