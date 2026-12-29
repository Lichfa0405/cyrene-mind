// CyreneFilm90 v2 视觉参数（BRIEF-v2 排版规范）。
// 1920×1080 坐标，左右安全边各 96；顶部标识 y=60–176，正文 y=208–804，
// 字幕 y=850–1008；没有字幕不补占位条。
// 字号：正文通常 66–76px，角标和来源至少 60px，字幕约 66px（360px 宽输出后约 11–14px）。
// 配色与种子沿用 assets/brand/tokens.json（品牌配色保留）。

import tokens from '../../../assets/brand/tokens.json';

export const FILM_COLORS = tokens.colors;
export const FILM_SEED = tokens.seed; // 405

/** 安全区（BRIEF-v2：左右各 96px；上下 72px）。 */
export const SAFE = { left: 96, right: 96, top: 72, bottom: 72 } as const;
export const SAFE_W = 1920 - SAFE.left - SAFE.right; // 1728

/** 垂直分区（BRIEF-v2）。 */
export const ZONES = {
  headerTop: 60,
  headerBottom: 176,
  bodyTop: 208,
  bodyBottom: 804,
  captionTop: 850,
  captionBottom: 1008,
} as const;

/**
 * 字号（BRIEF-v2）：
 * - 正文通常 66–76px → body 72、bodyLarge 76、message 66
 * - 角标和来源至少 60px → corner 60、source 60
 * - 字幕约 66px → caption 66
 * - 标题（封面/片尾大字）不受正文区间约束
 */
export const FONT_SIZE = {
  title: 88,
  brand: 84,
  brandSub: 44,
  body: 72,
  bodyLarge: 76,
  message: 66,
  corner: 60,
  source: 60,
  caption: 66,
  url: 64,
  small: 60,
} as const;

/** 未来段用淡紫虚线与半透明草稿；当前能力段用实线与白色正文。 */
export const FILM_EXTRA_COLORS = {
  future: '#C9B8F0',
  futureDim: 'rgba(201,184,240,0.55)',
  draft: 'rgba(248,246,255,0.72)',
  line: 'rgba(169,205,255,0.6)',
  cardBg: 'rgba(10,18,42,0.72)',
  cardStroke: 'rgba(169,205,255,0.45)',
} as const;

/** 样张配色（inbox 01–06 实测）：发送气泡底、深卡底、描边、次级蓝。 */
export const SAMPLE_COLORS = {
  sendBg: '#F4E4F2',
  sendText: '#0A1631',
  replyBg: '#111F3B',
  stroke: '#567095',
  subBlue: '#B9DAFF',
  warmText: '#FAF7FF',
} as const;

export { tokens as FILM_TOKENS };