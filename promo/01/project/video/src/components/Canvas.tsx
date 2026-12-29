import React from 'react';
import { HEIGHT, WIDTH } from '../timeline';

/** 全帧覆盖、绘制设计画布坐标 SVG 的通用容器。 */
export const Canvas: React.FC<{ children: React.ReactNode }> = ({ children }) => {
  return (
    <svg
      width={WIDTH}
      height={HEIGHT}
      viewBox={`0 0 ${WIDTH} ${HEIGHT}`}
      style={{ position: 'absolute', top: 0, left: 0, pointerEvents: 'none' }}
    >
      {children}
    </svg>
  );
};
