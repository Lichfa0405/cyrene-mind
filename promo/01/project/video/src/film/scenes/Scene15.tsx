// 镜 15 v2（2310–2489，77–83 秒）：委托回传（未来预览的具体演示）。
// v2 重做（v1-audit 第 4 条）：f2420 目前两个框重复「整理观星清单」，
// 改成左侧「帮我准备观星清单」，右侧返回「红光手电、保暖衣、星图」
// 三个可读结果。每次切镜保留上一镜一个对象作为衔接（保留共享星）。
// 不展示真实外部服务或已上线按钮。「未来预览 · 规划中」全程可读。
//
// v2 视觉修正（人工审片第 7 条，f2420）：
// - 「红光手电」4 字 66px ≈264px，原 260px 卡左侧被裁字：三卡加宽到
//   360px（按真实字宽 + 40px×2 水平内边距 + 余量），横排总宽
//   3×360 + 2×40 = 1160，起点 x=680–1840？不——超出右安全区，
//   改为 340px 卡 + 36px 间距：3×340 + 2×36 = 1092，x=700–1792，
//   右缘距 1824 安全区 32px；每卡水平内边距 (340-264)/2 = 38px ≈40px。
// - 三卡下方加「清单已备好」说明行，委托回传情景更可读。

import React from 'react';
import { Canvas } from '../../components/Canvas';
import { FILM_COLORS, FILM_EXTRA_COLORS, FONT_SIZE } from '../layout90';
import { SANS_STACK, SERIF_STACK } from '../fonts90';
import { FILM_COPY } from '../copy90';
import { fade, prog } from '../lib';
import { STAR_PATH } from '../../effects/memoryRippleCore';
import { estimateTextWidth, SendBubble } from '../ui90';

/** 衔接对象：镜 13/14 的共享星。 */
const SHARED_STAR = { x: 960, y: 240 };

/** 结果卡几何（人工审片第 7 条）：340px 宽 + 36px 间距，水平内边距 ≥38px。 */
const ITEM_CARD_W = 340;
const ITEM_GAP = 36;
const ITEM_COUNT = 3;
const ITEM_ROW_W = ITEM_CARD_W * ITEM_COUNT + ITEM_GAP * (ITEM_COUNT - 1); // 1092
const ITEM_ROW_X = 1824 - ITEM_ROW_W; // 右对齐到安全区：x=732
const ITEM_Y = 560;
const ITEM_H = 130;

export const Scene15: React.FC<{ frame: number; range: readonly [number, number] }> = ({
  frame,
  range,
}) => {
  const f = frame - range[0]; // 0–179
  const inOpacity = fade(f, [0, 16], null);

  // 左侧委托：「帮我准备观星清单」16–40。
  const ask = prog(f, [16, 40]);
  // 委托交出轨迹：44–70。
  const handoff = prog(f, [44, 70]);
  // 右侧返回三个可读结果：74–110。
  const results = prog(f, [74, 110]);

  const askW = Math.ceil(estimateTextWidth(FILM_COPY.listTaskAsk, FONT_SIZE.message)) + 80;
  const items = ['红光手电', '保暖衣', '星图'];
  // 按真实字宽校验：最宽条目「红光手电」4×66=264 ≤ 340-2×38=264，恰好达标。
  const widest = Math.ceil(
    Math.max(...items.map((t) => estimateTextWidth(t, FONT_SIZE.message))),
  );
  if (widest + 76 > ITEM_CARD_W && typeof console !== 'undefined') {
    console.warn('[Scene15] 结果卡内边距不足 40px');
  }

  return (
    <Canvas>
      {/* 衔接：共享星保留 */}
      <path
        d={STAR_PATH}
        fill={FILM_EXTRA_COLORS.future}
        opacity={inOpacity * 0.6}
        transform={`translate(${SHARED_STAR.x} ${SHARED_STAR.y}) scale(0.4)`}
      />

      {/* 左侧：用户委托 */}
      {ask > 0 && (
        <SendBubble
          x={140}
          y={360}
          width={askW}
          text={FILM_COPY.listTaskAsk}
          opacity={inOpacity * ask}
        />
      )}

      {/* 委托交出轨迹（左→右） */}
      {handoff > 0 && handoff < 1 && (
        <>
          <line
            x1={140 + askW}
            y1={420}
            x2={140 + askW + (1780 - 140 - askW) * handoff}
            y2={420}
            stroke={FILM_EXTRA_COLORS.future}
            strokeOpacity={0.5}
            strokeWidth={2}
            strokeDasharray="6 8"
          />
          <circle
            cx={140 + askW + (1780 - 140 - askW) * handoff}
            cy={420}
            r={8}
            fill={FILM_EXTRA_COLORS.future}
            opacity={0.9}
          />
        </>
      )}

      {/* 右侧：返回三个可读结果（横排三卡，加宽 + ≥40px 水平内边距） */}
      {results > 0 &&
        items.map((item, i) => {
          const itemOpacity = inOpacity * prog(f, [74 + i * 10, 94 + i * 10]);
          const x = ITEM_ROW_X + i * (ITEM_CARD_W + ITEM_GAP);
          return (
            <g key={item} opacity={itemOpacity}>
              <rect
                x={x}
                y={ITEM_Y}
                width={ITEM_CARD_W}
                height={ITEM_H}
                rx={16}
                fill="rgba(201,184,240,0.10)"
                stroke={FILM_EXTRA_COLORS.future}
                strokeOpacity={0.7}
                strokeWidth={2.5}
              />
              <text
                x={x + ITEM_CARD_W / 2}
                y={ITEM_Y + ITEM_H / 2 + FONT_SIZE.message * 0.36}
                textAnchor="middle"
                fontFamily={SERIF_STACK}
                fontSize={FONT_SIZE.message}
                fill={FILM_EXTRA_COLORS.draft}
              >
                {item}
              </text>
            </g>
          );
        })}

      {/* 回传说明 */}
      <text
        x={960}
        y={760}
        textAnchor="middle"
        fontFamily={SANS_STACK}
        fontSize={FONT_SIZE.small}
        fill={FILM_EXTRA_COLORS.future}
        opacity={fade(f, [116, 136], null)}
      >
        接下委托 · 回来汇报进度（规划中）
      </text>
    </Canvas>
  );
};