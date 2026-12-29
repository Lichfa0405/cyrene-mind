import React from 'react';
import { Canvas } from './Canvas';
import { TYPOGRAPHY, COLORS } from '../layout';
import { COPY } from '../copy';
import { SANS_STACK } from '../fonts';
import { fade } from '../lib/animation';
import { LABEL_OUT } from '../timeline';

/**
 * 角标（最顶层，不归特效控制）：左上角「概念演示」。
 * 前 270 帧始终显示；270–299 窗口内移除；449 帧不出现，
 * 循环时只有角标在第 0 帧重新出现。
 */
export const StoryLabel: React.FC<{ frame: number }> = ({ frame }) => {
  const opacity = fade(frame, null, LABEL_OUT);
  if (opacity <= 0) {
    return null;
  }
  const { x, baseline, size } = TYPOGRAPHY.label;
  return (
    <Canvas>
      <g opacity={opacity}>
        <text
          x={x}
          y={baseline}
          textAnchor="start"
          fontFamily={SANS_STACK}
          fontSize={size}
          fill={COLORS.ice}
        >
          {COPY.label}
        </text>
      </g>
    </Canvas>
  );
};
