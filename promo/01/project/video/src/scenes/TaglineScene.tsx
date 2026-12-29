import React from 'react';
import { Canvas } from '../components/Canvas';
import { COLORS, TYPOGRAPHY } from '../layout';
import { COPY } from '../copy';
import { SERIF_STACK } from '../fonts';
import { fade } from '../lib/animation';
import { CLOSING_OUT, TAGLINE_IN } from '../timeline';

/**
 * 尾句：让记忆延续，让故事生长。
 * 360–377 淡入（浅粉，只出现在记忆出现的位置），432–449 随字标一起淡出。
 */
export const TaglineScene: React.FC<{ frame: number }> = ({ frame }) => {
  const opacity = fade(frame, TAGLINE_IN, CLOSING_OUT);
  if (opacity <= 0) {
    return null;
  }
  const { x, baseline, size } = TYPOGRAPHY.tagline;
  return (
    <Canvas>
      <g opacity={opacity}>
        <text
          x={x}
          y={baseline}
          textAnchor="middle"
          fontFamily={SERIF_STACK}
          fontSize={size}
          fill={COLORS.memory}
        >
          {COPY.tagline}
        </text>
      </g>
    </Canvas>
  );
};
