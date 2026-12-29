// 镜 01 v2（0–119，0–4 秒）：先显示对方「那就说好了？」和用户「周五，一起看星星。」；
// 切到新会话只停顿半秒。角标「情景演示」由 FilmLabels 负责。
// 视觉语言：情感化聊天特写（四种画面形态之 1）。
// 时间轴（本地帧 0–119）：
//   6–30  对方消息「那就说好了？」淡入
//   34–58 用户消息「周五，一起看星星。」淡入（右侧发送气泡）
//   58–76 停顿半秒+（两条消息同屏可读）
//   76–96 切负片：白闪→新会话空白窗口（只停顿半秒的节奏）
//   96–119 新会话窗口 + 问句「换个窗口，她还记得吗？」浮现

import React from 'react';
import { Canvas } from '../../components/Canvas';
import { FILM_COLORS, FONT_SIZE } from '../layout90';
import { SANS_STACK, SERIF_STACK } from '../fonts90';
import { FILM_COPY } from '../copy90';
import { fade, linear, prog } from '../lib';
import { PeerBubble, SendBubble, estimateTextWidth } from '../ui90';

export const Scene01: React.FC<{ frame: number; range: readonly [number, number] }> = ({
  frame,
  range,
}) => {
  const f = frame - range[0];

  const herOpacity = fade(f, [6, 22], [70, 80]);
  const userOpacity = fade(f, [34, 50], [70, 80]);
  // 切负片：76–84 白闪峰值，随后新会话窗口展开。
  const flash = f >= 76 && f <= 88 ? 1 - Math.abs(f - 82) / 6 : 0;
  const winGrow = prog(f, [80, 96]);
  const winOpacity = f >= 80 ? 1 : 0;
  const qOpacity = fade(f, [96, 112], null);

  const herW = Math.ceil(estimateTextWidth(FILM_COPY.herLine, FONT_SIZE.message)) + 80;
  const userW = Math.ceil(estimateTextWidth(FILM_COPY.userLine, FONT_SIZE.message)) + 80;

  return (
    <Canvas>
      {/* 对话特写（约定当晚） */}
      {herOpacity > 0 && (
        <PeerBubble x={280} y={380} width={herW} text={FILM_COPY.herLine} opacity={herOpacity} />
      )}
      {userOpacity > 0 && (
        <SendBubble
          x={1640 - userW}
          y={540}
          width={userW}
          text={FILM_COPY.userLine}
          opacity={userOpacity}
        />
      )}

      {/* 白闪切负片 */}
      {flash > 0 && (
        <rect x={0} y={0} width={1920} height={1080} fill="#F8F6FF" opacity={flash * 0.85} />
      )}

      {/* 新会话空白窗口（只停顿半秒） */}
      {winOpacity > 0 && winGrow > 0 && (
        <g opacity={winOpacity}>
          <rect
            x={960 - 760 * winGrow}
            y={540 - 300 * winGrow}
            width={1520 * winGrow}
            height={600 * winGrow}
            rx={28}
            fill="rgba(10,18,42,0.72)"
            stroke="rgba(169,205,255,0.45)"
            strokeWidth={2}
          />
          {winGrow > 0.9 && (
            <text
              x={960}
              y={560}
              textAnchor="middle"
              fontFamily={SANS_STACK}
              fontSize={FONT_SIZE.small}
              fill="rgba(169,205,255,0.5)"
              opacity={linear(f, [94, 100])}
            >
              {FILM_COPY.newSession} · {FILM_COPY.emptyHint}
            </text>
          )}
        </g>
      )}

      {/* 问句浮现 */}
      {qOpacity > 0 && (
        <text
          x={960}
          y={760}
          textAnchor="middle"
          fontFamily={SERIF_STACK}
          fontSize={FONT_SIZE.bodyLarge}
          fill={FILM_COLORS.text}
          opacity={qOpacity}
        >
          {FILM_COPY.question}
        </text>
      )}
    </Canvas>
  );
};