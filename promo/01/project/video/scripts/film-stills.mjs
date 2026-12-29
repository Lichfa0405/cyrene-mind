// CyreneFilm90 v2 静帧导出（可断点续跑）：每镜中间帧 + 口径关键边界帧
// + v2 重点帧（f0674、f0950、f1310、f1510、f1840、f2115、f2420、f2594、f2699）。
// 用法: npm run film:stills [-- --comp=CyreneFilm90Review|CyreneFilm90Clean] [-- --out=dir]
// 产物: renders/film90-v2-stills/fXXXX.png（已存在且非空则跳过）。
import { bundle } from '@remotion/bundler';
import { renderStill, selectComposition } from '@remotion/renderer';
import { existsSync, mkdirSync, statSync } from 'node:fs';
import { dirname, join, resolve } from 'node:path';
import { fileURLToPath } from 'node:url';

const here = dirname(fileURLToPath(import.meta.url));
const entryPoint = resolve(here, '..', 'src', 'index.ts');
const rendersDir = resolve(here, '..', '..', 'renders');
const outArg = process.argv.find((a) => a.startsWith('--out='));
const outDir = outArg ? resolve(outArg.slice('--out='.length)) : join(rendersDir, 'film90-v2-stills');

const compArg = process.argv.find((a) => a.startsWith('--comp='));
const compId = compArg ? compArg.slice('--comp='.length) : 'CyreneFilm90Review';

// 16 镜中间帧 + 口径边界帧 + v2 重点帧（复核报告 9 组同帧）。
const MID = [59, 179, 329, 509, 674, 824, 974, 1139, 1319, 1499, 1679, 1859, 2039, 2219, 2399, 2594];
const BOUNDARY = [0, 119, 120, 239, 240, 419, 420, 1949, 1950, 2489, 2490, 2549, 2550, 2639, 2640, 2699];
const V2_KEY = [674, 950, 1310, 1510, 1840, 2115, 2420, 2594, 2609, 2610, 2699];
const FRAMES = [...new Set([...MID, ...BOUNDARY, ...V2_KEY])].sort((a, b) => a - b);

console.log(`bundling… (comp=${compId})`);
const serveUrl = await bundle({
  entryPoint,
  onProgress: (p) => {
    if (p >= 100) console.log('bundle done');
  },
});

const composition = await selectComposition({ serveUrl, id: compId });
mkdirSync(outDir, { recursive: true });

let rendered = 0;
let skipped = 0;
for (const frame of FRAMES) {
  const output = join(outDir, `f${String(frame).padStart(4, '0')}.png`);
  if (existsSync(output) && statSync(output).size > 0) {
    skipped += 1;
    continue;
  }
  await renderStill({ composition, frame, output, serveUrl, imageFormat: 'png' });
  rendered += 1;
  console.log(`still frame ${frame} -> ${output}`);
}
console.log(`done: rendered=${rendered} skipped=${skipped} total=${FRAMES.length}`);