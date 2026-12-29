// 镜 10 v2（1410–1589，47–53 秒）：来源编号连回登记时的原句，突出一致性。
// v2：不虚构能点击来源直接跳转。上下两卡用一条清晰连线相连，
// 上卡=查询结果（含出处 A17#42），下卡=登记时的原句（同一出处标记）。
// v2 视觉修正（人工审片第 4 条，f1510）：下卡「登记于原消息 · 周一晚（示意）」
// 60px 字宽约 780px，原 800px 卡片左右内边距仅 ~10px；两卡加宽到
// 1120px（x=400–1520），按真实字宽留 ≥40px 水平内边距（实际 ~170px）。
// 角标「流程示意 · 授权私聊」。

import React from 'react';
import { Canvas } from '../../components/Canvas';
import { FILM_COLORS, FONT_SIZE, SAMPLE_COLORS } from '../layout90';
import { SANS_STACK, SERIF_STACK } from '../fonts90';
import { FILM_COPY, DEMO_DATA } from '../copy90';
import { fade, prog } from '../lib';

export const Scene10: React.FC<{ frame: number; range: readonly [number, number] }> = ({
  frame,
  range,
}) => {
  const f = frame - range[0];
  // 镜头轻轻拉远：0–40。
  const zoom = 1 - 0.1 * prog(f, [0, 40]);
  const contentOpacity = fade(f, [0, 16], [150, 168]);
  // 细线连接：44–80。
  const lineGrow = prog(f, [44, 80]);
  // 出处一致性高亮：84–110。
  const consistency = prog(f, [84, 110]);

  // 卡片几何：加宽到 1120px，居中 x=400–1520；内边距按真实字宽 ≥40px。
  const CARD_X = 400;
  const CARD_W = 1120;
  const CARD_CX = CARD_X + CARD_W / 2;

  return (
    <Canvas>
      <g
        opacity={contentOpacity}
        transform={`translate(${960 * (1 - zoom)} ${540 * (1 - zoom)}) scale(${zoom})`}
      >
        {/* 上：查询结果（含出处） */}
        <rect
          x={CARD_X}
          y={240}
          width={CARD_W}
          height={190}
          rx={18}
          fill="rgba(255,185,217,0.10)"
          stroke={FILM_COLORS.memory}
          strokeOpacity={0.6}
          strokeWidth={2}
        />
        <text
          x={CARD_CX}
          y={320}
          textAnchor="middle"
          fontFamily={SERIF_STACK}
          fontSize={FONT_SIZE.message}
          fill={FILM_COLORS.text}
        >
          {FILM_COPY.listLine1}
        </text>
        <text
          x={CARD_CX}
          y={390}
          textAnchor="middle"
          fontFamily={SANS_STACK}
          fontSize={FONT_SIZE.source}
          fill={SAMPLE_COLORS.subBlue}
        >
          {FILM_COPY.listLine2}
        </text>

        {/* 连接细线（清晰连线，不可点击） */}
        {lineGrow > 0 && (
          <line
            x1={CARD_CX}
            y1={430}
            x2={CARD_CX}
            y2={430 + 220 * lineGrow}
            stroke={FILM_COLORS.ice}
            strokeOpacity={0.6}
            strokeWidth={2.5}
            strokeDasharray="6 8"
          />
        )}

        {/* 下：登记时的原句（同一出处） */}
        {lineGrow > 0.6 && (
          <g opacity={prog(f, [64, 88])}>
            <rect
              x={CARD_X}
              y={650}
              width={CARD_W}
              height={190}
              rx={18}
              fill="rgba(169,205,255,0.08)"
              stroke={FILM_COLORS.ice}
              strokeOpacity={0.5}
              strokeWidth={2}
            />
            <text
              x={CARD_CX}
              y={730}
              textAnchor="middle"
              fontFamily={SERIF_STACK}
              fontSize={FONT_SIZE.message}
              fill={FILM_COLORS.text}
            >
              原话：{DEMO_DATA.promiseText}
            </text>
            <text
              x={CARD_CX}
              y={800}
              textAnchor="middle"
              fontFamily={SANS_STACK}
              fontSize={FONT_SIZE.source}
              fill={FILM_COLORS.ice}
            >
              登记于原消息 · 周一晚（示意）
            </text>
          </g>
        )}
      </g>

      {/* 一致性标注 */}
      {consistency > 0 && (
        <text
          x={960}
          y={180}
          textAnchor="middle"
          fontFamily={SANS_STACK}
          fontSize={FONT_SIZE.source}
          fill={FILM_COLORS.memory}
          opacity={consistency * 0.9}
        >
          同一出处 {DEMO_DATA.sourceRef} · 来源示意（不可点击跳转）
        </text>
      )}
    </Canvas>
  );
};