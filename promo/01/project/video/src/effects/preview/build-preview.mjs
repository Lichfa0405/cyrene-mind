/**
 * 生成 MemoryRipple 独立预览页。
 *
 * 运行：node video/src/effects/preview/build-preview.mjs
 * 产物：video/src/effects/preview/index.html（自包含，可直接双击打开）
 *
 * 只使用 Node 内置能力：读取 memoryRippleCore.ts，剥离类型后与 player.js、
 * assets/brand/sky.svg 一起内联进一个 HTML 文件，不引入任何依赖。
 * 需要 Node.js ≥ 22.13（node:module 的 stripTypeScriptTypes）。
 */
import { readFileSync, writeFileSync } from "node:fs";
import { dirname, join } from "node:path";
import { fileURLToPath } from "node:url";
import { stripTypeScriptTypes } from "node:module";

const here = dirname(fileURLToPath(import.meta.url));
const effectsDir = join(here, "..");
const repoRoot = join(effectsDir, "..", "..", "..");

const corePath = join(effectsDir, "memoryRippleCore.ts");
const playerPath = join(here, "player.js");
const skyPath = join(repoRoot, "assets", "brand", "sky.svg");
const outputPath = join(here, "index.html");

const stripExports = (source) => {
  const stripped = source.replace(/^export /gm, "");
  if (/^export /m.test(stripped)) {
    throw new Error("memoryRippleCore.ts 存在无法处理的 export 写法，请保持行首 export function/const/type。");
  }
  return stripped;
};

const coreJs = stripExports(
  stripTypeScriptTypes(readFileSync(corePath, "utf8"), { mode: "strip" }),
);
const playerJs = readFileSync(playerPath, "utf8");
const skySvg = readFileSync(skyPath, "utf8").trim();

