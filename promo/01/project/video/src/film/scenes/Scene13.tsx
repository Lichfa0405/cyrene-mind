// 镜 13 v2（1950–2129，65–71 秒）：双轨预告（未来预览开篇）。
// v2：把「未来预览 · 规划中」持续可读（FilmLabels 药丸 1950–2489 全程），
// 用双轨、因雨改期、委托回传呈现愿景。本镜是双轨起点：
// 沿同一颗星分出两条轨迹——左侧即时对话，右侧后台整理记忆。
// 每次切镜保留上一镜一个对象作为衔接（本镜保留共享星）。
// 未来段视觉：淡紫虚线、半透明草稿。角标「未来预览 · 规划中」。
//
// v2 视觉修正（人工审片第 5 条，f2115）：
// - 左卡加宽到 600px（原 520px 装不下「周五一起看星星」66px 字 ≈594px，
//   溢出叠到「即时对话」）；右卡从 220px 两张小卡改为单卡 600px，
//   「周五 · 看星星」不再压线出框。两卡按真实字宽 + ≥40px 内边距。
// - 65–83 秒的具体情景更可读：共享星 → 左「即时对话」气泡链
//   （用户「周五，一起看星星。」→ 昔涟「好，周五见。」）、
//   右「后台整理」草稿卡（登记 / 整理 / 待核对 三个状态点），
//   不再只剩两条分叉虚线。

import React from 'react';
import { Canvas } from '../../components/Canvas';
import { FILM_COLORS, FILM_EXTRA_COLORS, FONT_SIZE } from '../layout90';
import { SANS_STACK, SERIF_STACK } from '../fonts90';
import { FILM_COPY } from '../copy90';
import { fade, prog } from '../lib';
import { STAR_PATH } from '../../effects/memoryRippleCore';
import { estimateTextWidth } from '../ui90';

/** 共享星的位置（两条轨迹的分叉点；镜 14/15 保留此对象衔接）。 */
const SHARED_STAR = { x: 960, y: 260 };

/** 卡片几何（人工审片第 5 条）：左右各一张 640px 宽卡。 */
const CARD_W = 640;
const LEFT_X = 180; // 180–820
const RIGHT_X = 1100; // 1100–1740
const CARD_TOP = 470;

