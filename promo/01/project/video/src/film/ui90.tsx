// CyreneFilm90 v2 通用 UI 组件：模拟聊天窗口、气泡、回复卡、角标、字幕条。
// 全部为虚构演示界面（BRIEF-v2 口径），不出现真实账号、令牌或生产后台。
// 视觉参照样张 01/02（inbox/Cyrene-90s-v2）：
//   发送气泡 = 浅底深字（#F4E4F2 / #0A1631），回复卡 = 深底（#111F3B，描边 #567095）。
// 排版硬规则（BRIEF-v2）：
//   气泡至少 40px 水平、24px 垂直内边距；字体加载完成后测量真实字宽；
//   自动增高、断句或分镜，禁止靠截断、遮罩或无限缩字消除溢出。

import React from 'react';
import { AbsoluteFill } from 'remotion';
import {
  FILM_COLORS,
  FILM_EXTRA_COLORS,
  FONT_SIZE,
  SAMPLE_COLORS,
  SAFE,
  SAFE_W,
  ZONES,
} from './layout90';
import { SANS_STACK, SERIF_STACK } from './fonts90';

/**
 * 按字符数估算文本宽度：
 * - CJK 表意文字（\u4E00–\u9FFF 等）≈ 1em；
 * - CJK 标点/全角符号（「」、。·— 等，\u3000–\u303F、\uFF00–\uFFEF）
 *   在 Noto CJK 中实际前进宽度约 0.5em，按 0.6em 估算（偏保守）；
 * - 其余 ASCII/拉丁 ≈ 0.55em。
 * 真实测量由 measureText 完成；此处用于内边距校验与告警。
 */
export const estimateTextWidth = (text: string, fontSize: number): number => {
  let w = 0;
  for (const ch of text) {
    if (/[\u4E00-\u9FFF\uF900-\uFAFF]/.test(ch)) {
      w += fontSize;
    } else if (/[\u3000-\u303F\uFF00-\uFFEF]/.test(ch)) {
      w += fontSize * 0.6;
    } else {
      w += fontSize * 0.55;
    }
  }
  return w;
};

/**
 * 聊天窗口外壳：圆角深色面板 + 顶部标题栏（样张 01/02 结构）。
 * v2 视觉修正（人工审片第 1 条）：
 * - 标题文字垂直居中于 header（基线 = header 中心 + 字号×0.35），
 *   60px 字号文字占 header 内 y+19 至 y+61，header 分隔线在 y+72，
 *   上边框横线不再穿字；标题水平留白 48px（≥40px）。
 * - titleRight 不再与全局左上角标重复：窗口内右上角只保留场景特有标签
 *   （如「同一授权账号」），由调用方传入。
 */
export const ChatWindow: React.FC<{
  x: number;
  y: number;
  width: number;
  height: number;
  title: string;
  titleRight?: string;
  opacity?: number;
  children?: React.ReactNode;
}> = ({ x, y, width, height, title, titleRight, opacity = 1, children }) => {
  const headerH = 96;
  const titleBaseline = y + headerH / 2 + FONT_SIZE.small * 0.35;
  return (
    <g opacity={opacity}>
      <rect
        x={x}
        y={y}
        width={width}
        height={height}
        rx={28}
        fill={FILM_EXTRA_COLORS.cardBg}
        stroke={FILM_EXTRA_COLORS.cardStroke}
        strokeWidth={2}
      />
      <line
        x1={x}
        y1={y + headerH}
        x2={x + width}
        y2={y + headerH}
        stroke={FILM_EXTRA_COLORS.cardStroke}
        strokeWidth={1.5}
      />
      <text
        x={x + 48}
        y={titleBaseline}
        fontFamily={SANS_STACK}
        fontSize={FONT_SIZE.small}
        fill={FILM_COLORS.ice}
      >
        {title}
      </text>
      {titleRight ? (
        <text
          x={x + width - 48}
          y={titleBaseline}
          textAnchor="end"
          fontFamily={SANS_STACK}
          fontSize={FONT_SIZE.small}
          fill={FILM_COLORS.memory}
        >
          {titleRight}
        </text>
      ) : null}
      {children}
    </g>
  );
};

/**
 * 发送气泡（用户/指令侧）：浅底深字，右对齐。
 * width 由调用方按真实字宽 + 内边距（≥40px 水平）传入；高度自动 = 字号*1.5 + 2*24。
 */
export const SendBubble: React.FC<{
  x: number;
  y: number;
  width: number;
  text: string;
  fontSize?: number;
  opacity?: number;
}> = ({ x, y, width, text, fontSize = FONT_SIZE.message, opacity = 1 }) => {
  const height = fontSize * 1.5 + 48;
  return (
    <g opacity={opacity}>
      <rect x={x} y={y} width={width} height={height} rx={36} fill={SAMPLE_COLORS.sendBg} stroke={SAMPLE_COLORS.stroke} strokeWidth={2} />
      <text
        x={x + width / 2}
        y={y + height / 2 + fontSize * 0.36}
        textAnchor="middle"
        fontFamily={SANS_STACK}
        fontSize={fontSize}
        fill={SAMPLE_COLORS.sendText}
      >
        {text}
      </text>
    </g>
  );
};

/**
 * 对方消息气泡（左侧）：深蓝底浅字。
 */
