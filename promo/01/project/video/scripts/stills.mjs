// 输出导演稿指定的四张静帧到仓库根目录 renders/。
// 用法: npm run stills
import { bundle } from '@remotion/bundler';
import { renderStill, selectComposition } from '@remotion/renderer';
import { mkdirSync } from 'node:fs';
import { dirname, join, resolve } from 'node:path';
import { fileURLToPath } from 'node:url';

const here = dirname(fileURLToPath(import.meta.url));
const entryPoint = resolve(here, '..', 'src', 'index.ts');
const rendersDir = resolve(here, '..', '..', 'renders');

const FRAMES = [60, 201, 330, 408];

console.log('bundling…');
const serveUrl = await bundle({
  entryPoint,
  onProgress: (progress) => {
    if (progress >= 100) console.log('bundle done');
  },
});

const composition = await selectComposition({
  serveUrl,
  id: 'CyreneTeaser',
});

mkdirSync(rendersDir, { recursive: true });

for (const frame of FRAMES) {
  const output = join(rendersDir, `${frame}.png`);
  await renderStill({ composition, frame, output, serveUrl, imageFormat: 'png' });
  console.log(`still frame ${frame} -> ${output}`);
}
