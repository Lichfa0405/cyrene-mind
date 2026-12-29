// CyreneFilm90 v2 · 全片角标系统（宣传口径核查点）。
// 0–8 秒（帧 0–239）左上角常驻「情景演示」；
// 14–65 秒（帧 420–1949）模拟 UI 常驻「流程示意 · 授权私聊」，
//   群聊对照（镜 11）由 Scene11 另标「权限边界示意」；
// 65–83 秒（帧 1950–2489）顶部醒目标注「未来预览 · 规划中」，全程不消失，
//   含转场首尾帧（1950 与 2489 帧都可见）；
// 83 秒后（帧 2490+）只保留品牌与网址，不出现角标。
// 9–14 秒（帧 240–419）为品牌亮相段，无角标。
// 角标在各自区间内恒定显示，不做镜头级淡入淡出，避免口径标签闪断。
// 字号 ≥60px（BRIEF-v2：角标和来源至少 60px；360px 宽输出后约 11px）。
// 字幕区 y=850–1008 只由 FilmCaption 使用；Scene16 行动提示不再进入该区域。

import React from 'react';
import { Canvas } from '../components/Canvas';
import { FILM_COLORS, FILM_EXTRA_COLORS, FONT_SIZE, ZONES } from './layout90';
import { SANS_STACK } from './fonts90';
import { FILM_COPY } from './copy90';
import { LABEL_FUTURE, LABEL_FLOW, LABEL_SCENARIO } from './timeline90';

const inRange = (frame: number, range: readonly [number, number]): boolean =>
  frame >= range[0] && frame <= range[1];

/** 未来段醒目标注：顶部居中药丸，1950–2489 全程常显（含转场首尾帧）。 */
const FutureBadge: React.FC = () => {
  const text = FILM_COPY.futureLabel;
  // 按字符估算宽度：CJK 每字 ≈ fontSize，其余 ≈ 0.55*fontSize；再留足内边距。
  const width = text.length * (FONT_SIZE.corner + 4) + 96;
  return (
    <g>
      <rect
        x={960 - width / 2}
        y={ZONES.headerTop - 24}
        width={width}
        height={76}
        rx={38}
        fill="rgba(201,184,240,0.20)"
        stroke={FILM_EXTRA_COLORS.future}
        strokeWidth={3}
      />
      <text
        x={960}
        y={ZONES.headerTop + 28}
        textAnchor="middle"
        fontFamily={SANS_STACK}
        fontSize={FONT_SIZE.corner}
        fill={FILM_EXTRA_COLORS.future}
      >
        {text}
      </text>
    </g>
  );
};

export const FilmLabels: React.FC<{
  frame: number;
  showCaptions: boolean;
  captionText: string | null;
}> = ({ frame, showCaptions, captionText }) => {
  const scenario = inRange(frame, LABEL_SCENARIO);
  const flow = inRange(frame, LABEL_FLOW);
  const future = inRange(frame, LABEL_FUTURE);

  return (
    <Canvas>
      {scenario && (
        <text
          x={96}
          y={120}
          fontFamily={SANS_STACK}
          fontSize={FONT_SIZE.corner}
          fill={FILM_COLORS.ice}
        >
          {FILM_COPY.scenarioLabel}
        </text>
      )}
      {flow && (
        <text
          x={96}
          y={120}
          fontFamily={SANS_STACK}
          fontSize={FONT_SIZE.corner}
          fill={FILM_COLORS.ice}
        >
          {FILM_COPY.flowLabel}
        </text>
      )}
      {future && <FutureBadge />}
      {showCaptions && captionText !== null && <FilmCaption text={captionText} />}
    </Canvas>
  );
};

/**
 * 底部旁白字幕（review 版专用；clean 版不渲染，避免与 SRT 叠加）。
 * 区域 y=850–1008（BRIEF-v2）；字幕条高度 96，文字 66px。
 * 片尾 83 秒后不烧录（Scene16 提问由画面承载，地址屏无旁白）。
 */
const FilmCaption: React.FC<{ text: string }> = ({ text }) => (
  <g>
    <rect
      x={236}
      y={ZONES.captionTop + 20}
      width={1448}
      height={96}
      rx={16}
      fill="rgba(7,13,34,0.78)"
      stroke="rgba(169,205,255,0.28)"
      strokeWidth={1.5}
    />
    <text
      x={960}
      y={ZONES.captionTop + 20 + 66}
      textAnchor="middle"
      fontFamily={SANS_STACK}
      fontSize={FONT_SIZE.caption}
      fill={FILM_COLORS.text}
    >
      {text}
    </text>
  </g>
);