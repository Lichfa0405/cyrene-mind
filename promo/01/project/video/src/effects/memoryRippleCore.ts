/**
 * MemoryRipple · 记忆星光与水纹（纯数学核心）
 *
 * 输入绝对帧 frame（0–449）与固定随机种子 seed，输出可直接绘制的场景数据。
 * 不读取时间、窗口或任何外部状态；同参数永远得到同一结果。
 *
 * 时间轴（依据 storyboards/teaser.md 导演稿 v1）：
 *   0–17     星光渐亮，停在消息框下沿 (960, 646)
 *   18–95    停住，让观众读完第一句
 *   96–120   平方曲线加速下坠，落到水面 (960, 768)
 *   120–201  水纹半径 0 → 685，减速增长；246–269 星光变暗
 *   201–245  水纹保持 685
 *   245–330  水纹平滑收至 273
 *   270–299  星点沿二次贝塞尔（控制点 730,720）飞至组合标星位 (581, 493)，末六帧隐去
 *   330–359  水纹收至 0 并淡出，359 帧彻底消失
 *   360+     组件完全透明
 *
 * 坐标、颜色与尺寸均取自 assets/brand/tokens.json 与 assets/brand/README.md。
 */

export type MemoryRippleProps = {
  /** 全片绝对帧 0–449 */
  frame: number;
  /** 固定随机种子，正片为 405 */
  seed: number;
};

export const MEMORY_RIPPLE_WIDTH = 1920;
export const MEMORY_RIPPLE_HEIGHT = 1080;
export const MEMORY_RIPPLE_FRAME_COUNT = 450;

/** 星点停在消息框下沿的位置 */
export const STAR_PATH = "M0 -37 Q3 -4 29 0 Q3 4 0 37 Q-3 4 -29 0 Q-3 -4 0 -37";
export const STAR_REST = { x: 960, y: 646 } as const;
/** 触水点，也是水纹的波心 */
export const IMPACT = { x: 960, y: 768 } as const;
/** 组合标 lockup.svg 中粉色四角星的中心 */
export const LOCKUP_STAR = { x: 581, y: 493 } as const;
/** 270–299 帧飞行弧线的二次贝塞尔控制点 */
export const FLIGHT_CONTROL = { x: 730, y: 720 } as const;

/** 四圈水纹的横半径比例，外 → 内 */
export const RING_RATIOS = [1, 0.73, 0.42, 0.18] as const;
/** 外 → 内冰蓝、粉色交替 */
export const RING_COLORS = ["#A9CDFF", "#FFB9D9", "#A9CDFF", "#FFB9D9"] as const;
export const RING_WIDTHS = [2, 3, 4, 5] as const;
export const RING_OPACITIES = [0.3, 0.48, 0.66, 0.84] as const;
/** 纵半径 = 横半径 × 0.135，贴合水面透视 */
export const RING_ASPECT = 0.135;
/** 201 帧水纹最外圈半径 */
export const MAX_RING_RADIUS = 685;
/** 330 帧水纹最外圈半径 */
export const SETTLE_RING_RADIUS = 273;

/** 星光光晕的两层半径（外层 / 内层） */
export const HALO_RADII = { outer: 125, inner: 44 } as const;

export type Point = { x: number; y: number };

export type StarState = Point & {
  /** 0–1，整体亮度 */
  opacity: number;
  /** 光晕缩放，0–17 帧由 0.72 绽放到 1 */
  haloScale: number;
};

export type RingState = {
  ratio: number;
  rx: number;
  ry: number;
  color: string;
  strokeWidth: number;
  opacity: number;
};

export type Particle = Point & {
  r: number;
  color: string;
  opacity: number;
};

export type MemoryRippleScene = {
  frame: number;
  seed: number;
  /** 渐变 ID 带独立前缀，避免与主工程或其他实例冲突 */
  gradientId: string;
  star: StarState;
  rings: RingState[];
  particles: Particle[];
};

export type MemoryRippleVisibleScene = {
  gradientId: string;
  star: StarState | null;
  rings: RingState[];
  particles: Particle[];
};

const EPSILON = 0.0005;

const clamp = (value: number, min: number, max: number): number =>
  Math.min(max, Math.max(min, value));

const lerp = (from: number, to: number, t: number): number => from + (to - from) * t;

