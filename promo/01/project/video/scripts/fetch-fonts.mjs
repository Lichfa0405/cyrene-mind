// 固定版本抓取中文字体（Google Fonts）到 public/fonts/，渲染期完全走本地文件。
// 品牌规范要求 Noto Serif/Sans CJK SC Regular，Google Fonts 发布名为 Noto Serif/Sans SC。
//
// 版本固定与离线复用（评审 P1）：
// - 首次运行引导时请求 Google Fonts css2，把解析出的带版本号 woff2 URL、
//   原始 CSS 与 sha256 写入 video/fonts.lock.json（提交入库，确定性拉取凭据）；
// - 之后只要 fonts.lock.json 存在，就只按清单内 URL 补齐缺失分片，不再请求 css2；
// - 清单内分片全部命中（路径存在且 sha256 一致）时完全离线：零网络请求，
//   仅按需重建本地 @font-face CSS。
import { createHash } from 'node:crypto';
import {
  existsSync,
  mkdirSync,
  readFileSync,
  statSync,
  writeFileSync,
} from 'node:fs';
import { dirname, join, resolve } from 'node:path';
import { fileURLToPath } from 'node:url';

const here = dirname(fileURLToPath(import.meta.url));
const videoDir = resolve(here, '..');
const fontsDir = join(videoDir, 'public', 'fonts');
const lockPath = join(videoDir, 'fonts.lock.json');

const CHROME_UA =
  'Mozilla/5.0 (X11; Linux x86_64) AppleWebKit/537.36 (KHTML, like Gecko) Chrome/120.0.0.0 Safari/537.36';

const FAMILIES = [
  { name: 'Noto Serif SC', cssFile: 'noto-serif-sc.css', query: 'family=Noto+Serif+SC:wght@400' },
  { name: 'Noto Sans SC', cssFile: 'noto-sans-sc.css', query: 'family=Noto+Sans+SC:wght@400' },
];

const sha256 = (buf) => createHash('sha256').update(buf).digest('hex');

const fetchText = async (url) => {
  const res = await fetch(url, { headers: { 'User-Agent': CHROME_UA } });
  if (!res.ok) {
    throw new Error(`GET ${url} -> ${res.status}`);
  }
  return res.text();
};

const fetchBuffer = async (url) => {
  const res = await fetch(url, { headers: { 'User-Agent': CHROME_UA } });
  if (!res.ok) {
    throw new Error(`GET ${url} -> ${res.status}`);
  }
  return Buffer.from(await res.arrayBuffer());
};

/** 从 woff2 URL 提取字体版本段（如 v36）。 */
const fontVersionOf = (url) => url.match(/\/(v\d+)\//)?.[1] ?? 'unknown';

/** 把原始 CSS 的远程 woff2 地址改写为 public/fonts 内的本地相对路径。 */
const localizeCss = (cssText, files) => {
  let localized = cssText;
  for (const file of files) {
    localized = localized.replaceAll(file.url, file.path);
  }
  return localized;
};

const ensureLocalCss = (family) => {
  const cssPath = join(fontsDir, family.cssFile);
  writeFileSync(cssPath, `${localizeCss(family.cssText, family.files)}\n`);
  return cssPath;
};

/** 引导：请求 css2，解析 @font-face，下载全部分片，产出锁文件。 */
const bootstrap = async () => {
  const families = [];
  for (const family of FAMILIES) {
    const cssUrl = `https://fonts.googleapis.com/css2?${family.query}&display=swap`;
    const cssText = await fetchText(cssUrl);
    const remoteUrls = [...cssText.matchAll(/url\((https:[^)]+\.woff2)\)/g)].map(
      (m) => m[1],
    );
    if (remoteUrls.length === 0) {
      throw new Error(`css2 返回中没有 woff2 地址：${cssUrl}`);
    }
    const dirName = family.cssFile.replace(/\.css$/, '');
    const files = [];
    for (const url of remoteUrls) {
      const fileName = url.split('/').pop();
      const buf = await fetchBuffer(url);
      mkdirSync(join(fontsDir, dirName), { recursive: true });
      writeFileSync(join(fontsDir, dirName, fileName), buf);
      files.push({ url, path: `${dirName}/${fileName}`, bytes: buf.length, sha256: sha256(buf) });
    }
    families.push({
      name: family.name,
      cssFile: family.cssFile,
      query: family.query,
      cssUrl,
      version: fontVersionOf(remoteUrls[0]),
      cssText,
      files,
    });
    console.log(`bootstrapped ${family.name} ${families.at(-1).version} (${files.length} 分片)`);
  }
  const lock = {
    lockVersion: 1,
    note: '固定版本字体清单：woff2 二进制不入库，凭本清单确定性拉取；重抓请删除本文件。',
    families,
  };
  writeFileSync(lockPath, `${JSON.stringify(lock, null, 2)}\n`);
  return lock;
};

/** 依据锁文件补齐缺失/校验失败的分片；锁存在时不请求 css2。 */
const restore = async (lock) => {
  let downloaded = 0;
  for (const family of lock.families) {
    for (const file of family.files) {
      const localPath = join(fontsDir, file.path);
      const cached =
        existsSync(localPath) &&
        statSync(localPath).size === file.bytes &&
        sha256(readFileSync(localPath)) === file.sha256;
      if (cached) {
        continue;
      }
      const buf = await fetchBuffer(file.url);
      if (sha256(buf) !== file.sha256) {
        throw new Error(`分片校验失败（与 fonts.lock.json 不符）：${file.url}`);
      }
      mkdirSync(dirname(join(fontsDir, file.path)), { recursive: true });
      writeFileSync(localPath, buf);
      downloaded += 1;
      console.log(`restored ${file.path} (${buf.length} bytes)`);
    }
    ensureLocalCss(family);
    console.log(`ready ${family.cssFile} (${family.files.length} @font-face, ${family.version})`);
  }
  return downloaded;
};

/** 完整缓存判定：所有分片路径存在且 sha256 一致。 */
const cacheComplete = (lock) =>
  lock.families.every((family) =>
    family.files.every((file) => {
      const localPath = join(fontsDir, file.path);
      return (
        existsSync(localPath) &&
        statSync(localPath).size === file.bytes &&
        sha256(readFileSync(localPath)) === file.sha256
      );
    }),
  );

mkdirSync(fontsDir, { recursive: true });

if (existsSync(lockPath)) {
  const lock = JSON.parse(readFileSync(lockPath, 'utf-8'));
  if (cacheComplete(lock)) {
    // 离线复用：零网络请求，只确保本地 CSS 存在。
    for (const family of lock.families) {
      const cssPath = join(fontsDir, family.cssFile);
      if (!existsSync(cssPath)) {
        ensureLocalCss(family);
      }
      console.log(`ready ${family.cssFile} (缓存完整，未发起任何网络请求)`);
    }
  } else {
    const downloaded = await restore(lock);
    console.log(`cache incomplete: restored ${downloaded} 分片（未请求 css2，仅清单内 URL）`);
  }
} else {
  const lock = await bootstrap();
  for (const family of lock.families) {
    ensureLocalCss(family);
    console.log(`ready ${family.cssFile} (${family.files.length} @font-face, ${family.version})`);
  }
  console.log(`fonts.lock.json 已生成（${lock.families.length} 个字族），请提交入库`);
}