export const PeerBubble: React.FC<{
  x: number;
  y: number;
  width: number;
  text: string;
  fontSize?: number;
  opacity?: number;
}> = ({ x, y, width, text, fontSize = FONT_SIZE.message, opacity = 1 }) => {
  const height = fontSize * 1.5 + 48;
  return (
    <g opacity={opacity}>
      <rect x={x} y={y} width={width} height={height} rx={36} fill="rgba(169,205,255,0.10)" stroke={FILM_COLORS.ice} strokeOpacity={0.45} strokeWidth={2} />
      <text
        x={x + width / 2}
        y={y + height / 2 + fontSize * 0.36}
        textAnchor="middle"
        fontFamily={SERIF_STACK}
        fontSize={fontSize}
        fill={FILM_COLORS.text}
      >
        {text}
      </text>
    </g>
  );
};

/**
 * 插件回复卡（样张 01/02 的深卡）：多行文本，行距按字号 1.55。
 * lines: [{text, size?, color?}]；高度自动按行数与内边距（≥24px 垂直）计算。
 */
export const ReplyCard: React.FC<{
  x: number;
  y: number;
  width: number;
  lines: { text: string; size?: number; color?: string; font?: 'sans' | 'serif' }[];
  opacity?: number;
  dashed?: boolean;
  /** 行距系数（默认 1.55；多行紧凑卡可用 1.25） */
  lineHeight?: number;
}> = ({ x, y, width, lines, opacity = 1, dashed = false, lineHeight: lhFactor = 1.55 }) => {
  const lineHeight = (l: { size?: number }) => (l.size ?? FONT_SIZE.message) * lhFactor;
  const padY = 32;
  const height = padY * 2 + lines.reduce((acc, l) => acc + lineHeight(l), 0);
  let cursor = y + padY;
  return (
    <g opacity={opacity}>
      <rect
        x={x}
        y={y}
        width={width}
        height={height}
        rx={36}
        fill={SAMPLE_COLORS.replyBg}
        stroke={SAMPLE_COLORS.stroke}
        strokeWidth={2}
        strokeDasharray={dashed ? '12 9' : undefined}
      />
      {lines.map((l, i) => {
        const size = l.size ?? FONT_SIZE.message;
        const baseline = cursor + size * 1.1;
        cursor += lineHeight(l);
        return (
          <text
            key={i}
            x={x + 60}
            y={baseline}
            fontFamily={l.font === 'serif' ? SERIF_STACK : SANS_STACK}
            fontSize={size}
            fill={l.color ?? FILM_COLORS.text}
          >
            {l.text}
          </text>
        );
      })}
    </g>
  );
};

/** 兼容旧接口：状态卡片（虚线=待确认，实线=已确认）。v2 中仅少量场景使用。 */
export const StatusCard: React.FC<{
  x: number;
  y: number;
  width: number;
  height: number;
  text: string;
  status: string;
  confirmed: boolean;
  fontSize?: number;
  opacity?: number;
}> = ({ x, y, width, height, text, status, confirmed, fontSize = FONT_SIZE.message, opacity = 1 }) => (
  <g opacity={opacity}>
    <rect
      x={x}
      y={y}
      width={width}
      height={height}
      rx={18}
      fill={confirmed ? 'rgba(255,185,217,0.10)' : 'rgba(169,205,255,0.06)'}
      stroke={confirmed ? FILM_COLORS.memory : FILM_COLORS.ice}
      strokeWidth={2.5}
      strokeDasharray={confirmed ? undefined : '12 9'}
    />
    <text
      x={x + width / 2}
      y={y + height / 2 - fontSize * 0.28}
      textAnchor="middle"
      fontFamily={SERIF_STACK}
      fontSize={fontSize}
      fill={FILM_COLORS.text}
    >
      {text}
    </text>
    <text
      x={x + width / 2}
      y={y + height / 2 + fontSize * 0.95}
      textAnchor="middle"
      fontFamily={SANS_STACK}
      fontSize={FONT_SIZE.small}
      fill={confirmed ? FILM_COLORS.memory : FILM_COLORS.ice}
    >
      {status}
    </text>
  </g>
);

/** 左上角角标（全片统一位置，≥60px）。 */
export const CornerLabel: React.FC<{ text: string; opacity?: number; color?: string }> = ({
  text,
  opacity = 1,
  color,
}) => (
  <g opacity={opacity}>
    <text
      x={SAFE.left}
      y={SAFE.top + FONT_SIZE.corner}
      fontFamily={SANS_STACK}
      fontSize={FONT_SIZE.corner}
      fill={color ?? FILM_COLORS.ice}
    >
      {text}
    </text>
  </g>
);

/**
 * 底部字幕条（仅 review 版烧录；clean 版不渲染）。
 * 区域：y=850–1008（BRIEF-v2）；没有字幕不补占位条（由调用方控制）。
 */
export const CaptionBar: React.FC<{ text: string; opacity?: number }> = ({ text, opacity = 1 }) => (
  <g opacity={opacity}>
    <rect
      x={SAFE.left + 100}
      y={ZONES.captionTop + 20}
      width={SAFE_W - 200}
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

/** 全屏遮罩（重启熄灯用）。 */
export const Blackout: React.FC<{ opacity: number }> = ({ opacity }) => (
  <AbsoluteFill style={{ backgroundColor: '#000', opacity, pointerEvents: 'none' }} />
);