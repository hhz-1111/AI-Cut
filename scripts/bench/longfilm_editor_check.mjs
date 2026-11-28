/**
 * EP-09 10 分钟工程的编辑器头测：headless Edge + CDP（复用 coop_coep_cdp.mjs）。
 *
 * 量什么：打开工程耗时、播放 60s 的 fps/长任务/JS 堆、时间轴拖动 100 次、
 * 切行 50 次、三档画质各切一次、连续开关工程 10 次、WebGL2 不可用回 2D。
 *
 * 为什么在页面里量：CDP 的 Input.dispatchMouseEvent 和页面工作队列不同步，
 * 拿不到"这次拖动到画面更新"的延迟；改成页面里 dispatch PointerEvent + 等两帧，
 * 多出来的只是合成器一帧的固定误差，比跨进程时间可靠。
 *
 * 用法（由 bench_longfilm_10min.py 调用）：
 *   node scripts/bench/longfilm_editor_check.mjs --project=prj_xxx --out=workspace/reports/longfilm_10min
 */

import { spawn, spawnSync } from "node:child_process";
import { mkdirSync, mkdtempSync, rmSync, writeFileSync } from "node:fs";
import { tmpdir } from "node:os";
import path from "node:path";

import { exposePage, launchEdge, sleep } from "./coop_coep_cdp.mjs";

const ROOT = process.cwd();
const args = process.argv.slice(2);
const argOf = (name, fallback) => (args.find((item) => item.startsWith(`--${name}=`))
  || `--${name}=${fallback}`).split("=")[1];
const PROJECT = argOf("project", "");
const OUT = argOf("out", "workspace/reports/longfilm_10min");
const PYTHON = path.join(ROOT, ".venv", "Scripts", "python.exe");

// ---------- 服务端 ----------

async function startServer() {
  const port = 8200 + Math.floor(Math.random() * 300);
  const child = spawn(PYTHON, ["-m", "uvicorn", "server.api.web:create_web_app",
    "--factory", "--port", String(port), "--app-dir", "apps"],
  { cwd: ROOT, stdio: "ignore" });
  const base = `http://127.0.0.1:${port}`;
  const deadline = Date.now() + 90000;
  while (Date.now() < deadline) {
    try {
      const health = await fetch(`${base}/api/system/health`);
      if (health.ok) return { child, base };
    } catch { /* 端口还没起来，下一轮 */ }
    await sleep(400);
  }
  throw new Error(`服务 ${base} 90s 没起来`);
}

function stopServer(server) {
  if (server?.child) spawnSync("taskkill", ["/PID", String(server.child.pid), "/T", "/F"],
    { stdio: "ignore" });
}

// ---------- 页面内测量 ----------

const READY = `(() => {
  const rows = document.querySelectorAll('.ed-sub-row').length;
  const video = document.querySelector('video');
  return { rows, ready: !!video && video.readyState >= 1,
    canvases: document.querySelectorAll('canvas').length,
    rootChildren: document.querySelector('#root')?.children.length || 0 };
})()`;

async function waitReady(browser, sessionId, timeoutMs = 120000) {
  const started = Date.now();
  while (Date.now() - started < timeoutMs) {
    const state = await evaluate(browser, sessionId, READY);
    if (state.ready && state.rows > 0) return { ...state, openMs: Date.now() - started };
    await sleep(500);
  }
  throw new Error("编辑器 120s 内没就绪（检查工程/字幕行/视频）");
}

/** 等页面满足条件（字符串表达式返回 true）；用于"切走再切回"时确认已离开编辑页。 */
async function waitUntil(browser, sessionId, expression, timeoutMs = 60000) {
  const started = Date.now();
  while (Date.now() - started < timeoutMs) {
    if (await evaluate(browser, sessionId, expression)) return Date.now() - started;
    await sleep(300);
  }
  throw new Error(`等页面条件超时：${expression}`);
}

