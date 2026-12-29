/**
 * MemoryRipple 帧值测试
 *
 * 运行：node --test video/src/effects/MemoryRipple.test.mjs
 * 依赖：Node.js ≥ 22.18（原生剥离 TypeScript 类型），无需安装任何包。
 *
 * 覆盖导演稿要求的 60 / 120 / 201 / 299 / 330 / 359 帧坐标与透明度，
 * 以及下坠、贝塞尔、水纹半径曲线、渐变 ID 前缀与确定性。
 */
import test from "node:test";
import assert from "node:assert/strict";

import {
  HALO_RADII,
  IMPACT,
  LOCKUP_STAR,
  MAX_RING_RADIUS,
  RING_ASPECT,
  RING_COLORS,
  RING_OPACITIES,
  RING_RATIOS,
  RING_WIDTHS,
  SETTLE_RING_RADIUS,
  STAR_REST,
  buildMemoryRippleScene,
  memoryRippleMarkup,
  memoryRippleSvg,
  rippleOpacityAt,
  rippleRadiusAt,
  selectVisibleScene,
  starOpacityAt,
  starPositionAt,
} from "./memoryRippleCore.ts";

const SEED = 405;
const near = (actual, expected, epsilon = 1e-6, message = "") => {
  assert.ok(
    Math.abs(actual - expected) <= epsilon,
    `${message} 期望 ${expected}，实际 ${actual}`,
  );
};
const nearPoint = (actual, expected, epsilon = 1e-6, message = "") => {
  near(actual.x, expected.x, epsilon, `${message} x`);
  near(actual.y, expected.y, epsilon, `${message} y`);
};

test("60 帧：星光停在消息框下沿，满亮度，无水纹", () => {
  const star = buildMemoryRippleScene(60, SEED).star;
  nearPoint(star, STAR_REST, 1e-6, "星点位置");
  near(star.opacity, 1, 1e-6, "星点透明度");
  near(star.haloScale, 1, 1e-6, "光晕缩放");
  assert.equal(rippleRadiusAt(60), 0, "60 帧不应出现水纹");
  const markup = memoryRippleMarkup(60, SEED);
  assert.match(markup, new RegExp(`r="${HALO_RADII.outer}"`), "外层光晕半径");
  assert.match(markup, new RegExp(`r="${HALO_RADII.inner}"`), "内层光晕半径");
  assert.match(markup, /opacity="0\.9"/, "外层光晕透明度");
});

test("0–17 帧：星光由透明渐亮", () => {
  assert.equal(starOpacityAt(0), 0, "第 0 帧完全透明");
  near(starOpacityAt(17), 1, 1e-6, "第 17 帧满亮度");
  assert.equal(memoryRippleMarkup(0, SEED), "", "第 0 帧不应绘制任何元素");
  let previous = -1;
  for (let frame = 0; frame <= 17; frame += 1) {
    const opacity = starOpacityAt(frame);
    assert.ok(opacity >= previous, `第 ${frame} 帧亮度应单调递增`);
    previous = opacity;
  }
});

test("96–120 帧：平方曲线下坠，120 帧触水", () => {
  nearPoint(starPositionAt(95), STAR_REST, 1e-6, "95 帧仍在框底");
  nearPoint(starPositionAt(96), STAR_REST, 1e-6, "96 帧开始下坠");
  near(starPositionAt(108).y, STAR_REST.y + (IMPACT.y - STAR_REST.y) * 0.25, 1e-6, "下坠中点");
  nearPoint(starPositionAt(120), IMPACT, 1e-6, "120 帧触水");
  assert.equal(starPositionAt(120).x, IMPACT.x, "下坠沿竖线，不横移");
});

test("120 帧：触水瞬间无水纹、无闪白", () => {
  const scene = buildMemoryRippleScene(120, SEED);
  nearPoint(scene.star, IMPACT, 1e-6, "星点落在波心");
  near(scene.star.opacity, 1, 1e-6, "星点仍满亮度");
  assert.equal(rippleRadiusAt(120), 0, "水纹半径为 0");
  assert.equal(rippleOpacityAt(120), 0, "水纹透明度为 0");
  for (const ring of scene.rings) {
    assert.equal(ring.opacity, 0, "触水瞬间每圈水纹都应透明");
  }
});

