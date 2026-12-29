import { Easing, interpolate } from 'remotion';
import type { Range } from '../timeline';

const EASE = Easing.inOut(Easing.cubic);

/**
 * 淡入淡出：在 [inStart,inEnd] 内 0→1，保持 1，再在 [outStart,outEnd] 内 1→0。
 * 全程闭合（clamp），端点取值精确：淡入起点为 0，淡出终点为 0。
 */
export const fade = (
  frame: number,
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
  return interpolate(frame, input, output, {
    easing: EASE,
    extrapolateLeft: 'clamp',
    extrapolateRight: 'clamp',
  });
};
