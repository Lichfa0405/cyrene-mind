import React from "react";
import {
  HALO_RADII,
  STAR_PATH,
  IMPACT,
  MEMORY_RIPPLE_HEIGHT,
  MEMORY_RIPPLE_WIDTH,
  buildMemoryRippleScene,
  selectVisibleScene,
  type MemoryRippleProps,
} from "./memoryRippleCore";

export type { MemoryRippleProps } from "./memoryRippleCore";

/**
 * 记忆星与水纹特效层。
 *
 * 用法（主工程）：
 *   import { MemoryRipple } from "./effects/MemoryRipple";
 *   <MemoryRipple frame={absoluteFrame} seed={405} />
 *
 * 返回 1920×1080 透明 SVG，只绘制星点、光晕、水纹与星屑；
 * 由宿主决定叠放顺序，组件本身不定位、不读取时间或窗口。
 *
 * 独立预览与帧值测试见同目录 preview/ 与 MemoryRipple.test.mjs。
 */
export function MemoryRipple({ frame, seed }: MemoryRippleProps) {
  const scene = selectVisibleScene(buildMemoryRippleScene(frame, seed));
  const empty = scene.star === null && scene.rings.length === 0 && scene.particles.length === 0;

  return (
    <svg
      width={MEMORY_RIPPLE_WIDTH}
      height={MEMORY_RIPPLE_HEIGHT}
      viewBox={`0 0 ${MEMORY_RIPPLE_WIDTH} ${MEMORY_RIPPLE_HEIGHT}`}
      xmlns="http://www.w3.org/2000/svg"
      style={{ display: "block" }}
    >
      {!empty && (
        <defs>
          <radialGradient id={scene.gradientId}>
            <stop offset={0} stopColor="#FFB9D9" stopOpacity={0.66} />
            <stop offset={1} stopColor="#AC80EE" stopOpacity={0} />
          </radialGradient>
        </defs>
      )}

      {scene.rings.map((ring) => (
        <ellipse
          key={`ring-${ring.ratio}`}
          cx={IMPACT.x}
          cy={IMPACT.y}
          rx={ring.rx}
          ry={ring.ry}
          fill="none"
          stroke={ring.color}
          strokeWidth={ring.strokeWidth}
          opacity={ring.opacity}
        />
      ))}

      {scene.star && (
        <>
          <circle
            cx={scene.star.x}
            cy={scene.star.y}
            r={HALO_RADII.outer * scene.star.haloScale}
            fill={`url(#${scene.gradientId})`}
            opacity={0.9 * scene.star.opacity}
          />
          <circle
            cx={scene.star.x}
            cy={scene.star.y}
            r={HALO_RADII.inner * scene.star.haloScale}
            fill={`url(#${scene.gradientId})`}
            opacity={scene.star.opacity}
          />
          <path d={STAR_PATH} fill="#FFF9FD" opacity={scene.star.opacity}
            transform={`translate(${scene.star.x} ${scene.star.y})`} />
        </>
      )}

      {scene.particles.map((particle, index) => (
        <circle
          key={`particle-${index}`}
          cx={particle.x}
          cy={particle.y}
          r={particle.r}
          fill={particle.color}
          opacity={particle.opacity}
        />
      ))}
    </svg>
  );
}