const PLAY_START = (seconds) => `(() => {
  const video = document.querySelector('video');
  if (!video) return { error: 'no video' };
  const state = { seconds: ${seconds}, frames: 0, tasks: [], heap0: null, heap1: null,
    started: performance.now(), wall: 0, done: false, advanced: 0, before: video.currentTime,
    error: null, observer: null };
  state.heap0 = performance.memory ? performance.memory.usedJSHeapSize : null;
  try {
    state.observer = new PerformanceObserver((list) => {
      for (const entry of list.getEntries()) state.tasks.push(entry.duration);
    });
    state.observer.observe({ type: 'longtask', buffered: false });
  } catch (error) { state.error = 'longtask observer 不可用: ' + error; }
  const tick = () => { if (state.done) return; state.frames += 1; requestAnimationFrame(tick); };
  requestAnimationFrame(tick);
  video.muted = true;
  window.__lfPlay = state;
  video.play().then(() => {
    setTimeout(() => {
      state.done = true;
      state.wall = (performance.now() - state.started) / 1000;
      state.advanced = +(video.currentTime - state.before).toFixed(2);
      video.pause();
      try { state.observer.disconnect(); } catch (error) { /* 已断开 */ }
      state.heap1 = performance.memory ? performance.memory.usedJSHeapSize : null;
    }, ${seconds} * 1000);
  }).catch((error) => { state.error = String(error); state.done = true; });
  return { started: true };
})()`;

const PLAY_READ = `(() => {
  const s = window.__lfPlay;
  if (!s || !s.done) return { done: false, frames: s ? s.frames : 0 };
  const tasks = [...s.tasks].sort((a, b) => a - b);
  return { done: true, seconds: s.seconds, wall: +s.wall.toFixed(2), frames: s.frames,
    fps: +(s.frames / s.wall).toFixed(1), advanced: s.advanced,
    longTaskCount: tasks.length,
    longTaskTotalMs: +tasks.reduce((sum, value) => sum + value, 0).toFixed(1),
    longTaskWorstMs: +(tasks[tasks.length - 1] || 0).toFixed(1),
    heapBeforeMb: s.heap0 ? +(s.heap0 / 1048576).toFixed(1) : null,
    heapAfterMb: s.heap1 ? +(s.heap1 / 1048576).toFixed(1) : null, error: s.error };
})()`;

const DRAGS = (count) => `(async () => {
  const track = document.querySelector('.ed-tl-track');
  if (!track) return { error: '.ed-tl-track 不存在' };
  const rect = track.getBoundingClientRect();
  const times = [];
  const fire = (type, x, y) => track.dispatchEvent(new PointerEvent(type, {
    bubbles: true, cancelable: true, clientX: x, clientY: y, pointerId: 1,
    pointerType: 'mouse', isPrimary: true, button: 0,
    buttons: type === 'pointerup' ? 0 : 1,
  }));
  await new Promise((resolve) => requestAnimationFrame(() => resolve()));
  for (let index = 0; index < ${count}; index += 1) {
    const x = rect.left + 8 + ((index % 17) / 16) * Math.max(rect.width - 16, 16);
    const y = rect.top + rect.height / 2;
    const started = performance.now();
    fire('pointerdown', x, y);
    for (let step = 1; step <= 5; step += 1) fire('pointermove', x + step * 3, y);
    fire('pointerup', x + 15, y);
    await new Promise((resolve) => requestAnimationFrame(() => requestAnimationFrame(() => resolve())));
    times.push(performance.now() - started);
  }
  times.sort((a, b) => a - b);
  const pick = (ratio) => +times[Math.min(times.length - 1, Math.floor(times.length * ratio))].toFixed(1);
  return { count: ${count}, medianMs: pick(0.5), p95Ms: pick(0.95),
    worstMs: +times[times.length - 1].toFixed(1) };
})()`;

const CLICKS = (count) => `(async () => {
  const rows = [...document.querySelectorAll('.ed-sub-row')];
  if (!rows.length) return { error: '.ed-sub-row 不存在' };
  const times = [];
  for (let index = 0; index < ${count}; index += 1) {
    const row = rows[index % rows.length];
    const started = performance.now();
    row.click();
    await new Promise((resolve) => requestAnimationFrame(() => requestAnimationFrame(() => resolve())));
    times.push(performance.now() - started);
  }
  times.sort((a, b) => a - b);
  const pick = (ratio) => +times[Math.min(times.length - 1, Math.floor(times.length * ratio))].toFixed(1);
  return { count: ${count}, rows: rows.length, medianMs: pick(0.5), p95Ms: pick(0.95),
    worstMs: +times[times.length - 1].toFixed(1) };
})()`;

