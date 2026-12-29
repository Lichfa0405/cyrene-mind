// 视觉参数单一来源：assets/brand/tokens.json（设计画布坐标，等比缩放）。
// 文案见 copy.ts；字体栈见 fonts.ts。
import tokens from '../../assets/brand/tokens.json';

export const COLORS = tokens.colors;
export const SEED = tokens.seed;

/** 文字：坐标为基线位置（tokens.json）。 */
export const TYPOGRAPHY = {
  label: tokens.label,
  question: tokens.question,
  reply: tokens.reply,
  tagline: tokens.tagline,
} as const;

/** 组合标：920×160 横版 lockup，按原比例放置，禁止重排。 */
export const LOCKUP = tokens.lockup as {
  x: number;
  y: number;
  width: number;
  height: number;
};

// 导演稿 0–17：框左上 (297,341)，1326×305，圆角 42。
export const MESSAGE_BOX = { x: 297, y: 341, width: 1326, height: 305, radius: 42 } as const;

// 特效层专用（MemoryRipple 约定坐标，此处仅作文档对照）：
// 触水点 impact = (960, 768)；组合标星位 = (581, 493)。
