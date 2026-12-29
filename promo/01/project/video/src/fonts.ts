// 字体加载：public/fonts/ 下由 scripts/fetch-fonts.mjs 固定版本抓取的本地 @font-face。
// 用 delayRender 阻塞渲染直到正片所需的全部字形就绪，保证冷启动不跳字。
// 品牌规范使用 Noto Serif/Sans CJK SC Regular；Google Fonts 发布名为 Noto Serif/Sans SC。
import { cancelRender, continueRender, delayRender, staticFile } from 'remotion';
import { COPY } from './copy';

export const SERIF_STACK = `"Noto Serif SC","Noto Serif CJK SC",serif`;
export const SANS_STACK = `"Noto Sans SC","Noto Sans CJK SC",sans-serif`;

const handle = delayRender('loading local Noto SC fonts', {
  timeoutInMilliseconds: 120000,
});

/**
 * 插入字体样式表并等待加载。
 * 先在元素上注册好 load/error 监听、再插入 DOM：若样式表命中缓存，
 * load 事件可能在插入后立即派发，插入后才挂监听会漏掉事件造成挂起（竞态）。
 */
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

// 正片全部可见字符：按 unicode-range 只会拉取覆盖这些字形的分片。
const ALL_TEXT = `${COPY.question}${COPY.reply}${COPY.tagline}${COPY.label}`;

void Promise.all([
  loadStylesheet(staticFile('fonts/noto-serif-sc.css')),
  loadStylesheet(staticFile('fonts/noto-sans-sc.css')),
])
  .then(() =>
    // 两份样式表就绪后并行匹配字形；缺一份都视为失败，宁可报错也不渲染缺字帧。
    Promise.all([
      document.fonts.load(`400 70px "Noto Serif SC"`, ALL_TEXT),
      document.fonts.load(`400 32px "Noto Sans SC"`, ALL_TEXT),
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
      // 加载失败明确终止渲染：先释放 delayRender 句柄，再以原始错误取消渲染。
      continueRender(handle);
      cancelRender(error instanceof Error ? error : new Error(String(error)));
    },
  );