const smoothstep = (t: number): number => {
  const x = clamp(t, 0, 1);
  return x * x * (3 - 2 * x);
};

const smootherstep = (t: number): number => {
  const x = clamp(t, 0, 1);
  return x * x * x * (x * (x * 6 - 15) + 10);
};

const easeOutQuad = (t: number): number => {
  const x = clamp(t, 0, 1);
  return 1 - (1 - x) * (1 - x);
};

/** 二次贝塞尔曲线上的一点 */
export const quadraticBezier = (p0: Point, p1: Point, p2: Point, t: number): Point => {
  const u = 1 - t;
  return {
    x: u * u * p0.x + 2 * u * t * p1.x + t * t * p2.x,
    y: u * u * p0.y + 2 * u * t * p1.y + t * t * p2.y,
  };
};

/** 确定性伪随机数生成器（mulberry32），保证同一种子复现同一画面 */
const createRandom = (seed: number): (() => number) => {
  let state = seed >>> 0;
  return () => {
    state = (state + 0x6d2b79f5) | 0;
    let t = Math.imul(state ^ (state >>> 15), 1 | state);
    t = (t + Math.imul(t ^ (t >>> 7), 61 | t)) ^ t;
    return ((t ^ (t >>> 14)) >>> 0) / 4294967296;
  };
};

const normalizeFrame = (frame: number): number => clamp(frame, 0, MEMORY_RIPPLE_FRAME_COUNT - 1);

/** 星点整体亮度 */
export const starOpacityAt = (frame: number): number => {
  const f = normalizeFrame(frame);
  if (f >= 300) return 0;
  if (f <= 17) return smoothstep(f / 17);
  if (f <= 245) return 1;
  if (f <= 269) return lerp(1, 0.55, smoothstep((f - 246) / 23));
  if (f <= 293) return 0.55;
  return lerp(0.55, 0, smoothstep((f - 294) / 5));
};

/** 星点位置：停留 → 平方曲线下坠 → 水面 → 贝塞尔飞行 */
export const starPositionAt = (frame: number): Point => {
  const f = normalizeFrame(frame);
  if (f <= 95) return { x: STAR_REST.x, y: STAR_REST.y };
  if (f <= 120) {
    const t = clamp((f - 96) / 24, 0, 1);
    return { x: STAR_REST.x, y: lerp(STAR_REST.y, IMPACT.y, t * t) };
  }
  if (f <= 269) return { x: IMPACT.x, y: IMPACT.y };
  const t = clamp((f - 270) / 29, 0, 1);
  return quadraticBezier(IMPACT, FLIGHT_CONTROL, LOCKUP_STAR, t);
};

export const starStateAt = (frame: number): StarState => ({
  ...starPositionAt(frame),
  opacity: starOpacityAt(frame),
  haloScale: lerp(0.72, 1, smoothstep(normalizeFrame(frame) / 17)),
});

/** 水纹最外圈半径 */
export const rippleRadiusAt = (frame: number): number => {
  const f = normalizeFrame(frame);
  if (f < 120 || f >= 359) return 0;
  if (f <= 201) return MAX_RING_RADIUS * easeOutQuad((f - 120) / 81);
  if (f <= 245) return MAX_RING_RADIUS;
  if (f <= 330) {
    return lerp(MAX_RING_RADIUS, SETTLE_RING_RADIUS, smootherstep((f - 245) / 85));
  }
  return SETTLE_RING_RADIUS * (1 - (f - 330) / 29);
};

/** 水纹整体不透明度系数 */
export const rippleOpacityAt = (frame: number): number => {
  const f = normalizeFrame(frame);
  if (f < 120 || f >= 359) return 0;
  if (f <= 201) return easeOutQuad((f - 120) / 81);
  if (f <= 330) return 1;
  return 1 - smootherstep((f - 330) / 29);
};

/** 四圈水纹；不可见的圈仍会返回，opacity 为 0 */
export const ringsAt = (frame: number): RingState[] => {
  const radius = rippleRadiusAt(frame);
  const fade = rippleOpacityAt(frame);
  return RING_RATIOS.map((ratio, index) => {
    const rx = radius * ratio;
    return {
      ratio,
      rx,
      ry: rx * RING_ASPECT,
      color: RING_COLORS[index],
      strokeWidth: RING_WIDTHS[index],
      opacity: RING_OPACITIES[index] * fade,
    };
  });
};

