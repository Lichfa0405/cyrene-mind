// 镜 14 v2（2130–2309，71–77 秒）：因雨改期（未来预览的具体演示）。
// v2 重做（v1-audit 第 4 条）：用户说「周五有雨，改周六吧」，
// 左侧回复「好，我先记下这个提议」，右侧同时保留周五原约定和周六待确认。
// 改到周六的提议停在待确认，不改变已验证段落的周五约定。
// 每次切镜保留上一镜一个对象作为衔接（保留镜 13 的共享星）。
// 「未来预览 · 规划中」全程可读（FilmLabels）。淡紫虚线、半透明草稿。
//
// v2 视觉修正（人工审片第 6 条，f2219）：
// - 左侧气泡改用 SendBubble 同款自动宽度（真实字宽 + 40px×2 内边距）：
//   「好，我先记下这个提议。」11 字 66px ≈726px，原 640px 卡溢出气泡；
//   现按 806px 宽绘制，绝不溢出。
// - 右侧同时保留两张卡：「周五 · 原约定」（实线，已确认口径）与
//   「周六 · 待确认」（虚线，提议停在这里），按 audit 要求同屏可见；
//   「原约定保留，不覆盖」改为卡内第二行，不再压住卡片标题。
// - 卡宽 400px 装不下 66px 六字（≈396px + 内边距）：状态标题行降到
//   60px 并按真实字宽 + 80px 内边距定宽。

import React from 'react';
import { Canvas } from '../../components/Canvas';
import { FILM_COLORS, FILM_EXTRA_COLORS, FONT_SIZE } from '../layout90';
import { SANS_STACK, SERIF_STACK } from '../fonts90';
import { FILM_COPY } from '../copy90';
import { fade, prog } from '../lib';
import { STAR_PATH } from '../../effects/memoryRippleCore';
import { estimateTextWidth, SendBubble } from '../ui90';

/** 衔接对象：镜 13 的共享星（位置一致）。 */
const SHARED_STAR = { x: 960, y: 280 };