const QUALITY_SET = (value) => `(() => {
  const select = document.querySelector('.ed-quality select');
  if (!select) return { error: '.ed-quality select 不存在' };
  window.__lfQuality = {
    baseline: performance.getEntriesByType('resource')
      .filter((entry) => entry.name.includes('/preview')).length,
    dims: [...document.querySelectorAll('.ed-ass-canvas, .ed-tex-canvas')]
      .map((canvas) => canvas.width + 'x' + canvas.height).join(','),
    started: performance.now(),
  };
  select.value = String(${value});
  select.dispatchEvent(new Event('change', { bubbles: true }));
  return { ok: true };
})()`;

const QUALITY_POLL = (value) => `(() => {
  const state = window.__lfQuality;
  if (!state) return { readyMs: null };
  const video = document.querySelector('video');
  const src = (video && (video.currentSrc || video.src)) || '';
  // 切档最硬的证据是视频源 URL 里的 profile 变了（预览代理三档 / 1080p 原文件直通）
  const matched = src.includes('profile=${value}p');
  const count = performance.getEntriesByType('resource')
    .filter((entry) => entry.name.includes('/preview')).length;
  const dims = [...document.querySelectorAll('.ed-ass-canvas, .ed-tex-canvas')]
    .map((canvas) => canvas.width + 'x' + canvas.height).join(',');
  if (matched || count > state.baseline || dims !== state.dims) {
    return { readyMs: +(performance.now() - state.started).toFixed(0), dims,
             videoSrc: src.slice(-90) };
  }
  return { readyMs: null };
})()`;

async function waitPlayback(browser, sessionId, seconds) {
  await evaluate(browser, sessionId, PLAY_START(seconds));
  const deadline = Date.now() + (seconds + 30) * 1000;
  while (Date.now() < deadline) {
    await sleep(2000);
    const state = await evaluate(browser, sessionId, PLAY_READ);
    if (state.done) return state;
  }
  throw new Error(`播放 ${seconds}s 没在 ${seconds + 30}s 内报完成`);
}

async function switchQuality(browser, sessionId) {
  const tiers = [];
  for (const quality of [540, 720, 1080]) {
    const set = await evaluate(browser, sessionId, QUALITY_SET(quality));
    if (set.error) return { error: set.error };
    const deadline = Date.now() + 60000;
    let readyMs = null;
    let dims = null;
    let videoSrc = null;
    while (Date.now() < deadline) {
      await sleep(200);
      const poll = await evaluate(browser, sessionId, QUALITY_POLL(quality));
      if (poll.readyMs !== null) {
        readyMs = poll.readyMs; dims = poll.dims; videoSrc = poll.videoSrc; break;
      }
    }
    tiers.push({ quality, readyMs, dims, videoSrc });
  }
  return { tiers };
}

async function evaluate(browser, sessionId, expression) {
  const result = await browser.send("Runtime.evaluate",
    { expression, awaitPromise: true, returnByValue: true }, sessionId);
  if (result.exceptionDetails) {
    throw new Error(result.exceptionDetails.exception?.description || "页面求值抛异常");
  }
  return result.result?.value;
}

// ---------- 浏览器用例 ----------

async function openEditor(browser, sessionId, base) {
  await browser.send("Page.navigate", { url: `${base}/#/p/${PROJECT}/edit` }, sessionId);
  return waitReady(browser, sessionId);
}

/** 关浏览器并尽力删 profile：Edge 退出会晚一点，删不掉就留在 TEMP，不让压测失败。 */
function closeEdge(edge, profile) {
  spawnSync("taskkill", ["/PID", String(edge.child.pid), "/T", "/F"], { stdio: "ignore" });
  for (let attempt = 0; attempt < 3; attempt += 1) {
    try { rmSync(profile, { recursive: true, force: true }); return; }
    catch { spawnSync("cmd", ["/c", "timeout", "/t", "1"], { stdio: "ignore" }); }
  }
}

