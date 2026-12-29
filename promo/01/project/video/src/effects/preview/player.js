/*
 * MemoryRipple 独立预览播放器。
 * 本文件由 build-preview.mjs 内联进 index.html，不能直接在浏览器中打开。
 * 运行时依赖同作用域内的 memoryRipple 核心（memoryRippleCore.ts 剥离类型后的代码）。
 */
const SEED = 405;
const TOTAL_FRAMES = 450;
const FPS = 30;

const stage = document.getElementById("stage");
const fx = document.getElementById("fx");
const sky = document.getElementById("sky");
const guides = document.getElementById("guides");
const viewport = document.getElementById("viewport");
const slider = document.getElementById("frame-slider");
const frameInput = document.getElementById("frame-input");
const playButton = document.getElementById("play");
const readout = document.getElementById("readout");

const layers = { sky: true, guides: false, star: true, rings: true, particles: true };
let frame = 0;
let playing = false;
let lastTime = 0;
let carry = 0;
let rafId = 0;

const clampFrame = (value) => Math.max(0, Math.min(TOTAL_FRAMES - 1, value));

function readFrameFromHash() {
  const raw = window.location.hash.replace(/^#/, "").replace(/^frame=/, "");
  const value = Number.parseInt(raw, 10);
  return Number.isFinite(value) ? clampFrame(value) : 0;
}

function render() {
  fx.innerHTML = memoryRippleMarkup(frame, SEED, {
    star: layers.star,
    rings: layers.rings,
    particles: layers.particles,
  });
  const scene = buildMemoryRippleScene(frame, SEED);
  const radius = rippleRadiusAt(frame);
  const fade = rippleOpacityAt(frame);
  const rings = scene.rings.filter((ring) => ring.opacity > 0.0005 && ring.rx > 0.05);

  readout.innerHTML = [
    `<div class="row"><span>帧</span><strong>${frame}</strong><span>/ ${TOTAL_FRAMES - 1}</span></div>`,
    `<div class="row"><span>星点</span><strong>${scene.star.opacity > 0 ? `(${scene.star.x.toFixed(1)}, ${scene.star.y.toFixed(1)})` : "—"}</strong><span>亮度 ${scene.star.opacity.toFixed(2)}</span></div>`,
    `<div class="row"><span>水纹</span><strong>${radius > 0 ? radius.toFixed(1) : "0"}</strong><span>系数 ${fade.toFixed(2)} · ${rings.length} 圈</span></div>`,
    `<div class="row"><span>星屑</span><strong>${scene.particles.filter((p) => p.opacity > 0.0005).length}</strong><span>seed ${SEED}</span></div>`,
  ].join("");

  slider.value = String(frame);
  frameInput.value = String(frame);
  try {
    window.history.replaceState(null, "", `#${frame}`);
  } catch (error) {
    /* file:// 下部分浏览器不允许改写历史，忽略即可 */
  }
}

function setFrame(next) {
  frame = clampFrame(Math.round(next));
  render();
}

function tick(now) {
  if (!playing) return;
  if (!lastTime) lastTime = now;
  const delta = Math.min(now - lastTime, 120);
  lastTime = now;
  carry += (delta * FPS) / 1000;
  const steps = Math.floor(carry);
  if (steps > 0) {
    carry -= steps;
    frame = (frame + steps) % TOTAL_FRAMES;
    render();
  }
  rafId = window.requestAnimationFrame(tick);
}

function setPlaying(next) {
  playing = next;
  playButton.textContent = playing ? "❚❚ 暂停" : "▶ 播放";
  playButton.setAttribute("aria-pressed", String(playing));
  lastTime = 0;
  carry = 0;
  if (playing) {
    rafId = window.requestAnimationFrame(tick);
  } else {
    window.cancelAnimationFrame(rafId);
  }
}

function fitStage() {
  const rect = viewport.getBoundingClientRect();
  const scale = Math.min(rect.width / 1920, rect.height / 1080);
  stage.style.transform = `translate(-50%, -50%) scale(${scale})`;
}

playButton.addEventListener("click", () => setPlaying(!playing));
stage.addEventListener("click", () => setPlaying(!playing));

slider.addEventListener("input", (event) => {
  setPlaying(false);
  setFrame(Number(event.target.value));
});

frameInput.addEventListener("change", (event) => {
  setPlaying(false);
  setFrame(Number(event.target.value));
});

for (const button of document.querySelectorAll("[data-frame]")) {
  button.addEventListener("click", () => {
    setPlaying(false);
    setFrame(Number(button.dataset.frame));
  });
}

for (const toggle of document.querySelectorAll("[data-layer]")) {
  toggle.addEventListener("change", () => {
    layers[toggle.dataset.layer] = toggle.checked;
    if (toggle.dataset.layer === "sky") {
      sky.style.display = toggle.checked ? "" : "none";
    }
    if (toggle.dataset.layer === "guides") {
      guides.style.display = toggle.checked ? "" : "none";
    }
    render();
  });
}

window.addEventListener("keydown", (event) => {
  if (event.target instanceof HTMLInputElement) return;
  if (event.code === "Space") {
    event.preventDefault();
    setPlaying(!playing);
  } else if (event.code === "ArrowLeft") {
    setPlaying(false);
    setFrame(frame - 1);
  } else if (event.code === "ArrowRight") {
    setPlaying(false);
    setFrame(frame + 1);
  } else if (event.code === "Home") {
    setPlaying(false);
    setFrame(0);
  } else if (event.code === "End") {
    setPlaying(false);
    setFrame(TOTAL_FRAMES - 1);
  }
});

window.addEventListener("hashchange", () => {
  setPlaying(false);
  setFrame(readFrameFromHash());
});

new ResizeObserver(fitStage).observe(viewport);

if (window.location.search.includes("clean")) {
  document.body.classList.add("clean");
}

fitStage();
setFrame(readFrameFromHash());
