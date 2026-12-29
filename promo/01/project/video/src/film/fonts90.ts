// CyreneFilm90 字体加载：与样片 fonts.ts 同一机制（本地 @font-face + delayRender），
// 但等待的字符集覆盖 90 秒全片所有可见文字，冷启动不跳字。
// public/fonts 由 scripts/fetch-fonts.mjs 按 fonts.lock.json 固定版本抓取。

import { cancelRender, continueRender, delayRender, staticFile } from 'remotion';
import { FILM_COPY } from './copy90';
import { SHOTS } from './timeline90';
import { CAPTION_LINES } from './captions90';

export const SERIF_STACK = `"Noto Serif SC","Noto Serif CJK SC",serif`;
export const SANS_STACK = `"Noto Sans SC","Noto Sans CJK SC",sans-serif`;

const handle = delayRender('loading local Noto SC fonts (film90)', {
  timeoutInMilliseconds: 120000,
});

const loadStylesheet = (href: string): Promise<void> => {
  const link = document.createElement('link');
  link.rel = 'stylesheet';
  link.href = href;
  const ready = new Promise<void>((resolve, reject) => {
    link.addEventListener('load', () => resolve(), { once: true });
    link.addEventListener(
      'error',
      () => reject(new Error(`字体样式表加载失败: ${href}`)),
      { once: true },
    );
  });
  document.head.appendChild(link);
  return ready;
};

/** 全片可见字符：文案 + 16 镜旁白 + 字幕行（含标点与拉丁字母）。 */
const copyValues = Object.values(FILM_COPY).join('');
const narration = SHOTS.map((s) => s.narration).join('');
const captionText = CAPTION_LINES.map((c) => c.text).join('');
const ALL_TEXT = `${copyValues}${narration}${captionText}`;

void Promise.all([
  loadStylesheet(staticFile('fonts/noto-serif-sc.css')),
  loadStylesheet(staticFile('fonts/noto-sans-sc.css')),
])
  .then(() =>
    Promise.all([
      document.fonts.load(`400 84px "Noto Serif SC"`, ALL_TEXT),
      document.fonts.load(`400 50px "Noto Sans SC"`, ALL_TEXT),
    ]),
  )
  .then(([serifFaces, sansFaces]) => {
    if (serifFaces.length === 0 || sansFaces.length === 0) {
      throw new Error(
        `Noto SC 字体未匹配到任何字形: serif=${serifFaces.length} sans=${sansFaces.length}`,
      );
    }
  })
  .then(
    () => continueRender(handle),
    (error: unknown) => {
      continueRender(handle);
      cancelRender(error instanceof Error ? error : new Error(String(error)));
    },
  );