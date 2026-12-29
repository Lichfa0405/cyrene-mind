// CyreneFilm90 v2 · 星落成涟 90 秒横屏无声审片版主合成。
// 1920×1080，30 fps，2700 帧（0–2699），无音轨。
// 叠放顺序：底图 → MemoryRipple 特效（按事件选阶段，镜头局部帧映射）→ 场景 → 角标/字幕。
//
// v2 关键约定（BRIEF-v2 / Cyrene-90s-v2 / v1-audit）：
// - RIPPLE_SHOTS 不再含 16：镜 16 删除全局水纹特效触发（RIPPLE_SHOTS 含 16 是
//   f2699 残留水面星点与波圈的根因），Scene16 只自绘一套动画并对齐组合标星芯。
// - 其他镜头按事件选择特效阶段（停留/下坠/水纹/飞行），避免从零反复开场：
//   镜 2 用下坠段、镜 3 用水纹段、镜 7 用确认星点段、镜 9 用找回水纹段。
// - review 版烧录旁白字幕（showCaptions=true）；clean 版关闭旁白字幕但保留
//   界面、品牌、状态标签与网址。两版共用同一场景代码。
// - 83 秒后只保留品牌与 github.com/Lichfa0405/cyrene-mind（Scene16 负责）。

import React from 'react';
import { AbsoluteFill, useCurrentFrame } from 'remotion';
import { SkyBackdrop } from '../components/SkyBackdrop';
import { MemoryRipple } from '../effects/MemoryRipple';
import { FILM_COLORS, FILM_SEED } from './layout90';
import './fonts90';
import { SHOTS, shotAt } from './timeline90';
import { burnedCaptionAt } from './captions90';
import { FilmLabels } from './labels90';
import { Scene01 } from './scenes/Scene01';
import { Scene02 } from './scenes/Scene02';
import { Scene03 } from './scenes/Scene03';
import { Scene04 } from './scenes/Scene04';
import { Scene05 } from './scenes/Scene05';
import { Scene06 } from './scenes/Scene06';
import { Scene07 } from './scenes/Scene07';
import { Scene08 } from './scenes/Scene08';
import { Scene09 } from './scenes/Scene09';
import { Scene10 } from './scenes/Scene10';
import { Scene11 } from './scenes/Scene11';
import { Scene12 } from './scenes/Scene12';
import { Scene13 } from './scenes/Scene13';
import { Scene14 } from './scenes/Scene14';
import { Scene15 } from './scenes/Scene15';
import { Scene16 } from './scenes/Scene16';
import { UnifiedChatWindow } from './scenes/UnifiedChatWindow';

/**
 * 使用 MemoryRipple 特效的镜头 → 特效局部帧起点映射。
 * 特效只认识 0–449 的固定阶段：
 *   0–17 星点亮起 | 18–95 停留 | 96–120 下坠 | 121–269 水面水纹 |
 *   270–299 飞向字标 | 300+ 消散。
 * 每个镜头选一个有内容的阶段起点，避免「从零反复开场」。
 * 镜 16 不在此列（v2 删除全局触发，Scene16 自绘）。
 */
const RIPPLE_PHASES: Readonly<Record<number, number>> = {
  2: 60, // 镜 2 星中倒影：星点停留→下坠（局部 60 起，镜内完成下坠）
  3: 121, // 镜 3 品牌亮相：水纹段（约定之湖）
  7: 18, // 镜 7 确认成约：星点亮起→停留（确认的视觉标记）
  9: 200, // 镜 9 查询返回：水纹余圈（找回的涟漪）
};

export const CyreneFilm90: React.FC<{ showCaptions?: boolean }> = ({ showCaptions = true }) => {
  const frame = useCurrentFrame();
  const shot = shotAt(frame);
  const caption = burnedCaptionAt(frame);

  // 当前镜头组件（16 镜一一对应）。
  const sceneProps = { frame, range: shot.range };
  let scene: React.ReactNode = null;
  switch (shot.id) {
    case 1: scene = <Scene01 {...sceneProps} />; break;
    case 2: scene = <Scene02 {...sceneProps} />; break;
    case 3: scene = <Scene03 {...sceneProps} />; break;
    case 4: scene = <Scene04 {...sceneProps} />; break;
    case 5: scene = <Scene05 {...sceneProps} />; break;
    case 6: scene = <Scene06 {...sceneProps} />; break;
    case 7: scene = <Scene07 {...sceneProps} />; break;
    case 8: scene = <Scene08 {...sceneProps} />; break;
    case 9: scene = <Scene09 {...sceneProps} />; break;
    case 10: scene = <Scene10 {...sceneProps} />; break;
    case 11: scene = <Scene11 {...sceneProps} />; break;
    case 12: scene = <Scene12 {...sceneProps} />; break;
    case 13: scene = <Scene13 {...sceneProps} />; break;
    case 14: scene = <Scene14 {...sceneProps} />; break;
    case 15: scene = <Scene15 {...sceneProps} />; break;
    case 16: scene = <Scene16 {...sceneProps} />; break;
    default: break;
  }

  const ripplePhase = RIPPLE_PHASES[shot.id];

  // 镜 5–7 统一私聊窗口：跨镜存活（帧 600–1049），不随镜头切换重画。
  // 镜 5/6/7 自身不再绘制窗口内容（Scene05–07 为薄封装）。
  const unifiedWindow =
    frame >= 600 && frame <= 1049 ? <UnifiedChatWindow frame={frame} /> : null;

  return (
    <AbsoluteFill style={{ backgroundColor: FILM_COLORS.night }}>
      <SkyBackdrop />
      {ripplePhase !== undefined && (
        <AbsoluteFill>
          {/* 镜头局部帧映射：特效只认识 0–449，按事件选阶段。 */}
          <MemoryRipple frame={frame - shot.range[0] + ripplePhase} seed={FILM_SEED} />
        </AbsoluteFill>
      )}
      {scene}
      {unifiedWindow}
      <FilmLabels
        frame={frame}
        showCaptions={showCaptions}
        captionText={caption ? caption.text : null}
      />
    </AbsoluteFill>
  );
};

export { SHOTS };