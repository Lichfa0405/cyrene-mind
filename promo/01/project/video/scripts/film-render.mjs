// CyreneFilm90 v2 渲染（可断点续跑 + 按镜头分段无损拼接 + 重点片段预览）。
// 用法:
//   npm run film:render                       # review + clean 全片（分段→拼接→核验）
//   npm run film:render -- --comp=review      # 只渲染审片版
//   npm run film:render -- --comp=clean
//   npm run film:render -- --rough            # 640×360 低清粗剪（单次全片）
//   npm run film:render -- --preview          # 三个重点片段预览（20–35、65–83、83–90 秒）
//   npm run film:render -- --preview=20-35    # 单个片段（秒）
// 分段模式：每镜一个 mp4 段（renders/film90-v2-segments/<comp>/shotNN.mp4），
// 已存在且帧数正确的段跳过；全段齐后用 ffmpeg concat 流复制无损拼接，
// 再用 ffprobe -count_frames 核验总帧数 = 2700。
import { bundle } from '@remotion/bundler';
import { renderMedia, selectComposition } from '@remotion/renderer';
import { execFileSync } from 'node:child_process';
import { existsSync, mkdirSync, statSync, writeFileSync, rmSync } from 'node:fs';
import { dirname, join, resolve } from 'node:path';
import { fileURLToPath } from 'node:url';

const here = dirname(fileURLToPath(import.meta.url));
const videoDir = resolve(here, '..');
const repoRoot = resolve(videoDir, '..');
const rendersDir = join(repoRoot, 'renders');
const ffmpeg = join(videoDir, 'node_modules', '@remotion', 'compositor-linux-x64-gnu', 'ffmpeg');
const ffprobe = join(videoDir, 'node_modules', '@remotion', 'compositor-linux-x64-gnu', 'ffprobe');

const args = process.argv.slice(2);
const compArg = args.find((a) => a.startsWith('--comp='));
const previewArg = args.find((a) => a.startsWith('--preview'));
const rough = args.includes('--rough');
const which = compArg ? compArg.slice('--comp='.length) : 'all';

// 16 镜帧区间（与 src/film/timeline90.ts 一致；此处复制避免脚本引 TS）。
const SHOTS = [
  [0, 119], [120, 239], [240, 419], [420, 599], [600, 749], [750, 899], [900, 1049],
  [1050, 1139], [1140, 1409], [1410, 1589], [1590, 1769], [1770, 1949], [1950, 2129],
  [2130, 2309], [2310, 2489], [2490, 2699],
];
const TOTAL = 2700;

/** v2 三个重点片段（秒 → 帧，左闭右开渲染 [start*30, end*30-1]）。 */
const PREVIEWS = [
  { name: 'seg-20-35', startSec: 20, endSec: 35 },
  { name: 'seg-65-83', startSec: 65, endSec: 83 },
  { name: 'seg-83-90', startSec: 83, endSec: 90 },
];

const countFrames = (file) => {
  const out = execFileSync(ffprobe, [
    '-v', 'error', '-count_frames', '-select_streams', 'v:0',
    '-show_entries', 'stream=nb_read_frames', '-of', 'csv=p=0', file,
  ], { encoding: 'utf8' }).trim();
  return Number(out);
};

const verify = (file, expectFrames, label) => {
  const out = execFileSync(ffprobe, [
    '-v', 'error', '-count_frames', '-show_streams', '-show_format', '-of', 'json', file,
  ], { encoding: 'utf8' });
  const info = JSON.parse(out);
  const v = info.streams.find((s) => s.codec_type === 'video');
  const problems = [];
  if (info.streams.length !== 1) problems.push(`流数 ${info.streams.length} ≠ 1（应无音轨）`);
  if (v.width !== 1920 || v.height !== 1080) problems.push(`分辨率 ${v.width}x${v.height}`);
  if (v.r_frame_rate !== '30/1') problems.push(`帧率 ${v.r_frame_rate}`);
  if (v.codec_name !== 'h264') problems.push(`编码 ${v.codec_name}`);
  if (v.pix_fmt !== 'yuv420p') problems.push(`像素格式 ${v.pix_fmt}`);
  const nf = Number(v.nb_read_frames);
  if (nf !== expectFrames) problems.push(`帧数 ${nf} ≠ ${expectFrames}`);
  const dur = Number(info.format.duration);
  if (Math.abs(dur - expectFrames / 30) > 0.05) problems.push(`时长 ${dur}`);
  console.log(`[verify] ${label}: ${problems.length === 0 ? 'OK' : 'FAIL ' + problems.join('; ')}`);
  return problems.length === 0;
};

console.log('bundling…');
const serveUrl = await bundle({
  entryPoint: join(videoDir, 'src', 'index.ts'),
  onProgress: (p) => {
    if (p >= 100) console.log('bundle done');
  },
});

