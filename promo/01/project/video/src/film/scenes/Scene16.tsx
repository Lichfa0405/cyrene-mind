// 镜 16 v2（2490–2699）：两屏片尾（BRIEF-v2 / Cyrene-90s-v2 / v1-audit 第 5、6 条）。
//
// 屏 A（f2490–2609，83–87 秒）：只显示组合标星标 + 两行问题
//   「如果是你， / 最想让她记住哪一句话？」
//   f2594 必须没有网址、底部字幕和第二层问题。
//   提问由主画面承载（carriedByScreen），审片版不烧录同句旁白字幕。
// 屏 B（f2610–2699，87–90 秒）：只留组合标、github.com/Lichfa0405/cyrene-mind
//   和「查看代码 · 参与讨论」。两屏直接切换，文字不交叠。
//   f2640–2699（末两秒）完全静止，禁止淡到黑屏。
//
// v1 缺陷修复：
// - 删除全局水纹触发（CyreneFilm90.tsx RIPPLE_SHOTS 不再含 16），只保留本组件
//   自绘的一套收圈动画，且收圈中心对齐组合标实际星芯（LOCKUP_STAR 581,493）。
// - f2699 不再有水面星点与波圈：所有自绘元素在 f2639 前结束，末段完全静止。
// - Scene16 行动提示（查看代码 · 参与讨论）只在屏 B 的 y=824 附近，
//   不再与字幕条 y=924–1000 重叠（屏 B 根本不烧字幕）。

import React from 'react';
import { AbsoluteFill, Img, staticFile } from 'remotion';
import { Canvas } from '../../components/Canvas';
import { FILM_COLORS, FONT_SIZE, SAMPLE_COLORS } from '../layout90';
import { LOCKUP } from '../../layout';
import { SANS_STACK, SERIF_STACK } from '../fonts90';
import { FILM_COPY } from '../copy90';
import { fade, prog } from '../lib';
import { STAR_PATH } from '../../effects/memoryRippleCore';

/** 组合标实际星芯（memoryRippleCore LOCKUP_STAR，与 lockup.svg 星位一致）。 */
const LOCKUP_STAR = { x: 581, y: 493 } as const;

export const Scene16: React.FC<{ frame: number; range: readonly [number, number] }> = ({
  frame,
  range,
}) => {
  const f = frame - range[0]; // 0–209
  // 屏 A：0–119（f2490–2609）；屏 B：120–209（f2610–2699）。直接切换。
  const screenA = f < 120;
  const screenB = f >= 120;

  // ---- 屏 A 元素 ----
  // 星标（组合标）淡入：0–20，保持到屏 A 结束（f2609 仍可见，直接切屏 B）。
  const markAOpacity = fade(f, [0, 20], null);
  // 两行问题：第一行 8–28，第二行 20–44；保持到屏 A 结束。
  const line1Opacity = fade(f, [8, 28], null);
  const line2Opacity = fade(f, [20, 44], null);
  // 自绘收圈动画（唯一一套水纹）：24–96，中心对齐组合标星芯。
  const ripple = prog(f, [24, 96]);

  // ---- 屏 B 元素 ----
  // 两屏直接切换：屏 B 元素在 f=120（f2610）立即可见，不淡入。
  // f150（f2640）起完全静止。
  const lockB = 1;
  const urlB = 1;

  // 收圈中心 = 组合标星芯（对齐实际星位）。
  const cx = LOCKUP_STAR.x;
  const cy = LOCKUP_STAR.y;
  const ringR = 220 * (1 - ripple) + 40;

  return (
    <AbsoluteFill>
      {/* ---- 屏 A：星标 + 两行问题 ---- */}
      {screenA && (
        <AbsoluteFill style={{ opacity: markAOpacity }}>
          {/* 组合标星标（mark.svg 的星芯部分，按原路径绘制） */}
          <Canvas>
            <g transform={`translate(${cx - 81} ${cy - 63})`}>
              <path
                d={STAR_PATH}
                fill={FILM_COLORS.memory}
                opacity={0.95}
                transform="translate(81 63) scale(1.6)"
              />
            </g>
            {/* 自绘收圈（唯一一套，中心=星芯） */}
            {ripple > 0 && ripple < 1 && (
              <>
                <ellipse
                  cx={cx}
                  cy={cy}
                  rx={ringR}
                  ry={ringR * 0.35}
                  fill="none"
                  stroke={FILM_COLORS.ice}
                  strokeOpacity={0.5 * (1 - ripple)}
                  strokeWidth={2.5}
                />
                <ellipse
                  cx={cx}
                  cy={cy}
                  rx={ringR * 0.6}
                  ry={ringR * 0.6 * 0.35}
                  fill="none"
                  stroke={FILM_COLORS.memory}
                  strokeOpacity={0.6 * (1 - ripple)}
                  strokeWidth={3}
                />
              </>
            )}
          </Canvas>
        </AbsoluteFill>
      )}
      {screenA && (
        <Canvas>
          <text
            x={960}
            y={530}
            textAnchor="middle"
            fontFamily={SERIF_STACK}
            fontSize={113}
            fill={SAMPLE_COLORS.warmText}
            opacity={line1Opacity}
          >
            {FILM_COPY.closingLine1}
          </text>
          <text
            x={960}
            y={705}
            textAnchor="middle"
            fontFamily={SERIF_STACK}
            fontSize={113}
            fill={FILM_COLORS.memory}
            opacity={line2Opacity}
          >
            {FILM_COPY.closingLine2}
          </text>
        </Canvas>
      )}

      {/* ---- 屏 B：组合标 + 网址 + CTA ---- */}
      {screenB && (
        <>
          <AbsoluteFill style={{ opacity: lockB }}>
            <Img
              src={staticFile('brand/lockup.svg')}
              width={LOCKUP.width}
              height={LOCKUP.height}
              style={{
                position: 'absolute',
                left: 500,
                top: 350,
                width: LOCKUP.width,
                height: LOCKUP.height,
              }}
            />
          </AbsoluteFill>
          <Canvas>
            <g opacity={urlB}>
              <text
                x={960}
                y={652}
                textAnchor="middle"
                fontFamily={SANS_STACK}
                fontSize={FONT_SIZE.url}
                fill={SAMPLE_COLORS.warmText}
              >
                {FILM_COPY.repo}
              </text>
              <text
                x={960}
                y={824}
                textAnchor="middle"
                fontFamily={SERIF_STACK}
                fontSize={64}
                fill={SAMPLE_COLORS.subBlue}
              >
                {FILM_COPY.cta}
              </text>
            </g>
          </Canvas>
        </>
      )}
    </AbsoluteFill>
  );
};