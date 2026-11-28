#!/usr/bin/env node
/**
 * snow 材质 WebGL2 手感验证页的 headless 检查。
 *
 * 做法（和 Phase 1 的 `gl_preview_check.mjs` 同套路，但不启 dev server）：
 *   1. 用 `scripts/bench/vite.gl.config.mjs` 把 `debugPreview.ts` 打成 iife 单文件；
 *   2. 读 `apps/web/gl-preview.html`，只把 module script 换成内联 bundle，生成 harness
 *      （同一份 html，markup/CSS 不复制）；
 *   3. headless Edge `--dump-dom` 读页面同步写好的 `<pre id="metrics">` JSON；
 *   4. 三条门禁 + 无 WebGL2 回退 + 2 张截图；失败 exit≠0 并打印差多少。
 *
 * 门禁（Lead 定，别放宽）：
 *   · 渲染器是 WebGL2（页面自报 webgl2=true 且渲染器名非空、无页面内报错）
 *   · 最近 60 次「参数改动→画面更新」中位 ≤16ms、最差 ≤50ms
 *   · FPS ≥50（headless 无 vsync：120 次连续 draw 平均耗时换算，页面内算好）
 * rAF 实测帧率用 CDP 另量一次，是两个口径里的第二个，不入闸。
 *
 * 用法：node scripts/bench/gl_debug_check.mjs
 */

import { spawn, spawnSync } from "node:child_process";
import { createHash } from "node:crypto";
import { existsSync, mkdirSync, mkdtempSync, readFileSync, rmSync, writeFileSync }
  from "node:fs";
import { tmpdir } from "node:os";
import path from "node:path";
import { fileURLToPath, pathToFileURL } from "node:url";

const ROOT = path.resolve(path.dirname(fileURLToPath(import.meta.url)), "../..");
const OUT = path.join(ROOT, "workspace/reports/gl_preview/debug");
const PAGE = path.join(ROOT, "apps/web/gl-preview.html");
const ENTRY = path.join(ROOT, "apps/web/src/preview/gl/debugPreview.ts");
const MARKER = '<script type="module" src="./src/preview/gl/debugPreview.ts"></script>';
const EDGE = "C:\\Program Files (x86)\\Microsoft\\Edge\\Application\\msedge.exe";
const ACCEPT = { medianMs: 16, worstMs: 50, fps: 50 };
const MIN_SAMPLES = 60;
const DUMP_WINDOW = "540,960";
const SHOT_WINDOW = "900,1000";
const EDGE_ARGS = ["--headless=new", "--disable-gpu-sandbox", "--no-sandbox", "--hide-scrollbars"];

const RAF_PROBE = `new Promise(function (resolve) {
  var deltas = [], last = performance.now(), frames = 0;
  function tick(now) {
    deltas.push(now - last);
    last = now;
    frames += 1;
    if (frames < 60) { requestAnimationFrame(tick); return; }
    var total = deltas.reduce(function (sum, delta) { return sum + delta; }, 0);
    resolve({ rafFps: 1000 / (total / deltas.length),
              hud: document.getElementById("hud").textContent,
              gpu: document.getElementById("gpu").textContent });
  }
  requestAnimationFrame(tick);
})`;

async function main() {
  mkdirSync(OUT, { recursive: true });
  const bundle = buildBundle();
  let metrics = null;
  let fallback = null;
  let shots = [];
  let raf = null;
  try {
    const pageUrl = pathToFileURL(writeHarness(bundle.source)).href;
    metrics = parseMetrics(runDump(`${pageUrl}?state=default`, "main"), "主页面");
    fallback = parseMetrics(
      runDump(`${pageUrl}?state=default&force-no-webgl2=1`, "fallback"), "回退页面");
    shots = [runScreenshot(`${pageUrl}?state=default`, "shot_default.png"),
             runScreenshot(`${pageUrl}?state=changed`, "shot_changed.png")];
    raf = await measureRafFps(`${pageUrl}?state=default`);
  } finally {
    rmSync(bundle.dir, { recursive: true, force: true });
  }
  const result = evaluate(metrics, fallback, shots, raf);
  writeOutputs(result);
  printSummary(result);
  process.exitCode = result.failures.length === 0 ? 0 : 1;
}

// ---------- 打包 / harness ----------

function buildBundle() {
  const dir = mkdtempSync(path.join(tmpdir(), "gl-debug-build-"));
  const run = spawnSync(process.execPath,
    ["apps/web/node_modules/vite/bin/vite.js", "build",
     "--config", "scripts/bench/vite.gl.config.mjs"],
    { cwd: ROOT, encoding: "utf8",
      env: { ...process.env, GL_ENTRY: ENTRY, GL_NAME: "GlDebugPreview", GL_BUNDLE_OUT: dir } });
  if (run.status !== 0) {
    throw new Error(`打包 debugPreview.ts 失败：${run.stderr || run.stdout}`);
  }
  const source = readFileSync(path.join(dir, "GlDebugPreview.js"), "utf8");
  console.log(`[build] iife 打包完成（GlDebugPreview ${(source.length / 1024).toFixed(0)}KB）`);
  return { dir, source };
}

