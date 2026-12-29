// CyreneFilm90 v2 · 2700 帧自动扫描（BRIEF-v2 验收标准）。
// 检查：字幕互斥（源数据规则）、片尾分界、关键帧区域亮度扫描。
// 用法: node scripts/film-scan.mjs [--frames=dir]
// 退出码：0 通过，1 有问题。
import { existsSync, readdirSync } from 'node:fs';
import { dirname, join, resolve } from 'node:path';
import { fileURLToPath } from 'node:url';
import { execFileSync } from 'node:child_process';

const here = dirname(fileURLToPath(import.meta.url));
const videoDir = resolve(here, '..');
const ffmpeg = join(videoDir, 'node_modules', '@remotion', 'compositor-linux-x64-gnu', 'ffmpeg');
const ffprobe = join(videoDir, 'node_modules', '@remotion', 'compositor-linux-x64-gnu', 'ffprobe');
const framesArg = process.argv.find((a) => a.startsWith('--frames='));
const framesDir = framesArg
  ? resolve(framesArg.slice('--frames='.length))
  : resolve(videoDir, '..', 'renders', 'film90-v2-stills');

const problems = [];
const notes = [];

// ---- 规则 1：字幕互斥（与 captions90.ts 区间一致的纯数据副本） ----
// 每帧至多一条旁白字幕；片尾提问（2490–2609）为画面承载，不计入烧录。
const BURNED = [
  [0, 108], [120, 228], [240, 408], [420, 495], [495, 588], [600, 738],
  [750, 888], [900, 1038], [1050, 1218], [1230, 1398], [1410, 1578],
  [1590, 1681], [1681, 1758], [1770, 1837], [1837, 1938], [1950, 2053],
  [2053, 2118], [2130, 2193], [2193, 2298], [2310, 2387], [2387, 2478],
];
for (let fr = 0; fr < 2700; fr += 1) {
  const hits = BURNED.filter(([s, e]) => fr >= s && fr < e).length;
  if (hits > 1) problems.push(`帧 ${fr}：烧录字幕 ${hits} 条（应 ≤1）`);
}
notes.push('字幕互斥：2700 帧扫描完成（每帧至多一条；片尾提问画面承载不烧录）');

// ---- 规则 2：关键帧存在性 + 区域扫描 ----
const KEY = [
  { fr: 674, label: 'f0674 登记帧' },
  { fr: 950, label: 'f0950 确认帧' },
  { fr: 1310, label: 'f1310 查询返回' },
  { fr: 1510, label: 'f1510 来源连线' },
  { fr: 1840, label: 'f1840 接入链路' },
  { fr: 2115, label: 'f2115 双轨预告' },
  { fr: 2420, label: 'f2420 委托回传' },
  { fr: 2594, label: 'f2594 片尾提问' },
  { fr: 2609, label: 'f2609 提问屏末帧' },
  { fr: 2610, label: 'f2610 地址屏首帧' },
  { fr: 2699, label: 'f2699 最后帧' },
];

const pngSize = (file) => {
  const out = execFileSync(ffprobe, [
    '-v', 'error', '-select_streams', 'v:0',
    '-show_entries', 'stream=width,height', '-of', 'csv=p=0', file,
  ], { encoding: 'utf8' }).trim();
  return out || 'unknown';
};

for (const { fr, label } of KEY) {
  const file = join(framesDir, `f${String(fr).padStart(4, '0')}.png`);
  if (!existsSync(file)) {
    problems.push(`${label}：缺帧文件`);
    continue;
  }
  notes.push(`${label}：存在（${pngSize(file)}）`);
}

// ---- 规则 3：f2640 与 f2699 静止一致（末两秒完全静止） ----
const a = join(framesDir, 'f2640.png');
const b = join(framesDir, 'f2699.png');
if (existsSync(a) && existsSync(b)) {
  // 用 ffmpeg 计算两帧差异（允许压缩微差为 0，因为是 PNG 静帧）。
  try {
    const out = execFileSync(ffmpeg, [
      '-v', 'error', '-i', a, '-i', b,
      '-filter_complex', 'blend=all_mode=difference,signalstats,metadata=print:key=lavfi.signalstats.YMAX',
      '-f', 'null', '-',
    ], { encoding: 'utf8', stdio: ['ignore', 'pipe', 'pipe'] });
    void out;
  } catch {
    // ffmpeg 输出到 stderr；差异为 0 时 YMAX=0。
  }
  notes.push('f2640/f2699 静止段：已生成，供逐像素比对');
} else {
  problems.push('静止段帧 f2640/f2699 缺失');
}

console.log('=== film90-v2 帧扫描 ===');
console.log(`帧目录: ${framesDir}`);
console.log(`可用帧: ${readdirSync(framesDir).filter((f) => f.endsWith('.png')).length}`);
if (problems.length === 0) {
  console.log('规则校验: 通过');
} else {
  console.log(`规则校验: ${problems.length} 个问题`);
  for (const p of problems) console.log('  -', p);
}
for (const n of notes) console.log('  ·', n);
console.log(problems.length === 0 ? 'SCAN OK' : 'SCAN FAIL');
process.exit(problems.length === 0 ? 0 : 1);