const renderOpts = {
  serveUrl,
  codec: 'h264',
  pixelFormat: 'yuv420p',
  crs: 18,
  imageFormat: 'jpeg',
  concurrency: 2, // 4 核 7GB 容器，保守并发；失败可降为 1
  onProgress: ({ progress }) => {
    if (progress >= 1) console.log('  segment done');
  },
};

/** 分段渲染一个 comp 的全部 16 镜，返回段文件列表。 */
const renderSegments = async (compId, segDir) => {
  const composition = await selectComposition({ serveUrl, id: compId });
  mkdirSync(segDir, { recursive: true });
  const files = [];
  for (let i = 0; i < SHOTS.length; i += 1) {
    const [start, end] = SHOTS[i];
    const file = join(segDir, `shot${String(i + 1).padStart(2, '0')}.mp4`);
    files.push(file);
    const expect = end - start + 1;
    if (existsSync(file) && statSync(file).size > 0) {
      const nf = countFrames(file);
      if (nf === expect) {
        console.log(`shot ${i + 1}: 已存在且帧数正确（${nf}），跳过`);
        continue;
      }
      console.log(`shot ${i + 1}: 帧数不符（${nf}≠${expect}），重渲`);
      rmSync(file, { force: true });
    }
    console.log(`shot ${i + 1}: 渲染帧 ${start}–${end}（${expect} 帧）`);
    await renderMedia({
      ...renderOpts,
      composition,
      outputLocation: file,
      frameRange: [start, end],
    });
    const nf = countFrames(file);
    if (nf !== expect) throw new Error(`shot ${i + 1} 帧数 ${nf} ≠ ${expect}`);
  }
  return files;
};

/** ffmpeg concat 流复制拼接 + 核验。 */
const concatAndVerify = (files, output, label) => {
  const listPath = `${output}.txt`;
  writeFileSync(listPath, files.map((f) => `file '${f}'`).join('\n') + '\n');
  execFileSync(ffmpeg, [
    '-y', '-f', 'concat', '-safe', '0', '-i', listPath,
    '-c', 'copy', '-movflags', '+faststart', output,
  ], { stdio: 'inherit' });
  rmSync(listPath, { force: true });
  const ok = verify(output, TOTAL, label);
  if (!ok) throw new Error(`${label} 核验未通过`);
};

if (rough) {
  // 低清粗剪：640×360 单次全片（Rough 合成内部缩放）。
  const output = join(rendersDir, 'film90-v2-rough.mp4');
  mkdirSync(rendersDir, { recursive: true });
  const composition = await selectComposition({ serveUrl, id: 'CyreneFilm90Rough' });
  console.log(`rendering rough cut -> ${output}`);
  await renderMedia({
    ...renderOpts,
    composition,
    outputLocation: output,
    crs: 28,
    concurrency: 4,
  });
  const out = execFileSync(ffprobe, [
    '-v', 'error', '-count_frames', '-select_streams', 'v:0',
    '-show_entries', 'stream=nb_read_frames,width,height', '-of', 'csv=p=0', output,
  ], { encoding: 'utf8' }).trim();
  console.log(`rough cut done: ${out}`);
} else if (previewArg) {
  // 重点片段预览：从 CyreneFilm90Review 渲染指定秒区间。
  const requested = previewArg.includes('=') ? previewArg.split('=')[1] : 'all';
  const targets = requested === 'all' ? PREVIEWS : PREVIEWS.filter((p) => p.name === `seg-${requested}`);
  if (targets.length === 0) throw new Error(`未知片段 ${requested}`);
  mkdirSync(join(rendersDir, 'film90-v2-previews'), { recursive: true });
  const composition = await selectComposition({ serveUrl, id: 'CyreneFilm90Review' });
  for (const p of targets) {
    const start = p.startSec * 30;
    const end = p.endSec * 30 - 1;
    const output = join(rendersDir, 'film90-v2-previews', `film90-v2-${p.name}.mp4`);
    if (existsSync(output) && statSync(output).size > 0) {
      const nf = countFrames(output);
      if (nf === end - start + 1) {
        console.log(`preview ${p.name}: 已存在且帧数正确，跳过`);
        continue;
      }
      rmSync(output, { force: true });
    }
    console.log(`preview ${p.name}: 渲染帧 ${start}–${end}`);
    await renderMedia({
      ...renderOpts,
      composition,
      outputLocation: output,
      frameRange: [start, end],
    });
    verify(output, end - start + 1, `preview ${p.name}`);
  }
} else {
  const targets = which === 'all' ? ['review', 'clean'] : [which];
  for (const t of targets) {
    const compId = t === 'review' ? 'CyreneFilm90Review' : 'CyreneFilm90Clean';
    const output = join(rendersDir, t === 'review' ? 'film90-v2-review.mp4' : 'film90-v2-clean.mp4');
    const segDir = join(rendersDir, 'film90-v2-segments', t);
    mkdirSync(rendersDir, { recursive: true });
    console.log(`\n=== ${compId} -> ${output} ===`);
    const files = await renderSegments(compId, segDir);
    concatAndVerify(files, output, t);
  }
}
console.log('all done');