function writeHarness(bundle) {
  const html = readFileSync(PAGE, "utf8");
  if (!html.includes(MARKER)) {
    throw new Error(`apps/web/gl-preview.html 里找不到入口脚本标记：${MARKER}`);
  }
  const safe = bundle.replace(/<\/script/gi, "<\\/script");
  const file = path.join(OUT, "harness.html");
  writeFileSync(file, html.replace(MARKER, `<script>${safe}</script>`), "utf8");
  console.log(`[harness] ${path.relative(ROOT, file)}`);
  return file;
}

// ---------- headless Edge ----------

function runDump(url, tag) {
  const run = spawnSync(EDGE,
    [...EDGE_ARGS, `--window-size=${DUMP_WINDOW}`, "--dump-dom", url],
    { encoding: "utf8", maxBuffer: 512 * 1024 * 1024, timeout: 180000 });
  if (run.error) throw new Error(`headless Edge（${tag}）启动失败：${run.error.message}`);
  if (run.status !== 0) {
    throw new Error(`headless Edge（${tag}）退出码 ${run.status}：${run.stderr || ""}`);
  }
  return run.stdout || "";
}

function parseMetrics(dom, label) {
  const match = dom.match(/<pre id="metrics"[^>]*>([\s\S]*?)<\/pre>/);
  const raw = match ? match[1].trim() : "";
  if (!raw || raw === "pending") {
    const dump = path.join(OUT, `dump-${label}.html`);
    writeFileSync(dump, dom, "utf8");
    console.error(`[metrics] ${label}：#metrics ${raw ? "仍是 pending" : "没找到"}` +
      `（DOM 落在 ${path.relative(ROOT, dump)}）`);
    return null;
  }
  try {
    return JSON.parse(raw);
  } catch (error) {
    console.error(`[metrics] ${label}：JSON 解析失败 ${error.message}`);
    return null;
  }
}

function runScreenshot(url, name) {
  const file = path.join(OUT, name);
  rmSync(file, { force: true });
  const run = spawnSync(EDGE,
    [...EDGE_ARGS, `--window-size=${SHOT_WINDOW}`, `--screenshot=${file}`, url],
    { encoding: "utf8", maxBuffer: 64 * 1024 * 1024, timeout: 180000 });
  if (run.error || run.status !== 0 || !existsSync(file)) {
    return { name, path: file, bytes: 0, sha256: "", ok: false };
  }
  const bytes = readFileSync(file);
  return {
    name, path: file, bytes: bytes.length, ok: true,
    sha256: createHash("sha256").update(bytes).digest("hex"),
  };
}

// ---------- rAF 实测（CDP，另一口径，不入闸） ----------

async function measureRafFps(url) {
  const port = 9333 + Math.floor(Math.random() * 400);
  const profile = mkdtempSync(path.join(tmpdir(), "gl-debug-cdp-"));
  const child = spawn(EDGE,
    [...EDGE_ARGS, `--window-size=${SHOT_WINDOW}`, `--remote-debugging-port=${port}`,
     `--user-data-dir=${profile}`, url], { stdio: "ignore" });
  try {
    const target = await waitForTarget(port);
    return await evaluateOverCdp(target.webSocketDebuggerUrl);
  } catch (error) {
    console.warn(`[raf] CDP 取 rAF 帧率失败（不入闸）：${error.message}`);
    return null;
  } finally {
    child.kill();
    spawnSync("taskkill", ["/PID", String(child.pid), "/T", "/F"], { stdio: "ignore" });
    rmSync(profile, { recursive: true, force: true });
  }
}

async function waitForTarget(port) {
  const endpoint = `http://127.0.0.1:${port}/json/list`;
  for (let attempt = 0; attempt < 100; attempt += 1) {
    try {
      const targets = await (await fetch(endpoint)).json();
      const page = targets.find((item) => item.type === "page" && item.webSocketDebuggerUrl);
      if (page) return page;
    } catch {
      // Edge 的调试端口还没起来，下一轮再试
    }
    await new Promise((resolve) => setTimeout(resolve, 100));
  }
  throw new Error("等不到 Edge 的 CDP 页面目标");
}