const MOTE_COUNT = 14;
const MOTE_COLORS = ["#F8F6FF", "#FFB9D9", "#A9CDFF"] as const;

/** 环绕星点的微尘：缓慢漂移、呼吸闪烁，属于星点与光晕的一部分 */
const motesAt = (frame: number, star: StarState, seed: number): Particle[] => {
  if (star.opacity <= 0) return [];
  const random = createRandom(seed * 7919 + 13);
  const motes: Particle[] = [];
  for (let index = 0; index < MOTE_COUNT; index += 1) {
    const angle0 = random() * Math.PI * 2;
    const distance = lerp(30, 92, random());
    const radius = lerp(0.8, 1.6, random());
    const phase = random() * Math.PI * 2;
    const twinkleSpeed = lerp(0.045, 0.11, random());
    const drift = lerp(0.0015, 0.005, random());
    const baseOpacity = lerp(0.12, 0.28, random());
    const angle = angle0 + drift * frame;
    const twinkle = 0.45 + 0.55 * (0.5 + 0.5 * Math.sin(phase + twinkleSpeed * frame));
    motes.push({
      x: star.x + Math.cos(angle) * distance,
      y: star.y + Math.sin(angle) * distance,
      r: radius,
      color: MOTE_COLORS[index % MOTE_COLORS.length],
      opacity: star.opacity * baseOpacity * twinkle,
    });
  }
  return motes;
};

/** 96–120 帧下坠时拖在身后的星屑 */
const fallTrailAt = (frame: number, star: StarState): Particle[] => {
  if (frame < 96 || frame > 120 || star.opacity <= 0) return [];
  const trail: Particle[] = [];
  for (let step = 1; step <= 5; step += 1) {
    const at = frame - step;
    if (at < 96) break;
    const point = starPositionAt(at);
    trail.push({
      x: point.x,
      y: point.y,
      r: 2.8 - step * 0.4,
      color: step % 2 === 0 ? "#FFB9D9" : "#F8F6FF",
      opacity: star.opacity * (1 - step / 6) * 0.5,
    });
  }
  return trail;
};

/** 270–299 帧飞行时沿弧线留下的星屑 */
const flightTrailAt = (frame: number, star: StarState): Particle[] => {
  if (frame < 270 || frame > 299 || star.opacity <= 0) return [];
  const trail: Particle[] = [];
  for (let step = 1; step <= 6; step += 1) {
    const at = frame - step;
    if (at < 270) break;
    const point = starPositionAt(at);
    trail.push({
      x: point.x,
      y: point.y,
      r: 2.6 - step * 0.3,
      color: step % 2 === 0 ? "#A9CDFF" : "#FFB9D9",
      opacity: star.opacity * (1 - step / 7) * 0.55,
    });
  }
  return trail;
};

/** 120–150 帧触水时向上溅起的细小星屑，压低亮度，避免闪白 */
const impactBurstAt = (frame: number, seed: number): Particle[] => {
  if (frame < 120 || frame > 150) return [];
  const t = (frame - 120) / 30;
  const random = createRandom(seed * 104729 + 7);
  const burst: Particle[] = [];
  for (let index = 0; index < 12; index += 1) {
    const angle = lerp(-Math.PI * 0.92, -Math.PI * 0.08, random());
    const distance = lerp(10, 58, random()) * (0.12 + 0.88 * easeOutQuad(t));
    burst.push({
      x: IMPACT.x + Math.cos(angle) * distance,
      y: IMPACT.y + Math.sin(angle) * distance * 0.55,
      r: lerp(1.1, 2.3, random()) * (1 - 0.35 * t),
      color: index % 3 === 0 ? "#A9CDFF" : index % 3 === 1 ? "#FFB9D9" : "#F8F6FF",
      opacity: 0.42 * (1 - t),
    });
  }
  return burst;
};

export const particlesAt = (frame: number, star: StarState, seed: number): Particle[] => [
  ...motesAt(frame, star, seed),
  ...fallTrailAt(frame, star),
  ...flightTrailAt(frame, star),
  ...impactBurstAt(frame, seed),
];

