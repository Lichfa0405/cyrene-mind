import React from 'react';
import { Canvas } from '../components/Canvas';
import { COLORS, MESSAGE_BOX, TYPOGRAPHY } from '../layout';
import { COPY } from '../copy';
import { SERIF_STACK } from '../fonts';
import { fade } from '../lib/animation';
import { QUESTION_IN, QUESTION_OUT } from '../timeline';

/**
 * 消息框与第一句：换个窗口，你还记得我们的约定吗？
 * 0–17 淡入，18–95 停住读，96–119 与问题一起淡出。
 */
export const QuestionScene: React.FC<{ frame: number }> = ({ frame }) => {
  const opacity = fade(frame, QUESTION_IN, QUESTION_OUT);
  if (opacity <= 0) {
    return null;
  }
  const { x, baseline, size } = TYPOGRAPHY.question;
  return (
    <Canvas>
      <g opacity={opacity}>
        <rect
          x={MESSAGE_BOX.x}
          y={MESSAGE_BOX.y}
          width={MESSAGE_BOX.width}
          height={MESSAGE_BOX.height}
          rx={MESSAGE_BOX.radius}
          fill={COLORS.night}
          fillOpacity={0.55}
          stroke={COLORS.ice}
          strokeOpacity={0.48}
          strokeWidth={2}
        />
        <text
          x={x}
          y={baseline}
          textAnchor="middle"
          fontFamily={SERIF_STACK}
          fontSize={size}
          fill={COLORS.text}
        >
          {COPY.question}
        </text>
      </g>
    </Canvas>
  );
};
