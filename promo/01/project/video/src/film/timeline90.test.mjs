/**
 * CyreneFilm90 时间表与口径校验（纯 Node，无依赖）。
 * 运行：node --test src/film/timeline90.test.mjs
 */
import test from 'node:test';
import assert from 'node:assert/strict';
import { readFileSync } from 'node:fs';
import { dirname, join } from 'node:path';
import { fileURLToPath } from 'node:url';
import { stripTypeScriptTypes } from 'node:module';

const here = dirname(fileURLToPath(import.meta.url));
const src = readFileSync(join(here, 'timeline90.ts'), 'utf8');
// 去掉对 tokens.json 的导入后剥离类型执行（timeline90 不依赖 tokens）。
const js = stripTypeScriptTypes(src.replace(/^import tokens.*$/m, ''), { mode: 'strip' });
const mod = await import(`data:text/javascript;base64,${Buffer.from(js).toString('base64')}`);
const { SHOTS, FILM_DURATION, validateTimeline, LABEL_SCENARIO, LABEL_FLOW, LABEL_FUTURE, ENDING_SCREEN_A, ENDING_SCREEN_B, ENDING_STATIC } = mod;

test('16 镜无重叠、无空档，总帧数 2700', () => {
  assert.deepEqual(validateTimeline(), []);
  assert.equal(SHOTS.length, 16);
  assert.equal(FILM_DURATION, 2700);
  assert.equal(SHOTS[0].range[0], 0);
  assert.equal(SHOTS[15].range[1], 2699);
});

test('镜号连续 1–16，区间单调递增', () => {
  SHOTS.forEach((s, i) => {
    assert.equal(s.id, i + 1, `镜号应为 ${i + 1}`);
    if (i > 0) {
      assert.equal(s.range[0], SHOTS[i - 1].range[1] + 1, `镜 ${s.id} 起点应接上一镜止点`);
    }
  });
});

test('口径区间：情景演示 0–239、流程示意 420–1949、未来预览 1950–2489', () => {
  assert.deepEqual([...LABEL_SCENARIO], [0, 239]);
  assert.deepEqual([...LABEL_FLOW], [420, 1949]);
  assert.deepEqual([...LABEL_FUTURE], [1950, 2489]);
  // 未来段必须覆盖转场首尾帧 1950 与 2489。
  assert.ok(LABEL_FUTURE[0] <= 1950 && LABEL_FUTURE[1] >= 2489);
  // 83 秒（帧 2490）后不再有角标区间。
  assert.ok(LABEL_FUTURE[1] < 2490);
});

test('旁白 16 段与 TTS 稿一致（抽查首尾）', () => {
  assert.equal(SHOTS[0].narration, '换个窗口，你还记得我们的约定吗？');
  assert.equal(SHOTS[15].narration, '如果是你，最想让她记住哪一句话？');
  assert.ok(SHOTS.every((s) => s.narration.length > 0));
});

test('v2：镜 9 旁白统一为「重启以后，约定还在。」', () => {
  assert.equal(SHOTS[8].narration, '重启以后，约定还在。');
});

test('v2：字幕左闭右开、每帧至多一条、无重叠', async () => {
  const capSrc = readFileSync(join(here, 'captions90.ts'), 'utf8');
  const capJs = stripTypeScriptTypes(capSrc, { mode: 'strip' });
  const capMod = await import(`data:text/javascript;base64,${Buffer.from(capJs).toString('base64')}`);
  assert.deepEqual(capMod.validateCaptions(), []);
  // 抽查：f0674 有字幕（登记句）；f2594 片尾提问由画面承载，不烧录。
  assert.ok(capMod.captionAt(674) !== null);
  assert.equal(capMod.burnedCaptionAt(2594), null);
  // 每帧至多一条：全片扫描。
  for (let fr = 0; fr < 2700; fr += 1) {
    const hits = capMod.CAPTION_LINES.filter((c) => fr >= c.start && fr < c.end);
    assert.ok(hits.length <= 1, `帧 ${fr} 出现 ${hits.length} 条字幕`);
  }
});

test('v2：片尾两屏分界 2609/2610 与静止段 2640–2699', () => {
  assert.deepEqual([...ENDING_SCREEN_A], [2490, 2609]);
  assert.deepEqual([...ENDING_SCREEN_B], [2610, 2699]);
  assert.deepEqual([...ENDING_STATIC], [2640, 2699]);
});