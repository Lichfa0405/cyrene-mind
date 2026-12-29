// 镜 03 v2（240–419，8–14 秒）：首次亮出 Cyrene Mind，副标题「给 AI 的长期记忆」
// → v2 补充「负责长期记忆」的说明（旁白：我们叫它 Cyrene Mind，负责长期记忆）。
// 镜头沿发光细线回到一张消息卡，标出「约定当晚」。
// 复用 lockup.svg 组合标（920×160，禁止重排）。无角标（品牌亮相段）。

import React from 'react';
import { AbsoluteFill, Img, staticFile } from 'remotion';
import { Canvas } from '../../components/Canvas';
import { FILM_COLORS, FONT_SIZE } from '../layout90';
import { LOCKUP } from '../../layout';
import { SANS_STACK, SERIF_STACK } from '../fonts90';
import { FILM_COPY } from '../copy90';
import { fade, prog } from '../lib';

export const Scene03: React.FC<{ frame: number; range: readonly [number, number] }> = ({
  frame,
  range,
}) => {
  const f = frame - range[0];
  // 组合标：0–30 淡入。
  const lockOpacity = fade(f, [0, 30], [150, 174]);
  // 副标题：24–48 淡入。
  const subOpacity = fade(f, [24, 48], [150, 174]);
  // 发光细线：从品牌向下引到消息卡（60–110 生长）。
  const lineGrow = prog(f, [60, 110]);
  // 消息卡「约定当晚」：96–126 淡入。
  const cardOpacity = fade(f, [96, 126], [162, 179]);

  const lineEndY = 560 + 180 * lineGrow;

  return (
    <AbsoluteFill>
      <Canvas>
        {/* 发光细线 */}
        {lineGrow > 0 && (
          <line
            x1={960}
            y1={500}
            x2={960}
            y2={lineEndY}
            stroke={FILM_COLORS.ice}
            strokeOpacity={0.6}
            strokeWidth={2}
            strokeDasharray="6 8"
          />
        )}

        {/* 消息卡：约定当晚 */}
        {cardOpacity > 0 && (
          <g opacity={cardOpacity}>
            <rect
              x={560}
              y={620}
              width={800}
              height={180}
              rx={24}
              fill="rgba(10,18,42,0.72)"
              stroke={FILM_COLORS.memory}
              strokeOpacity={0.6}
              strokeWidth={2}
            />
            <text
              x={960}
              y={700}
              textAnchor="middle"
              fontFamily={SERIF_STACK}
              fontSize={FONT_SIZE.message}
              fill={FILM_COLORS.text}
            >
              {FILM_COPY.promise}
            </text>
            <text
              x={960}
              y={766}
              textAnchor="middle"
              fontFamily={SANS_STACK}
              fontSize={FONT_SIZE.small}
              fill={FILM_COLORS.memory}
            >
              约定当晚
            </text>
          </g>
        )}

        {/* 副标题 */}
        {subOpacity > 0 && (
          <text
            x={960}
            y={600}
            textAnchor="middle"
            fontFamily={SANS_STACK}
            fontSize={FONT_SIZE.brandSub + 8}
            fill={FILM_COLORS.ice}
            opacity={subOpacity}
          >
            {FILM_COPY.brandSub} · 负责长期记忆
          </text>
        )}
      </Canvas>

      {/* 组合标 lockup.svg */}
      {lockOpacity > 0 && (
        <AbsoluteFill style={{ opacity: lockOpacity }}>
          <Img
            src={staticFile('brand/lockup.svg')}
            width={LOCKUP.width}
            height={LOCKUP.height}
            style={{
              position: 'absolute',
              left: LOCKUP.x,
              top: LOCKUP.y - 100,
              width: LOCKUP.width,
              height: LOCKUP.height,
            }}
          />
        </AbsoluteFill>
      )}
    </AbsoluteFill>
  );
};