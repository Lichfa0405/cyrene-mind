// 镜 08 v2（1050–1139，35–38 秒）：重启用短转场，明确同一授权账号、新会话。
// v2：重启过程用短转场（不再长熄灯），90 帧内完成：
//   0–30 「服务重启中…」+ 进度点
//   30–54 「服务已重启」
//   54–90 新会话空白窗口展开，顶部标「同一授权账号」，不残留旧聊天气泡。
// 角标「流程示意 · 授权私聊」。

import React from 'react';
import { Canvas } from '../../components/Canvas';
import { FILM_COLORS, FONT_SIZE } from '../layout90';
import { SANS_STACK } from '../fonts90';
import { FILM_COPY } from '../copy90';
import { fade, prog } from '../lib';
import { ChatWindow } from '../ui90';

export const Scene08: React.FC<{ frame: number; range: readonly [number, number] }> = ({
  frame,
  range,
}) => {
  const f = frame - range[0]; // 0–89
  const restartDone = prog(f, [30, 54]);
  const restartOpacity = fade(f, [0, 14], [48, 60]);
  // 新会话窗口：54–78 展开。
  const winOpacity = fade(f, [54, 78], null);

  return (
    <Canvas>
      {/* 重启状态（短） */}
      {restartOpacity > 0 && (
        <g opacity={restartOpacity}>
          <text
            x={960}
            y={500}
            textAnchor="middle"
            fontFamily={SANS_STACK}
            fontSize={FONT_SIZE.body}
            fill={restartDone > 0.5 ? FILM_COLORS.memory : FILM_COLORS.ice}
          >
            {restartDone > 0.5 ? FILM_COPY.restartDone : FILM_COPY.restart}
          </text>
          {[0, 1, 2].map((i) => (
            <circle
              key={i}
              cx={900 + i * 60}
              cy={580}
              r={10}
              fill={FILM_COLORS.ice}
              opacity={0.3 + 0.7 * ((Math.floor(f / 6) + i) % 3 === 0 ? 1 : 0.25)}
            />
          ))}
        </g>
      )}

      {/* 新会话窗口：完全空白，同一授权账号 */}
      {winOpacity > 0 && (
        <ChatWindow
          x={380}
          y={220}
          width={1160}
          height={600}
          title={FILM_COPY.newSession}
          titleRight={FILM_COPY.sameAccount}
          opacity={winOpacity}
        >
          <text
            x={960}
            y={520}
            textAnchor="middle"
            fontFamily={SANS_STACK}
            fontSize={FONT_SIZE.small}
            fill="rgba(169,205,255,0.5)"
          >
            {FILM_COPY.emptyHint}
          </text>
        </ChatWindow>
      )}
    </Canvas>
  );
};