const html = `<!doctype html>
<html lang="zh-CN">
<head>
<meta charset="utf-8" />
<meta name="viewport" content="width=device-width, initial-scale=1" />
<title>MemoryRipple · 记忆星与水纹预览</title>
<style>
  :root {
    color-scheme: dark;
    --night: #070d22;
    --lake: #1c335c;
    --text: #f8f6ff;
    --ice: #a9cdff;
    --memory: #ffb9d9;
    --panel: #0b1226;
    --line: rgba(169, 205, 255, 0.22);
  }
  * { box-sizing: border-box; }
  html, body { height: 100%; }
  body {
    margin: 0;
    background: radial-gradient(120% 90% at 50% 10%, #0d1730 0%, #05070f 70%);
    color: var(--text);
    font-family: "Noto Sans CJK SC", "PingFang SC", "Microsoft YaHei", system-ui, sans-serif;
    display: flex;
    flex-direction: column;
    min-height: 100vh;
  }
  header {
    display: flex;
    flex-wrap: wrap;
    gap: 8px 24px;
    align-items: baseline;
    justify-content: space-between;
    padding: 14px 22px 10px;
    border-bottom: 1px solid var(--line);
  }
  header h1 {
    margin: 0;
    font-size: 17px;
    font-weight: 600;
    letter-spacing: 0.04em;
  }
  header h1 em { color: var(--memory); font-style: normal; }
  header p { margin: 0; font-size: 12px; color: var(--ice); opacity: 0.85; }
  main {
    flex: 1;
    display: grid;
    grid-template-columns: minmax(0, 1fr) 330px;
    gap: 16px;
    padding: 16px 22px 22px;
    min-height: 0;
  }
  #viewport {
    position: relative;
    min-height: 320px;
    border: 1px solid var(--line);
    border-radius: 10px;
    overflow: hidden;
    background: #02040a;
  }
  #stage {
    position: absolute;
    left: 50%;
    top: 50%;
    width: 1920px;
    height: 1080px;
    transform-origin: center;
    box-shadow: 0 24px 80px rgba(0, 0, 0, 0.55);
  }
  #stage > * { position: absolute; inset: 0; width: 1920px; height: 1080px; }
  #sky svg { display: block; width: 1920px; height: 1080px; }
  #guides { pointer-events: none; }
  #fx { pointer-events: none; }
  #panel {
    display: flex;
    flex-direction: column;
    gap: 12px;
    min-height: 0;
    overflow: auto;
  }
  .group {
    background: var(--panel);
    border: 1px solid var(--line);
    border-radius: 10px;
    padding: 12px 14px;
  }
  .group h2 {
    margin: 0 0 8px;
    font-size: 11px;
    font-weight: 600;
    letter-spacing: 0.16em;
    text-transform: uppercase;
    color: var(--ice);
    opacity: 0.75;
  }
  .transport { display: flex; align-items: center; gap: 10px; }
  .transport input[type="range"] { flex: 1; accent-color: var(--memory); }
  .transport label { display: flex; align-items: center; gap: 6px; font-size: 12px; color: var(--ice); }
  .transport input[type="number"] {
    width: 64px;
    background: #060b18;
    color: var(--text);
    border: 1px solid var(--line);
    border-radius: 6px;
    padding: 5px 6px;
  }
  button {
    font: inherit;
    font-size: 12px;
    color: var(--text);
    background: #121c36;
    border: 1px solid var(--line);
    border-radius: 6px;
    padding: 6px 10px;
    cursor: pointer;
  }
  button:hover { border-color: var(--ice); }
  button[data-frame] { padding: 4px 8px; font-variant-numeric: tabular-nums; }
  #play { min-width: 92px; }
  #play[aria-pressed="true"] { background: #2a1830; border-color: var(--memory); color: var(--memory); }
  .chips { display: flex; flex-wrap: wrap; gap: 6px; }
  .toggles { display: grid; grid-template-columns: 1fr 1fr; gap: 6px 12px; font-size: 12px; }
  .toggles label { display: flex; align-items: center; gap: 7px; color: var(--ice); cursor: pointer; }
  .toggles input { accent-color: var(--memory); }
  #readout { font-variant-numeric: tabular-nums; }
  #readout .row {
    display: flex;
    align-items: baseline;
    gap: 8px;
    font-size: 12px;
    line-height: 1.9;
    color: var(--ice);
  }
  #readout .row strong { color: var(--text); font-weight: 600; min-width: 150px; }
  #readout .row span:last-child { opacity: 0.7; }
  table { width: 100%; border-collapse: collapse; font-size: 11.5px; }
  th, td { text-align: left; padding: 4px 2px; border-bottom: 1px dashed rgba(169, 205, 255, 0.14); }
  th { color: var(--ice); font-weight: 600; }
  td:first-child { color: var(--memory); font-variant-numeric: tabular-nums; width: 44px; }
  td:last-child { color: var(--text); opacity: 0.85; }
  .footnote { font-size: 11px; color: var(--ice); opacity: 0.65; line-height: 1.7; }
  body.clean header, body.clean #panel { display: none; }
  body.clean main { display: block; padding: 0; }
  body.clean #viewport { border: 0; border-radius: 0; min-height: 100vh; height: 100vh; }
  @media (max-width: 1080px) {
    main { grid-template-columns: 1fr; }
    #panel { max-height: 46vh; }
  }
</style>
</head>
<body>
<header>
  <div>
    <h1>MemoryRipple · <em>记忆星与水纹</em></h1>
    <p>1920×1080 · 30 fps · 450 帧 · seed 405 · 逐帧纯函数渲染 · 与主工程共用同一份 memoryRippleCore.ts</p>
  </div>
  <p>空格播放 / 暂停 · ← → 逐帧 · 点击画面播放 · 地址栏 <code>#201</code> 直达帧</p>
</header>
<main>
  <section id="viewport">
    <div id="stage">
      <div id="sky">${skySvg}</div>
      <svg id="guides" viewBox="0 0 1920 1080" xmlns="http://www.w3.org/2000/svg" style="display:none">
        <g fill="none" stroke="#A9CDFF" stroke-width="1.5" stroke-dasharray="7 9" opacity="0.55">
          <rect x="297" y="341" width="1326" height="305" rx="42" />
          <rect x="500" y="430" width="920" height="160" rx="10" />
        </g>
        <g stroke="#FFB9D9" stroke-width="1.5" opacity="0.85">
          <path d="M936 646h48M960 622v48" />
          <path d="M936 768h48M960 744v48" />
          <path d="M557 493h48M581 469v48" />
        </g>
        <g font-family="monospace" font-size="19" fill="#A9CDFF" opacity="0.85">
          <text x="305" y="326">消息框 297,341 · 1326×305</text>
          <text x="508" y="416">组合标 500,430 · 920×160</text>
          <text x="1004" y="640">星位 960,646</text>
          <text x="1004" y="812">波心 960,768</text>
          <text x="620" y="486">标志星 581,493</text>
        </g>
      </svg>
      <svg id="fx" viewBox="0 0 1920 1080" xmlns="http://www.w3.org/2000/svg"></svg>
    </div>
  </section>
  <aside id="panel">
    <div class="group">
      <h2>时间轴</h2>
      <div class="transport">
        <button id="play" aria-pressed="false">▶ 播放</button>
        <input id="frame-slider" type="range" min="0" max="449" step="1" value="0" />
        <label>帧 <input id="frame-input" type="number" min="0" max="449" value="0" /></label>
      </div>
    </div>
    <div class="group">
      <h2>关键帧</h2>
      <div class="chips">
        <button data-frame="0">0</button>
        <button data-frame="60">60</button>
        <button data-frame="96">96</button>
        <button data-frame="120">120</button>
        <button data-frame="201">201</button>
        <button data-frame="245">245</button>
        <button data-frame="270">270</button>
        <button data-frame="299">299</button>
        <button data-frame="330">330</button>
        <button data-frame="359">359</button>
        <button data-frame="408">408</button>
      </div>
    </div>
    <div class="group">
      <h2>图层</h2>
      <div class="toggles">
        <label><input type="checkbox" data-layer="sky" checked /> 深夜底图</label>
        <label><input type="checkbox" data-layer="guides" /> 构图参考线</label>
        <label><input type="checkbox" data-layer="star" checked /> 星点与光晕</label>
        <label><input type="checkbox" data-layer="rings" checked /> 水纹</label>
        <label><input type="checkbox" data-layer="particles" checked /> 星屑粒子</label>
      </div>
    </div>
    <div class="group">
      <h2>当前帧</h2>
      <div id="readout"></div>
    </div>
    <div class="group">
      <h2>导演稿核对点</h2>
      <table>
        <thead><tr><th>帧</th><th>应为</th></tr></thead>
        <tbody>
          <tr><td>60</td><td>星点 (960,646)，亮度 1，无水纹</td></tr>
          <tr><td>120</td><td>星点 (960,768)，水纹半径 0，透明度 0</td></tr>
          <tr><td>201</td><td>水纹 685，四圈比例 1 / 0.73 / 0.42 / 0.18</td></tr>
          <tr><td>299</td><td>星点 (581,493)，亮度 0</td></tr>
          <tr><td>330</td><td>水纹 273，四圈满透明度</td></tr>
          <tr><td>359</td><td>水纹归零，组件完全透明</td></tr>
        </tbody>
      </table>
    </div>
    <p class="footnote">
      预览由 build-preview.mjs 生成，内联 assets/brand/sky.svg 作为底图。
      核对帧值请运行 <code>node --test video/src/effects/MemoryRipple.test.mjs</code>。
      加 <code>?clean=1</code> 可隐藏界面，仅保留 1920×1080 画面。
    </p>
  </aside>
</main>
<script type="module">
${coreJs}
${playerJs}
</script>
</body>
</html>
`;

writeFileSync(outputPath, html, "utf8");
console.log(`已生成 ${outputPath}`);
console.log(`体积 ${(Buffer.byteLength(html, "utf8") / 1024).toFixed(1)} KB`);