export const buildMemoryRippleScene = (frame: number, seed: number): MemoryRippleScene => {
  const f = normalizeFrame(frame);
  const star = starStateAt(f);
  return {
    frame: f,
    seed,
    gradientId: `memory-ripple-${seed}-halo`,
    star,
    rings: ringsAt(f),
    particles: particlesAt(f, star, seed),
  };
};

/** 过滤掉透明元素，供渲染层使用 */
export const selectVisibleScene = (scene: MemoryRippleScene): MemoryRippleVisibleScene => {
  const star = scene.star.opacity > EPSILON ? scene.star : null;
  return {
    gradientId: scene.gradientId,
    star,
    rings: scene.rings.filter((ring) => ring.opacity > EPSILON && ring.rx > 0.05),
    particles: scene.particles.filter((particle) => particle.opacity > EPSILON),
  };
};

const formatNumber = (value: number): string => {
  const fixed = value.toFixed(2);
  if (fixed.endsWith(".00")) return fixed.slice(0, -3);
  return fixed.endsWith("0") ? fixed.slice(0, -1) : fixed;
};

export type MemoryRippleLayerOptions = {
  star?: boolean;
  rings?: boolean;
  particles?: boolean;
};

/** 序列化为 SVG 内部标记；无可见内容时返回空字符串 */
export const memoryRippleMarkup = (
  frame: number,
  seed: number,
  options: MemoryRippleLayerOptions = {},
): string => {
  const { star: showStar = true, rings: showRings = true, particles: showParticles = true } = options;
  const scene = selectVisibleScene(buildMemoryRippleScene(frame, seed));
  const star = showStar ? scene.star : null;
  const rings = showRings ? scene.rings : [];
  const particles = showParticles ? scene.particles : [];
  if (star === null && rings.length === 0 && particles.length === 0) return "";

  const parts: string[] = [
    `<defs><radialGradient id="${scene.gradientId}">`,
    `<stop offset="0" stop-color="#FFB9D9" stop-opacity="0.66"/>`,
    `<stop offset="1" stop-color="#AC80EE" stop-opacity="0"/>`,
    `</radialGradient></defs>`,
  ];

  for (const ring of rings) {
    parts.push(
      `<ellipse cx="${IMPACT.x}" cy="${IMPACT.y}" rx="${formatNumber(ring.rx)}" ry="${formatNumber(
        ring.ry,
      )}" fill="none" stroke="${ring.color}" stroke-width="${formatNumber(
        ring.strokeWidth,
      )}" opacity="${formatNumber(ring.opacity)}"/>`,
    );
  }

  if (star) {
    const { x, y, opacity, haloScale } = star;
    parts.push(
      `<circle cx="${formatNumber(x)}" cy="${formatNumber(y)}" r="${formatNumber(
        HALO_RADII.outer * haloScale,
      )}" fill="url(#${scene.gradientId})" opacity="${formatNumber(0.9 * opacity)}"/>`,
      `<circle cx="${formatNumber(x)}" cy="${formatNumber(y)}" r="${formatNumber(
        HALO_RADII.inner * haloScale,
      )}" fill="url(#${scene.gradientId})" opacity="${formatNumber(opacity)}"/>`,
      `<path d="${STAR_PATH}" fill="#FFF9FD" opacity="${formatNumber(opacity)}" transform="translate(${formatNumber(x)} ${formatNumber(y)})"/>`,
    );
  }

  for (const particle of particles) {
    parts.push(
      `<circle cx="${formatNumber(particle.x)}" cy="${formatNumber(particle.y)}" r="${formatNumber(
        particle.r,
      )}" fill="${particle.color}" opacity="${formatNumber(particle.opacity)}"/>`,
    );
  }

  return parts.join("");
};

/** 完整的 1920×1080 透明 SVG 文档，供独立预览与帧值核对 */
export const memoryRippleSvg = (
  frame: number,
  seed: number,
  options: MemoryRippleLayerOptions = {},
): string =>
  `<svg xmlns="http://www.w3.org/2000/svg" width="${MEMORY_RIPPLE_WIDTH}" height="${MEMORY_RIPPLE_HEIGHT}" viewBox="0 0 ${MEMORY_RIPPLE_WIDTH} ${MEMORY_RIPPLE_HEIGHT}">${memoryRippleMarkup(
    frame,
    seed,
    options,
  )}</svg>`;