function evaluateOverCdp(socketUrl) {
  return new Promise((resolve, reject) => {
    const socket = new WebSocket(socketUrl);
    const timer = setTimeout(() => finish(new Error("CDP 超时")), 30000);
    const finish = (error, value) => {
      clearTimeout(timer);
      socket.close();
      if (error) reject(error);
      else resolve(value);
    };
    socket.addEventListener("open", () => {
      socket.send(JSON.stringify({ id: 1, method: "Runtime.evaluate",
        params: { expression: RAF_PROBE, awaitPromise: true, returnByValue: true } }));
    });
    socket.addEventListener("message", (event) => {
      const message = JSON.parse(String(event.data));
      if (message.id !== 1) return;
      if (message.result?.exceptionDetails) finish(new Error("rAF 探针在页面里抛异常"));
      else finish(null, message.result?.result?.value);
    });
    socket.addEventListener("error", () => finish(new Error("CDP WebSocket 连接失败")));
  });
}

// ---------- 判定 ----------

function evaluate(metrics, fallback, shots, raf) {
  const failures = [];
  const gates = {
    webgl2: false, renderer: false, latencySamples: false, latencyMedian: false,
    latencyWorst: false, fps: false, errors: false, fallback: false,
  };
  if (metrics) checkMain(metrics, gates, failures);
  else failures.push("主页面 #metrics 缺失（页面没写 JSON，可能启动抛异常）");
  checkFallback(fallback, gates, failures);
  for (const shot of shots) {
    if (!shot.ok) failures.push(`截图失败：${path.relative(ROOT, shot.path)}`);
  }
  return { metrics, fallback, shots, raf, accept: ACCEPT, gates, failures };
}

function checkMain(metrics, gates, failures) {
  gates.webgl2 = metrics.webgl2 === true;
  gates.renderer = typeof metrics.renderer === "string" && metrics.renderer.length > 0;
  gates.errors = Array.isArray(metrics.errors) && metrics.errors.length === 0;
  if (!gates.webgl2) failures.push(`页面没有 WebGL2（webgl2=${JSON.stringify(metrics.webgl2)}）`);
  if (!gates.renderer) failures.push(`GPU 渲染器名缺失（${JSON.stringify(metrics.renderer)}）`);
  if (!gates.errors) failures.push(`页面内报错：${JSON.stringify(metrics.errors)}`);
  const latency = metrics.latency ?? {};
  gates.latencySamples = Number(latency.samples) >= MIN_SAMPLES;
  if (!gates.latencySamples) {
    failures.push(`延迟样本不足：${show(latency.samples)} < ${MIN_SAMPLES}`);
  }
  gates.latencyMedian = Number(latency.medianMs) <= ACCEPT.medianMs;
  if (!gates.latencyMedian) {
    failures.push(`中位延迟 ${show(latency.medianMs)}ms 超阈 ${ACCEPT.medianMs}ms` +
      `（差 ${show(latency.medianMs - ACCEPT.medianMs)}ms）`);
  }
  gates.latencyWorst = Number(latency.worstMs) <= ACCEPT.worstMs;
  if (!gates.latencyWorst) {
    failures.push(`最差延迟 ${show(latency.worstMs)}ms 超阈 ${ACCEPT.worstMs}ms` +
      `（差 ${show(latency.worstMs - ACCEPT.worstMs)}ms）`);
  }
  const fps = metrics.fps ?? {};
  gates.fps = Number(fps.fps) >= ACCEPT.fps;
  if (!gates.fps) {
    failures.push(`FPS ${show(fps.fps)} 低于阈值 ${ACCEPT.fps}` +
      `（差 ${show(ACCEPT.fps - fps.fps)}，单帧 ${show(fps.avgDrawMs)}ms）`);
  }
}

function checkFallback(metrics, gates, failures) {
  if (!metrics) {
    failures.push("回退页面（?force-no-webgl2=1）#metrics 缺失（没有 WebGL2 时页面必须写 fallback 结果）");
    return;
  }
  const errors = Array.isArray(metrics.errors) ? metrics.errors : [];
  gates.fallback = metrics.fallback === true && metrics.webgl2 === false && errors.length === 0;
  if (metrics.fallback !== true) {
    failures.push(`回退页面没标记 fallback=true（${JSON.stringify(metrics.fallback)}）`);
  }
  if (metrics.webgl2 !== false) {
    failures.push(`回退页面 webgl2 应为 false（${JSON.stringify(metrics.webgl2)}）`);
  }
  if (errors.length > 0) failures.push(`回退页面报错：${JSON.stringify(errors)}`);
}

// ---------- 输出 ----------

function writeOutputs(result) {
  const report = {
    generatedAt: new Date().toISOString(),
    acceptance: ACCEPT,
    metrics: result.metrics,
    fallback: result.fallback,
    raf: result.raf,
    screenshots: result.shots.map(({ name, bytes, sha256 }) => ({ name, bytes, sha256 })),
    gates: result.gates,
    failures: result.failures,
    passed: result.failures.length === 0,
  };
  writeFileSync(path.join(OUT, "metrics.json"), JSON.stringify(report, null, 2), "utf8");
  writeFileSync(path.join(OUT, "report.md"), buildReport(result), "utf8");
}