test("201 帧：最外圈半径 685，四圈比例、颜色、描边与透明度正确", () => {
  const scene = buildMemoryRippleScene(201, SEED);
  near(rippleRadiusAt(201), MAX_RING_RADIUS, 1e-6, "最外圈半径");
  assert.equal(scene.rings.length, 4, "共四圈");
  const expectedRx = [685, 500.05, 287.7, 123.3];
  const expectedRy = [92.475, 67.50675, 38.8395, 16.6455];
  scene.rings.forEach((ring, index) => {
    near(ring.ratio, RING_RATIOS[index], 1e-9, `第 ${index + 1} 圈比例`);
    near(ring.rx, expectedRx[index], 1e-6, `第 ${index + 1} 圈横半径`);
    near(ring.ry, expectedRy[index], 1e-6, `第 ${index + 1} 圈纵半径`);
    near(ring.ry, ring.rx * RING_ASPECT, 1e-9, `第 ${index + 1} 圈纵横比`);
    assert.equal(ring.color, RING_COLORS[index], `第 ${index + 1} 圈颜色`);
    assert.equal(ring.strokeWidth, RING_WIDTHS[index], `第 ${index + 1} 圈描边`);
    near(ring.opacity, RING_OPACITIES[index], 1e-9, `第 ${index + 1} 圈透明度`);
  });
  const markup = memoryRippleMarkup(201, SEED);
  assert.equal((markup.match(/<ellipse /g) ?? []).length, 4, "应绘制四圈水纹");
  assert.match(markup, /stroke="#A9CDFF"/, "外圈冰蓝");
  assert.match(markup, /stroke="#FFB9D9"/, "第二圈粉色");
});

test("水纹半径曲线：减速增长、保持、平滑回收、359 帧归零", () => {
  assert.equal(rippleRadiusAt(119), 0, "119 帧尚未触水");
  let previous = 0;
  for (let frame = 120; frame <= 201; frame += 1) {
    const radius = rippleRadiusAt(frame);
    assert.ok(radius >= previous - 1e-9, `${frame} 帧半径应增长`);
    previous = radius;
  }
  near(rippleRadiusAt(201), 685, 1e-6, "201 帧半径");
  near(rippleRadiusAt(223), 685, 1e-6, "保持阶段半径");
  assert.equal(rippleRadiusAt(245), 685, "245 帧仍保持 685");
  previous = 685;
  for (let frame = 246; frame <= 330; frame += 1) {
    const radius = rippleRadiusAt(frame);
    assert.ok(radius <= previous + 1e-9, `${frame} 帧半径应收窄`);
    previous = radius;
  }
  near(rippleRadiusAt(330), SETTLE_RING_RADIUS, 1e-6, "330 帧半径 273");
  assert.equal(rippleRadiusAt(359), 0, "359 帧半径归零");
  assert.equal(rippleRadiusAt(400), 0, "360 帧后不再有水纹");
});

test("270–299 帧：沿二次贝塞尔飞至组合标星位，末六帧隐去", () => {
  nearPoint(starPositionAt(269), IMPACT, 1e-6, "269 帧仍在波心");
  nearPoint(starPositionAt(270), IMPACT, 1e-6, "270 帧起飞");
  nearPoint(starPositionAt(284.5), { x: 750.25, y: 675.25 }, 1e-6, "弧线中点经过控制点附近");
  nearPoint(starPositionAt(299), LOCKUP_STAR, 1e-6, "299 帧到达标志星位");
  near(starOpacityAt(269), 0.55, 1e-6, "269 帧已变暗");
  near(starOpacityAt(293), 0.55, 1e-6, "293 帧开始隐去前");
  assert.equal(starOpacityAt(299), 0, "299 帧完全隐去");
  assert.equal(starOpacityAt(300), 0, "300 帧起不再绘制星点");
});