export const Scene13: React.FC<{ frame: number; range: readonly [number, number] }> = ({
  frame,
  range,
}) => {
  const f = frame - range[0]; // 0–179
  const inOpacity = fade(f, [0, 16], [160, 176]);
  // 两条轨迹生长：0–60（转场首帧即开始，保证 1950 帧有内容）。
  const grow = prog(f, [0, 60]);
  // 左轨（即时对话）与右轨（后台整理）上的运动点。
  const drift = (f / 60) % 1;

  const leftEnd = { x: LEFT_X + CARD_W / 2, y: CARD_TOP };
  const rightEnd = { x: RIGHT_X + CARD_W / 2, y: CARD_TOP };
  const lerpPt = (a: { x: number; y: number }, b: { x: number; y: number }, t: number) => ({
    x: a.x + (b.x - a.x) * t,
    y: a.y + (b.y - a.y) * t,
  });
  const leftDot = lerpPt(SHARED_STAR, leftEnd, grow * (0.3 + 0.7 * drift));
  const rightDot = lerpPt(SHARED_STAR, rightEnd, grow * (0.3 + 0.7 * (1 - drift)));

  // 左侧即时对话（具体示例）：80–120。
  const chatOpacity = fade(f, [80, 110], [160, 176]);
  // 左侧对话链两行（用户 / 昔涟）：依次可读。
  const userLine = prog(f, [84, 100]);
  const herLine = prog(f, [96, 112]);
  // 右侧后台整理（草稿卡 + 三个状态点）：100–140。
  const cardsOpacity = fade(f, [100, 130], [160, 176]);
  const sortSteps = [prog(f, [104, 116]), prog(f, [116, 128]), prog(f, [128, 140])];

  // 按真实字宽校验卡片宽度（人工审片第 5 条：≥40px 内边距）。
  // 左侧对话行 54px（草稿态），右侧状态点 60px；640px 卡 + 48px 边距可容纳。
  const leftLine1W = Math.ceil(estimateTextWidth(`用户：${FILM_COPY.promisePlain}`, 54));
  const leftLine2W = Math.ceil(estimateTextWidth('昔涟：好，周五见。', 54));
  const rightStepW = Math.ceil(estimateTextWidth('登记：周五看星星', FONT_SIZE.source));
  const cardFits =
    leftLine1W + 80 <= CARD_W &&
    leftLine2W + 80 <= CARD_W &&
    rightStepW + 80 <= CARD_W - 88;
  // 开发期自检：宽度不足时控制台告警（不影响渲染）。
  if (!cardFits && typeof console !== 'undefined') {
    console.warn('[Scene13] 卡片宽度不足 40px 内边距');
  }

  return (
    <Canvas>
      {/* 两条共享同一颗星的轨迹（淡紫虚线） */}
      {grow > 0 && (
        <>
          <path
            d={`M ${SHARED_STAR.x} ${SHARED_STAR.y} Q ${(SHARED_STAR.x + leftEnd.x) / 2} ${(SHARED_STAR.y + leftEnd.y) / 2 - 60} ${SHARED_STAR.x + (leftEnd.x - SHARED_STAR.x) * grow} ${SHARED_STAR.y + (leftEnd.y - SHARED_STAR.y) * grow}`}
            fill="none"
            stroke={FILM_EXTRA_COLORS.future}
            strokeOpacity={0.55}
            strokeWidth={2.5}
            strokeDasharray="10 8"
          />
          <path
            d={`M ${SHARED_STAR.x} ${SHARED_STAR.y} Q ${(SHARED_STAR.x + rightEnd.x) / 2} ${(SHARED_STAR.y + rightEnd.y) / 2 - 60} ${SHARED_STAR.x + (rightEnd.x - SHARED_STAR.x) * grow} ${SHARED_STAR.y + (rightEnd.y - SHARED_STAR.y) * grow}`}
            fill="none"
            stroke={FILM_EXTRA_COLORS.future}
            strokeOpacity={0.55}
            strokeWidth={2.5}
            strokeDasharray="10 8"
          />
        </>
      )}

      {/* 共享的星（镜 14/15 保留衔接） */}
      <path
        d={STAR_PATH}
        fill={FILM_EXTRA_COLORS.future}
        opacity={inOpacity * 0.9}
        transform={`translate(${SHARED_STAR.x} ${SHARED_STAR.y}) scale(0.5)`}
      />

      {/* 轨迹上的运动点 */}
      {grow > 0.2 && (
        <>
          <circle cx={leftDot.x} cy={leftDot.y} r={7} fill={FILM_COLORS.memory} opacity={0.8} />
          <circle cx={rightDot.x} cy={rightDot.y} r={7} fill={FILM_EXTRA_COLORS.future} opacity={0.8} />
        </>
      )}

      {/* 左侧：即时对话（具体示例，600px 卡 + 真实字宽内边距） */}
      {chatOpacity > 0 && (
        <g opacity={chatOpacity}>
          <rect
            x={LEFT_X}
            y={CARD_TOP}
            width={CARD_W}
            height={220}
            rx={16}
            fill="rgba(201,184,240,0.08)"
            stroke={FILM_EXTRA_COLORS.future}
            strokeOpacity={0.5}
            strokeWidth={2}
          />
          <text
            x={LEFT_X + CARD_W / 2}
            y={CARD_TOP + 44}
            textAnchor="middle"
            fontFamily={SANS_STACK}
            fontSize={FONT_SIZE.small}
            fill={FILM_COLORS.text}
          >
            即时对话
          </text>
          {userLine > 0 && (
            <text
              x={LEFT_X + 48}
              y={CARD_TOP + 112}
              fontFamily={SERIF_STACK}
              fontSize={54}
              fill={FILM_EXTRA_COLORS.draft}
              opacity={userLine}
            >
              用户：{FILM_COPY.promisePlain}
            </text>
          )}
          {herLine > 0 && (
            <text
              x={LEFT_X + 48}
              y={CARD_TOP + 184}
              fontFamily={SERIF_STACK}
              fontSize={54}
              fill={FILM_EXTRA_COLORS.draft}
              opacity={herLine}
            >
              昔涟：好，周五见。
            </text>
          )}
        </g>
      )}

      {/* 右侧：后台整理（草稿卡 + 三个状态点，具体情景可读） */}
      {cardsOpacity > 0 && (
        <g opacity={cardsOpacity}>
          <rect
            x={RIGHT_X}
            y={CARD_TOP}
            width={CARD_W}
            height={220}
            rx={16}
            fill="rgba(201,184,240,0.08)"
            stroke={FILM_EXTRA_COLORS.future}
            strokeOpacity={0.6}
            strokeWidth={2}
            strokeDasharray="10 8"
          />
          <text
            x={RIGHT_X + CARD_W / 2}
            y={CARD_TOP + 44}
            textAnchor="middle"
            fontFamily={SANS_STACK}
            fontSize={FONT_SIZE.small}
            fill={FILM_EXTRA_COLORS.future}
          >
            后台整理记忆
          </text>
          {['登记：周五看星星', '整理：观星清单', '核对：待你确认'].map((step, i) => (
            <g key={step} opacity={sortSteps[i]}>
              <circle
                cx={RIGHT_X + 60}
                cy={CARD_TOP + 96 + i * 52}
                r={7}
                fill={FILM_EXTRA_COLORS.future}
              />
              <text
                x={RIGHT_X + 88}
                y={CARD_TOP + 108 + i * 52}
                fontFamily={SERIF_STACK}
                fontSize={FONT_SIZE.source}
                fill={FILM_EXTRA_COLORS.draft}
              >
                {step}
              </text>
            </g>
          ))}
        </g>
      )}

      {/* 底部一句（具体情景收束） */}
      <text
        x={960}
        y={790}
        textAnchor="middle"
        fontFamily={SANS_STACK}
        fontSize={FONT_SIZE.small}
        fill={FILM_EXTRA_COLORS.future}
        opacity={fade(f, [140, 156], [160, 176])}
      >
        一边聊天，一边整理。
      </text>
    </Canvas>
  );
};