function buildReport(result) {
  const metrics = result.metrics ?? {};
  const latency = metrics.latency ?? {};
  const fps = metrics.fps ?? {};
  const raf = result.raf;
  return [
    "# snow 材质 WebGL2 手感验证页实测", "",
    `生成时间：${new Date().toISOString()}`,
    "复现：`node scripts/bench/gl_debug_check.mjs`", "",
    `- GPU：${metrics.renderer ?? "缺失"}`,
    `- 渲染器是 WebGL2：${result.gates.webgl2}`,
    `- 延迟（最近 ${latency.samples ?? 0} 次参数改动）：中位 ${show(latency.medianMs)}ms` +
      `（阈值 ≤${ACCEPT.medianMs}）、最差 ${show(latency.worstMs)}ms（阈值 ≤${ACCEPT.worstMs}）`,
    `- FPS（120 次连续 draw 平均耗时换算，headless 无 vsync）：${show(fps.fps)}fps` +
      `（阈值 ≥${ACCEPT.fps}，单帧 ${show(fps.avgDrawMs)}ms）`,
    `- rAF 实测帧率（CDP 量的另一口径，不入闸）：${raf ? raf.rafFps.toFixed(1) : "未取到"}fps`,
    "", "## 口径", "",
    "- 延迟 = slider input 事件 → 重算每帧标量 + render + blit 上屏 → `gl.finish()` + 读 1 像素排空 GPU 队列；",
    "  不含 vsync 等待（headless 没有垂直同步）。上屏走 `SnowMaterialRenderer.getOutputTexture()` +",
    "  全屏 blit，零回读；回读转 PNG 只是 Phase 1 的验收取数方式，不是上屏方案。",
    "- FPS 是连续 draw 平均耗时的倒数，量的是绘制吞吐上限，不是有 vsync 的真实帧率；",
    "  页面 HUD 里另有一个 rAF 帧率显示，两个数不混。",
    "- 无 WebGL2 路径：`?force-no-webgl2=1` 让 `getContext(\"webgl2\")` 返回 null，",
    "  断言页面不抛异常、停在占位画面、`#metrics` 里 `fallback=true`。",
    "", `**结论：${result.failures.length === 0 ? "pass" : "fail"}**`,
  ].join("\n");
}

function printSummary(result) {
  const metrics = result.metrics;
  if (metrics) {
    console.log(`[gpu] ${metrics.renderer}（floatTargets=${metrics.floatTargets}）`);
    console.log(`[latency] 中位 ${show(metrics.latency?.medianMs)}ms（≤${ACCEPT.medianMs}）` +
      ` 最差 ${show(metrics.latency?.worstMs)}ms（≤${ACCEPT.worstMs}）` +
      ` 样本 ${show(metrics.latency?.samples)}`);
    console.log(`[fps] 连续 draw 平均 ${show(metrics.fps?.avgDrawMs)}ms/帧 → ` +
      `${show(metrics.fps?.fps)}fps（≥${ACCEPT.fps}，headless 无 vsync 口径）`);
  }
  console.log(`[raf] ${result.raf
    ? `${result.raf.rafFps.toFixed(1)}fps（CDP 实测，另一口径，不入闸）`
    : "未取到（不入闸）"}`);
  const fallback = result.fallback;
  console.log(`[fallback] ?force-no-webgl2=1 → ${fallback
    ? `fallback=${fallback.fallback} webgl2=${fallback.webgl2}` +
      ` errors=${(fallback.errors ?? []).length}`
    : "#metrics 缺失"}`);
  for (const shot of result.shots) {
    const relative = path.relative(ROOT, shot.path);
    console.log(shot.ok
      ? `[shot] ${relative} ${shot.bytes}B sha256=${shot.sha256.slice(0, 12)}`
      : `[shot] ${relative} 失败`);
  }
  if (result.shots.length === 2 && result.shots.every((shot) => shot.ok)) {
    const same = result.shots[0].sha256 === result.shots[1].sha256;
    console.log(`[shot] 默认/改参数两图${same ? "相同（警告：参数改动没影响画面？）" : "不同"}`);
  }
  for (const [name, passed] of Object.entries(result.gates)) {
    console.log(`[gate] ${name}: ${passed ? "PASS" : "FAIL"}`);
  }
  for (const failure of result.failures) console.log(`[fail] ${failure}`);
  console.log(result.failures.length === 0 ? "[result] pass" : "[result] fail");
}

function show(value) {
  return Number.isFinite(value) ? value : "缺失";
}

// ---------- 入口 ----------

main().catch((error) => {
  console.error(`[fatal] ${error.message}`);
  process.exitCode = 1;
});