async function browserCase(base, mark) {
  const profile = mkdtempSync(path.join(tmpdir(), `longfilm-${mark}-`));
  const edge = await launchEdge(profile);
  const result = {};
  try {
    const state = await exposePage(edge.browser, edge.sessionId);
    const opened = await openEditor(edge.browser, edge.sessionId, base);
    result.open = opened;
    result.playback = await waitPlayback(edge.browser, edge.sessionId, 60);
    result.drag = await evaluate(edge.browser, edge.sessionId, DRAGS(100));
    result.rows = await evaluate(edge.browser, edge.sessionId, CLICKS(50));
    result.quality = await switchQuality(edge.browser, edge.sessionId);
    // 连续开关 10 次：编辑页 ↔ 素材库页
    const opens = [];
    for (let index = 0; index < 10; index += 1) {
      await edge.browser.send("Page.navigate", { url: `${base}/#/library` }, edge.sessionId);
      await waitUntil(edge.browser, edge.sessionId,
        "document.querySelectorAll('.ed-sub-row').length === 0");
      const started = Date.now();
      await openEditor(edge.browser, edge.sessionId, base);
      opens.push(Date.now() - started);
    }
    result.openClose10 = { ms: opens, medianMs: opens.sort((a, b) => a - b)[5],
      worstMs: Math.max(...opens) };
    result.exceptions = state.exceptions.slice(0, 10);
    result.errors = state.errors.slice(0, 10);
    result.responses404 = state.responses404.slice(0, 10);
    result.crashed = !!state.crashed;
  } finally {
    closeEdge(edge, profile);
  }
  return result;
}

/** WebGL2 不可用：导航前把 webgl/webgl2 的 getContext 改成 null，看编辑器是否回 2D 不报错。 */
const NO_WEBGL = `(() => {
  const original = HTMLCanvasElement.prototype.getContext;
  HTMLCanvasElement.prototype.getContext = function patched(type, ...rest) {
    if (String(type).toLowerCase().startsWith('webgl')) return null;
    return original.call(this, type, ...rest);
  };
  return 'patched';
})()`;

async function webglOffCase(base) {
  const profile = mkdtempSync(path.join(tmpdir(), "longfilm-nowebgl-"));
  const edge = await launchEdge(profile);
  const result = {};
  try {
    const state = await exposePage(edge.browser, edge.sessionId);
    await edge.browser.send("Page.addScriptToEvaluateOnNewDocument",
      { source: NO_WEBGL }, edge.sessionId).catch(() => {});
    const opened = await openEditor(edge.browser, edge.sessionId, base);
    result.open = opened;
    result.page = await evaluate(edge.browser, edge.sessionId, `(() => ({
      rows: document.querySelectorAll('.ed-sub-row').length,
      canvases: document.querySelectorAll('canvas').length,
      assCanvas: document.querySelectorAll('.ed-ass-canvas').length,
      compositeSub: document.querySelectorAll('.ed-composite-sub').length,
      texCanvas: document.querySelectorAll('.ed-tex-canvas').length,
      video: (() => { const v = document.querySelector('video');
        return v ? { readyState: v.readyState } : null; })(),
      webgl2: (() => { const c = document.createElement('canvas');
        return !!(c.getContext && c.getContext('webgl2')); })(),
    }))()`);
    result.playback = await evaluate(edge.browser, edge.sessionId, `(async () => {
      const video = document.querySelector('video');
      if (!video) return { error: 'no video' };
      video.muted = true;
      const before = video.currentTime;
      try { await video.play(); } catch (error) { return { error: String(error) }; }
      await new Promise((resolve) => setTimeout(resolve, 1500));
      return { playing: !video.paused, advanced: +(video.currentTime - before).toFixed(2) };
    })()`);
    result.exceptions = state.exceptions.slice(0, 10);
    result.crashed = !!state.crashed;
  } finally {
    closeEdge(edge, profile);
  }
  return result;
}

async function main() {
  if (!PROJECT) throw new Error("缺 --project");
  const server = await startServer();
  const data = { project: PROJECT, base: server.base };
  try {
    data.editor = await browserCase(server.base, "gl");
    data.webglOff = await webglOffCase(server.base);
  } finally {
    stopServer(server);
  }
  const outDir = path.isAbsolute(OUT) ? OUT : path.join(ROOT, OUT);
  mkdirSync(outDir, { recursive: true });
  writeFileSync(path.join(outDir, "editor.json"),
    JSON.stringify(data, null, 2), "utf-8");
  console.log(JSON.stringify({ open: data.editor.open, playback: data.editor.playback,
    drag: data.editor.drag, rows: data.editor.rows, quality: data.editor.quality,
    openClose10: data.editor.openClose10, webglOff: data.webglOff }, null, 2).slice(0, 3000));
}

main().catch((error) => {
  console.error(error.stack || String(error));
  process.exit(1);
});
