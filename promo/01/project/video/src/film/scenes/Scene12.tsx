// 镜 12 v2（1770–1949，59–65 秒）：接入链路。
// v2 重做（v1-audit 第 3 条）：依次呈现 AstrBot 私聊、Cyrene Memory 插件、
// Cyrene Mind 核心，一次突出一层；Cyrene Memory 技术名与中文角色分两行，
// 按已加载字体实测留白；镜 12 改为一条消息依次经过三个名称，避免小型架构图。
// 实现：一条消息（粉白星点载体）从左向右依次经过三个名称节点，
// 每个节点两行（技术名 + 中文角色），消息经过时该节点点亮。
// 底部小字「授权私聊试点」。角标「流程示意 · 授权私聊」。

import React from 'react';
import { Canvas } from '../../components/Canvas';
import { FILM_COLORS, FONT_SIZE } from '../layout90';
import { SANS_STACK } from '../fonts90';
import { FILM_COPY } from '../copy90';
import { fade, prog } from '../lib';
import { STAR_PATH } from '../../effects/memoryRippleCore';
import { estimateTextWidth } from '../ui90';

type Node = { name: string; role: string; x: number };

const NODES: Node[] = [
  { name: FILM_COPY.chainAstrBotName, role: FILM_COPY.chainAstrBotRole, x: 380 },
  { name: FILM_COPY.chainPluginName, role: FILM_COPY.chainPluginRole, x: 960 },
  { name: FILM_COPY.chainCoreName, role: FILM_COPY.chainCoreRole, x: 1540 },
];

const NODE_W = 460;
const NODE_H = 200;
const NODE_Y = 420;

export const Scene12: React.FC<{ frame: number; range: readonly [number, number] }> = ({
  frame,
  range,
}) => {
  const f = frame - range[0]; // 0–179
  const inOpacity = fade(f, [0, 16], [150, 168]);

  // 消息依次经过三个节点：20–60 节点1，60–100 节点2，100–140 节点3。
  const pass = [prog(f, [20, 60]), prog(f, [60, 100]), prog(f, [100, 140])];
  // 消息载体位置：从节点1左侧移动到节点3右侧。
  const msgX = 120 + 1680 * prog(f, [16, 144]);
  const pilotOpacity = fade(f, [140, 158], [160, 172]);

  return (
    <Canvas>
      {/* 三个名称节点（两行：技术名 + 中文角色） */}
      {NODES.map((node, i) => {
        const p = pass[i];
        const lit = p > 0.15;
        // 实测字宽留白：节点宽度按技术名估算 + 内边距。
        const nameW = estimateTextWidth(node.name, FONT_SIZE.message);
        const cardW = Math.max(NODE_W, Math.ceil(nameW) + 120);
        return (
          <g key={node.name} opacity={inOpacity}>
            <rect
              x={node.x - cardW / 2}
              y={NODE_Y}
              width={cardW}
              height={NODE_H}
              rx={20}
              fill={lit ? 'rgba(255,185,217,0.12)' : 'rgba(169,205,255,0.06)'}
              stroke={lit ? FILM_COLORS.memory : FILM_COLORS.ice}
              strokeOpacity={0.3 + 0.5 * p}
              strokeWidth={2.5}
            />
            {/* 技术名（第一行） */}
            <text
              x={node.x}
              y={NODE_Y + 84}
              textAnchor="middle"
              fontFamily={SANS_STACK}
              fontSize={FONT_SIZE.message}
              fill={lit ? FILM_COLORS.text : FILM_COLORS.ice}
              opacity={0.55 + 0.45 * p}
            >
              {node.name}
            </text>
            {/* 中文角色（第二行） */}
            <text
              x={node.x}
              y={NODE_Y + 152}
              textAnchor="middle"
              fontFamily={SANS_STACK}
              fontSize={FONT_SIZE.small}
              fill={lit ? FILM_COLORS.memory : FILM_COLORS.ice}
              opacity={0.5 + 0.5 * p}
            >
              {node.role}
            </text>
          </g>
        );
      })}

      {/* 消息载体：一条消息（星点）依次经过三个名称 */}
      {inOpacity > 0 && f >= 16 && f <= 148 && (
        <path
          d={STAR_PATH}
          fill="#FFF9FD"
          opacity={0.9 * inOpacity}
          transform={`translate(${msgX} ${NODE_Y + NODE_H / 2}) scale(0.5)`}
        />
      )}

      {/* 底部小字 */}
      {pilotOpacity > 0 && (
        <text
          x={960}
          y={740}
          textAnchor="middle"
          fontFamily={SANS_STACK}
          fontSize={FONT_SIZE.small}
          fill={FILM_COLORS.ice}
          opacity={pilotOpacity * 0.85}
        >
          {FILM_COPY.pilotTag}
        </text>
      )}
    </Canvas>
  );
};