import React from 'react';
import { AbsoluteFill, Img, staticFile } from 'remotion';
import { LOCKUP_IN, CLOSING_OUT } from '../timeline';
import { fade } from '../lib/animation';
import { LOCKUP } from '../layout';

/**
 * 组合标层：assets/brand/lockup.svg（920×160，已转曲）。
 * 270–299 逐渐显现（与飞抵星位的光点会合），360–431 原位留读，432–449 淡出。
 * 按比例整幅放置，禁止重排或整行加辉光。
 */
export const BrandLockupScene: React.FC<{ frame: number }> = ({ frame }) => {
  const opacity = fade(frame, LOCKUP_IN, CLOSING_OUT);
  if (opacity <= 0) {
    return null;
  }
  return (
    <AbsoluteFill style={{ opacity }}>
      <Img
        src={staticFile('brand/lockup.svg')}
        width={LOCKUP.width}
        height={LOCKUP.height}
        style={{
          position: 'absolute',
          left: LOCKUP.x,
          top: LOCKUP.y,
          width: LOCKUP.width,
          height: LOCKUP.height,
        }}
      />
    </AbsoluteFill>
  );
};
