// CyreneFilm90 动画工具：全部基于「镜头本地帧」，由 shotFrame(frame, range) 换算。
// 原 MemoryRipple 特效只认识 0–449，镜头内映射后传入，禁止输入全片帧号。

import { Easing, interpolate } from 'remotion';

export type Range = readonly [number, number];

const EASE = Easing.inOut(Easing.cubic);

/** 全片绝对帧 → 镜头本地帧（0 起）。 */
export const local = (frame: number, range: Range): number => frame - range[0];

/** 镜头内淡入淡出（与样片 lib/animation.ts 同语义）。 */
export const fade = (
  f: number,
  fadeIn: Range | null,
  fadeOut: Range | null,
): number => {
  const input: number[] = [];
  const output: number[] = [];
  if (fadeIn) {
    input.push(fadeIn[0], fadeIn[1]);
    output.push(0, 1);
  }
  if (fadeOut) {
    input.push(fadeOut[0], fadeOut[1]);
    output.push(1, 0);
  }
  return interpolate(f, input, output, {
    easing: EASE,
    extrapolateLeft: 'clamp',
    extrapolateRight: 'clamp',
  });
};

/** 单区间进度 0→1（clamp）。 */
export const prog = (f: number, range: Range): number =>
  interpolate(f, [range[0], range[1]], [0, 1], {
    easing: EASE,
    extrapolateLeft: 'clamp',
    extrapolateRight: 'clamp',
  });

/** 线性进度（不做缓动，用于光标闪烁等机械运动）。 */
export const linear = (f: number, range: Range): number =>
  interpolate(f, [range[0], range[1]], [0, 1], {
    extrapolateLeft: 'clamp',
    extrapolateRight: 'clamp',
  });

/** 光标闪烁：周期 period 帧，前半亮后半灭。 */
export const cursorBlink = (f: number, period = 24): number =>
  (Math.floor(f / (period / 2)) % 2 === 0 ? 1 : 0);

/** 镜头中间帧（抽帧自检用）。 */
export const midFrame = (range: Range): number => Math.floor((range[0] + range[1]) / 2);