test("330 帧：水纹半径 273，透明度仍为满值", () => {
  const scene = buildMemoryRippleScene(330, SEED);
  near(rippleRadiusAt(330), 273, 1e-6, "330 帧半径");
  const expectedRx = [273, 199.29, 114.66, 49.14];
  scene.rings.forEach((ring, index) => {
    near(ring.rx, expectedRx[index], 1e-6, `第 ${index + 1} 圈横半径`);
    near(ring.ry, expectedRx[index] * RING_ASPECT, 1e-6, `第 ${index + 1} 圈纵半径`);
    near(ring.opacity, RING_OPACITIES[index], 1e-9, `第 ${index + 1} 圈透明度`);
  });
  assert.equal(scene.star.opacity, 0, "330 帧星点已离场");
});

test("359 帧彻底消失，360 帧后组件完全透明", () => {
  const scene = selectVisibleScene(buildMemoryRippleScene(359, SEED));
  assert.equal(scene.star, null, "359 帧无星点");
  assert.equal(scene.rings.length, 0, "359 帧无水纹");
  assert.equal(scene.particles.length, 0, "359 帧无星屑");
  assert.equal(memoryRippleMarkup(359, SEED), "", "359 帧标记为空");
  for (const frame of [360, 400, 449, 450, 999]) {
    assert.equal(memoryRippleMarkup(frame, SEED), "", `${frame} 帧标记应为空`);
  }
});

test("渐变 ID 带独立前缀，且包含种子", () => {
  const { gradientId } = buildMemoryRippleScene(201, SEED);
  assert.equal(gradientId, `memory-ripple-${SEED}-halo`);
  assert.match(memoryRippleMarkup(201, SEED), new RegExp(`id="${gradientId}"`));
  assert.match(
    memoryRippleSvg(201, SEED),
    /^<svg xmlns="http:\/\/www\.w3\.org\/2000\/svg" width="1920" height="1080"/,
  );
});

test("同参数结果确定，换种子只改变星屑布局", () => {
  const first = buildMemoryRippleScene(137, SEED);
  const second = buildMemoryRippleScene(137, SEED);
  assert.deepEqual(first, second, "同帧同种子应完全一致");

  const otherSeed = buildMemoryRippleScene(137, SEED + 1);
  assert.deepEqual(otherSeed.star, first.star, "星点不随种子变化");
  assert.deepEqual(otherSeed.rings, first.rings, "水纹不随种子变化");
  assert.notDeepEqual(otherSeed.particles, first.particles, "星屑布局应随种子变化");
});

test("图层开关：可单独关闭星屑，便于对照分镜", () => {
  const withParticles = memoryRippleMarkup(60, SEED);
  const withoutParticles = memoryRippleMarkup(60, SEED, { particles: false });
  const countCircles = (markup) => (markup.match(/<circle /g) ?? []).length;
  assert.equal(countCircles(withoutParticles), 2, "关闭星屑后只剩两层光晕");
  assert.ok(countCircles(withParticles) > 2, "默认应绘制星屑");
  assert.equal(
    memoryRippleMarkup(201, SEED, { rings: false, star: false, particles: false }),
    "",
    "全部关闭后应为空",
  );
});

test("星屑始终围绕星点，且不喧宾夺主", () => {
  for (const frame of [30, 60, 108, 180, 285]) {
    const scene = buildMemoryRippleScene(frame, SEED);
    for (const particle of scene.particles) {
      const distance = Math.hypot(particle.x - scene.star.x, particle.y - scene.star.y);
      assert.ok(distance <= 110, `${frame} 帧星屑应留在星点附近`);
      assert.ok(particle.opacity <= 0.6, `${frame} 帧星屑透明度过高`);
    }
  }
});

test("分镜星芯可见，移交字标后消失", () => {
  for (const f of [60, 120, 201, 288]) {
    assert.match(memoryRippleMarkup(f, SEED), /<path [^>]*fill="#FFF9FD"/);
  }
  for (const f of [0, 299, 330, 359, 449]) {
    assert.doesNotMatch(memoryRippleMarkup(f, SEED), /<path /);
  }
});