export const Scene14: React.FC<{ frame: number; range: readonly [number, number] }> = ({
  frame,
  range,
}) => {
  const f = frame - range[0]; // 0–179
  const inOpacity = fade(f, [0, 16], [160, 176]);

  // 用户补充「周五有雨，改周六吧」：16–40。
  const userMsg = prog(f, [16, 40]);
  // 左侧回复「好，我先记下这个提议」：44–68。
  const reply = prog(f, [44, 68]);
  // 右侧：周五原约定保留 + 周六待确认：60–96。
  // 人工审片第 6 条：f2219（本地帧 89）两卡必须同屏可见——
  // 周五原约定 60–78 完成，周六待确认 76–90 完成，f2219 时两卡都在。
  const fridayKeep = prog(f, [60, 78]);
  const saturdayPending = prog(f, [76, 90]);

  // 气泡宽度：真实字宽 + 40px×2 内边距（人工审片第 6 条：绝不溢出）。
  const userW = Math.ceil(estimateTextWidth(FILM_COPY.futureUserLine, FONT_SIZE.message)) + 80;
  const replyW = Math.ceil(estimateTextWidth(FILM_COPY.futureReply, FONT_SIZE.message)) + 80;

  // 右侧双卡几何：状态标题 60px + 说明行 48px。
  // 人工审片第 6 条：周五原约定与周六待确认必须同屏可见。
  // 并排放不下（两卡各 ~420px + 间距 > 右半区 920px），改为右半区
  // 纵向堆叠：周五原约定（上，实线）/ 周六待确认（下，虚线）。
  const CARD_H = 150;
  const FRI_Y = 380;
  const SAT_Y = FRI_Y + CARD_H + 36; // 566
  const friTitle = FILM_COPY.oldPromise; // 「周五 · 原约定」
  const satTitle = FILM_COPY.newPromisePending; // 「周六 · 待确认」
  const friW = Math.ceil(estimateTextWidth(friTitle, FONT_SIZE.source)) + 80;
  const satW = Math.ceil(estimateTextWidth(satTitle, FONT_SIZE.source)) + 80;
  const cardX = 1000;
  const rightFits = cardX + Math.max(friW, satW) <= 1824 && SAT_Y + CARD_H <= 804;
  if (!rightFits && typeof console !== 'undefined') {
    console.warn('[Scene14] 右侧双卡超出安全区');
  }

  return (
    <Canvas>
      {/* 衔接：共享星保留 */}
      <path
        d={STAR_PATH}
        fill={FILM_EXTRA_COLORS.future}
        opacity={inOpacity * 0.7}
        transform={`translate(${SHARED_STAR.x} ${SHARED_STAR.y}) scale(0.4)`}
      />

      {/* 用户补充（右侧发送，自动宽度） */}
      {userMsg > 0 && (
        <SendBubble
          x={1820 - userW}
          y={200}
          width={userW}
          text={FILM_COPY.futureUserLine}
          opacity={inOpacity * userMsg}
        />
      )}

      {/* 左侧回复：好，我先记下这个提议（自动宽度气泡，不溢出） */}
      {reply > 0 && (
        <g opacity={inOpacity * reply}>
          <rect
            x={140}
            y={380}
            width={replyW}
            height={FONT_SIZE.message * 1.5 + 48}
            rx={36}
            fill="rgba(169,205,255,0.10)"
            stroke={FILM_COLORS.ice}
            strokeOpacity={0.45}
            strokeWidth={2}
          />
          <text
            x={140 + replyW / 2}
            y={380 + (FONT_SIZE.message * 1.5 + 48) / 2 + FONT_SIZE.message * 0.36}
            textAnchor="middle"
            fontFamily={SERIF_STACK}
            fontSize={FONT_SIZE.message}
            fill={FILM_COLORS.text}
          >
            {FILM_COPY.futureReply}
          </text>
        </g>
      )}

      {/* 右侧：周五原约定保留（实线卡，不覆盖；上卡） */}
      {fridayKeep > 0 && (
        <g opacity={inOpacity * fridayKeep}>
          <rect
            x={cardX}
            y={FRI_Y}
            width={friW}
            height={CARD_H}
            rx={16}
            fill="rgba(255,185,217,0.10)"
            stroke={FILM_COLORS.memory}
            strokeOpacity={0.6}
            strokeWidth={2}
          />
          <text
            x={cardX + friW / 2}
            y={FRI_Y + 62}
            textAnchor="middle"
            fontFamily={SERIF_STACK}
            fontSize={FONT_SIZE.source}
            fill={FILM_COLORS.text}
          >
            {friTitle}
          </text>
          <text
            x={cardX + friW / 2}
            y={FRI_Y + 118}
            textAnchor="middle"
            fontFamily={SANS_STACK}
            fontSize={48}
            fill={FILM_COLORS.memory}
          >
            原约定保留，不覆盖
          </text>
        </g>
      )}

      {/* 右侧：周六待确认（虚线卡，提议停在这里；与周五同屏可见，下卡） */}
      {saturdayPending > 0 && (
        <g opacity={inOpacity * saturdayPending}>
          <rect
            x={cardX}
            y={SAT_Y}
            width={satW}
            height={CARD_H}
            rx={16}
            fill="rgba(201,184,240,0.10)"
            stroke={FILM_EXTRA_COLORS.future}
            strokeOpacity={0.7}
            strokeWidth={2.5}
            strokeDasharray="12 9"
          />
          <text
            x={cardX + satW / 2}
            y={SAT_Y + 62}
            textAnchor="middle"
            fontFamily={SERIF_STACK}
            fontSize={FONT_SIZE.source}
            fill={FILM_EXTRA_COLORS.draft}
          >
            {satTitle}
          </text>
          <text
            x={cardX + satW / 2}
            y={SAT_Y + 118}
            textAnchor="middle"
            fontFamily={SANS_STACK}
            fontSize={48}
            fill={FILM_EXTRA_COLORS.future}
          >
            提议待确认
          </text>
        </g>
      )}

      {/* 底部说明：规划中，不改变已验证段落 */}
      <text
        x={960}
        y={780}
        textAnchor="middle"
        fontFamily={SANS_STACK}
        fontSize={FONT_SIZE.small}
        fill={FILM_EXTRA_COLORS.future}
        opacity={fade(f, [120, 140], [160, 176])}
      >
        改期提议停在待确认 · 周五约定不变（规划中）
      </text>
    </Canvas>
  );
};
