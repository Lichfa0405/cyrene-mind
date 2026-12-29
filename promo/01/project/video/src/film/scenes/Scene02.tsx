// 镜 02 v2（120–239，4–8 秒）：星中倒影。旧消息从一颗星的倒影里浮出，
// 右下出现「这句话，是怎么留下来的？」。角标「情景演示」。
// 特效（CyreneFilm90 RIPPLE_PHASES[2]=60）提供星点停留→下坠→触水，
// 本场景只画文字与倒影光斑，不重复画星。

import React from 'react';
import { Canvas } from '../../components/Canvas';
import { FILM_COLORS, FONT_SIZE } from '../layout90';
import { SANS_STACK, SERIF_STACK } from '../fonts90';
import { FILM_COPY } from '../copy90';
import { fade, prog } from '../lib';

/** 倒影光斑中心（与特效 IMPACT 960,768 对齐）。 */
const REFLECT = { x: 960, y: 768 };

export const Scene02: React.FC<{ frame: number; range: readonly [number, number] }> = ({
  frame,
  range,
}) => {
  const f = frame - range[0];
  // 旧消息：24–54 从倒影浮出，停住读，100–119 淡出。
  const rise = prog(f, [24, 54]);
  const msgOpacity = fade(f, [24, 54], [100, 119]);
  const msgY = REFLECT.y - 300 * rise;
  // 提示句：56–76 淡入。
  const hintOpacity = fade(f, [56, 76], [108, 119]);

  return (
    <Canvas>
      {/* 水面倒影光斑（特效触水点的承接） */}
      <g opacity={0.85}>
        <ellipse cx={REFLECT.x} cy={REFLECT.y + 20} rx={170} ry={22} fill="rgba(169,205,255,0.10)" />
      </g>

      {/* 旧消息从倒影浮出 */}
      {msgOpacity > 0 && (
        <text
          x={960}
          y={msgY}
          textAnchor="middle"
          fontFamily={SERIF_STACK}
          fontSize={FONT_SIZE.bodyLarge}
          fill={FILM_COLORS.text}
          opacity={msgOpacity}
        >
          {FILM_COPY.promise}
        </text>
      )}

      {/* 右下提示句 */}
      {hintOpacity > 0 && (
        <text
          x={1824}
          y={880}
          textAnchor="end"
          fontFamily={SANS_STACK}
          fontSize={FONT_SIZE.message}
          fill={FILM_COLORS.ice}
          opacity={hintOpacity}
        >
          {FILM_COPY.hintLine}
        </text>
      )}
    </Canvas>
  );
};