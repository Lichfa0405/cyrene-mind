import React from 'react';
import { AbsoluteFill, Img, staticFile } from 'remotion';
import { HEIGHT, WIDTH } from '../timeline';

/**
 * 底图层：assets/brand/sky.svg 同步副本。
 * 1920×1080 无字静态底图，整片共用，避免切镜跳动；除特效外不再修改星空。
 */
export const SkyBackdrop: React.FC = () => {
  return (
    <AbsoluteFill>
      <Img
        src={staticFile('brand/sky.svg')}
        width={WIDTH}
        height={HEIGHT}
        style={{ width: '100%', height: '100%', objectFit: 'fill' }}
      />
    </AbsoluteFill>
  );
};
