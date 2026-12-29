// CyreneFilm90 v2 封面底帧准备（BRIEF-v2：封面改用独立构图，直接从
// sky.svg、mark.svg、lockup.svg 生成，不再从成片画面叠标题）。
// 本脚本只负责确认品牌资产存在并提示用 make-covers.py 生成；
// 保留 film-covers.mjs 入口以兼容旧命令，但默认不再从成片取底帧。
//
// 用法: node scripts/film-covers.mjs
// 输出: 提示运行 python3 scripts/make-covers.py
import { existsSync } from 'node:fs';
import { dirname, join, resolve } from 'node:path';
import { fileURLToPath } from 'node:url';

const here = dirname(fileURLToPath(import.meta.url));
const repoRoot = resolve(here, '..', '..');

const required = [
  join(repoRoot, 'assets', 'brand', 'sky.svg'),
  join(repoRoot, 'assets', 'brand', 'mark.svg'),
  join(repoRoot, 'assets', 'brand', 'lockup.svg'),
];

const missing = required.filter((p) => !existsSync(p));
if (missing.length > 0) {
  console.error('missing brand assets:', missing.join(', '));
  process.exit(1);
}

console.log('brand assets ok (sky.svg, mark.svg, lockup.svg)');
console.log('v2 封面为独立构图：请运行');
console.log('  cd repo/video && PYTHONPATH=../../_tmp/pylibs python3 scripts/make-covers.py');
console.log('（make-covers.py 直接从品牌 SVG 生成，不从成片画面叠标题）');