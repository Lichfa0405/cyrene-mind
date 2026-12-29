// 镜 04 v2（420–599，14–20 秒）：把「有空去看星星吧」和「周五，一起看星星。」并排。
// 前者自然退到后景，后者由人的点击选中。不能表现成系统自行判断。
// v2 叙事：介绍 Cyrene Mind 负责长期记忆 → 回到约定当晚，用户主动登记这句话。
// 本镜是「人选」到「登记」的桥：人选定后，下一镜（镜 5）用户主动发送登记指令。
// 角标「流程示意 · 授权私聊」。

import React from 'react';
import { Canvas } from '../../components/Canvas';
import { FILM_COLORS, FONT_SIZE } from '../layout90';
import { SANS_STACK, SERIF_STACK } from '../fonts90';
import { FILM_COPY } from '../copy90';
import { fade, prog } from '../lib';
import { estimateTextWidth, PeerBubble, SendBubble } from '../ui90';

export const Scene04: React.FC<{ frame: number; range: readonly [number, number] }> = ({
  frame,
  range,
}) => {
  const f = frame - range[0];
  const inOpacity = fade(f, [0, 20], [150, 174]);
  // 点击选中（人的手势）：70–90，右侧卡高亮，左侧退后景。
  const select = prog(f, [70, 90]);
  // 光标移到右侧卡：40–70。
  const cursorMove = prog(f, [40, 70]);
  const cursorX = 500 + 700 * cursorMove;
  const cursorY = 640 - 40 * cursorMove;
  const cursorOpacity = fade(f, [30, 44], [150, 174]);

  const leftScale = 1 - 0.12 * select;
  const leftOpacity = inOpacity * (1 - 0.55 * select);
  const rightGlow = select;

  const autoW = Math.ceil(estimateTextWidth(FILM_COPY.candidateAuto, FONT_SIZE.message)) + 80;
  const humanW = Math.ceil(estimateTextWidth(FILM_COPY.candidateHuman, FONT_SIZE.message)) + 80;

  return (
    <Canvas>
      {/* 左侧：自然候选，退到后景 */}
      <g
        opacity={leftOpacity}
        transform={`translate(${560 * (1 - leftScale)} ${620 * (1 - leftScale)}) scale(${leftScale})`}
      >
        <PeerBubble x={220} y={520} width={autoW} text={FILM_COPY.candidateAuto} />
      </g>

      {/* 右侧：人选中的那句 */}
      <g opacity={inOpacity}>
        <SendBubble x={1700 - humanW} y={520} width={humanW} text={FILM_COPY.candidateHuman} />
        {rightGlow > 0 && (
          <rect
            x={1700 - humanW}
            y={520}
            width={humanW}
            height={FONT_SIZE.message * 1.5 + 48}
            rx={36}
            fill="none"
            stroke={FILM_COLORS.memory}
            strokeWidth={3}
            opacity={rightGlow}
          />
        )}
      </g>

      {/* 手型光标（点击选中） */}
      {cursorOpacity > 0 && (
        <g opacity={cursorOpacity} transform={`translate(${cursorX} ${cursorY})`}>
          <circle r={16} fill="none" stroke={FILM_COLORS.text} strokeWidth={3} />
          <circle r={5} fill={FILM_COLORS.text} />
        </g>
      )}

      {/* 说明：由人选中，系统不自行判断；用户主动登记 */}
      <text
        x={960}
        y={800}
        textAnchor="middle"
        fontFamily={SANS_STACK}
        fontSize={FONT_SIZE.small}
        fill={FILM_COLORS.ice}
        opacity={fade(f, [96, 116], [156, 174])}
      >
        {FILM_COPY.selectHint} · 用户主动登记
      </text>
    </Canvas>
  );
};