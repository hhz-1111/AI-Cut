#!/usr/bin/env node
/**
 * Phase 3 集成验收：动画花字 WebGL 版 vs 同一条的 2D 烘焙帧。
 *
 * 做法（照 Phase 2 的套路，不启 dev server）：
 *   1. `gl_preview_huazi_fixtures.py` 真起后端（TestClient）导出真实预览数据
 *      （2D 烘焙帧、motions.json、逐字小图，按真实接口路径落盘）；
 *   2. 把**真** `huaziGlRenderer.ts` / `clientSubtitles.ts` / `flags.ts` 打成 iife，拼 harness；
 *   3. 本地静态服务 + headless Edge；页面算完 POST `/report`，node 收到再杀进程（180s 硬超时）；
 *   4. 断言：region 原生分辨率下整帧 MAE ≤2/255、alpha IoU ≥0.98、同帧两次读回哈希一致、
 *      切帧延迟中位 ≤16ms / 最差 ≤50ms、回退用例全过、flag 默认 auto。
 *
 * 用法：node scripts/bench/gl_preview_huazi_check.mjs
 */

import { spawn, spawnSync } from "node:child_process";
import { createServer } from "node:http";
import { existsSync, mkdirSync, mkdtempSync, readFileSync, rmSync, writeFileSync }
  from "node:fs";
import { tmpdir } from "node:os";
import path from "node:path";
import { fileURLToPath } from "node:url";

const ROOT = path.resolve(path.dirname(fileURLToPath(import.meta.url)), "../..");
const OUT = path.join(ROOT, "workspace/reports/gl_preview/huazi");
const FIXTURES = path.join(ROOT, "scripts/bench/gl_preview_huazi_fixtures.py");
const PAGE_SCRIPT = path.join(ROOT, "scripts/bench/gl_preview_huazi_page.js");
const FLAG_SCRIPT = path.join(ROOT, "scripts/bench/gl_preview_flags_page.js");
const EDGE = "C:\\Program Files (x86)\\Microsoft\\Edge\\Application\\msedge.exe";
const ACCEPT = { mae: 2, iou: 0.98, medianMs: 16, worstMs: 50, fps: 50 };
const MIN_SAMPLES = 60;
const WINDOW = "900,1000";
const TIMEOUT_MS = 180000;

async function main() {
  mkdirSync(OUT, { recursive: true });
  ensureFixtures();
  const buildDirs = [];
  let server = null;
  let metrics = null;
  try {
    const bundles = {
      HuaziGL: buildBundle("apps/web/src/preview/gl/huaziGlRenderer.ts", "HuaziGL", buildDirs),
      ApiClient: buildBundle("apps/web/src/api/clientSubtitles.ts", "ApiClient", buildDirs),
      GlFlags: buildBundle("apps/web/src/preview/gl/flags.ts", "GlFlags", buildDirs),
    };
    writeHarness(bundles);
    server = await startServer(OUT);
    metrics = await runPage(`http://127.0.0.1:${server.port}/harness.html`, server);
  } finally {
    server?.close();
    for (const dir of buildDirs) rmSync(dir, { recursive: true, force: true });
  }
  const result = evaluate(metrics);
  writeOutputs(result);
  printSummary(result);
  process.exitCode = result.failures.length === 0 ? 0 : 1;
}

// ---------- fixture / 打包 / harness ----------

function pythonPath() {
  const venv = path.join(ROOT, ".venv/Scripts/python.exe");
  if (existsSync(venv)) return venv;
  return process.platform === "win32" ? "py" : "python3";
}

function ensureFixtures() {
  if (existsSync(path.join(OUT, "payload.json"))) {
    console.log(`[fixture] 复用 ${path.relative(ROOT, OUT)}（删掉 payload.json 可重导）`);
    return;
  }
  const run = spawnSync(pythonPath(), [FIXTURES, "--force"], {
    cwd: ROOT, encoding: "utf8", env: { ...process.env, PYTHONIOENCODING: "utf-8" },
  });
  if (run.status !== 0) throw new Error(`fixture 导出失败：${run.stderr || run.stdout}`);
  console.log(run.stdout.trim());
}

function buildBundle(entry, name, dirs) {
  const dir = mkdtempSync(path.join(tmpdir(), "huazi-gl-build-"));
  dirs.push(dir);
  const run = spawnSync(process.execPath,
    ["apps/web/node_modules/vite/bin/vite.js", "build",
     "--config", "scripts/bench/vite.gl.config.mjs"],
    { cwd: ROOT, encoding: "utf8",
      env: { ...process.env, GL_ENTRY: path.join(ROOT, entry), GL_NAME: name,
             GL_BUNDLE_OUT: dir } });
  if (run.status !== 0) throw new Error(`打包 ${entry} 失败：${run.stderr || run.stdout}`);
  return readFileSync(path.join(dir, `${name}.js`), "utf8");
}

function writeHarness(bundles) {
  const payload = readFileSync(path.join(OUT, "payload.json"), "utf8");
  const page = readFileSync(PAGE_SCRIPT, "utf8") + "\n" + readFileSync(FLAG_SCRIPT, "utf8");
  const escape = (source) => source.replace(/<\/script/gi, "<\\/script");
  const html = [
    "<!doctype html><html><head><meta charset='utf-8'><title>gl-huazi-check</title>",
    "<style>body{margin:0;background:#000;color:#ccc;font:12px monospace}" +
      "canvas{display:block}pre{white-space:pre-wrap}</style></head><body>",
    "<pre id='metrics'>pending</pre>",
    `<script id="payload" type="application/json">${escape(payload)}</script>`,
    ...Object.values(bundles).map((source) => `<script>${escape(source)}</script>`),
    `<script>${page}</script>`,
    "</body></html>",
  ].join("\n");
  writeFileSync(path.join(OUT, "harness.html"), html, "utf8");
  console.log(`[harness] ${path.relative(ROOT, path.join(OUT, "harness.html"))}`);
}

// ---------- 本地静态服务 + headless Edge ----------

function startServer(folder) {
  return new Promise((resolve, reject) => {
    let resolveReport;
    let rejectReport;
    const reported = new Promise((ok, bad) => { resolveReport = ok; rejectReport = bad; });
    const server = createServer((request, response) => {
      if (request.method === "POST" && (request.url || "").startsWith("/report")) {
        collectBody(request).then((text) => {
          try {
            resolveReport(JSON.parse(text));
          } catch (error) {
            rejectReport(new Error(`/report JSON 解析失败：${error.message}`));
          }
          response.statusCode = 204;
          response.end();
        }, rejectReport);
        return;
      }
      const name = decodeURIComponent((request.url || "/").split("?")[0])
        .replace(/^\/+/, "") || "harness.html";
      const file = path.join(folder, name);
      if (!file.startsWith(folder) || !existsSync(file)) {
        response.statusCode = 404;
        response.end("not found");
        return;
      }
      response.setHeader("Content-Type", contentTypeOf(file));
      response.end(readFileSync(file));
    });
    server.on("error", reject);
    server.listen(0, "127.0.0.1", () => resolve({
      server, reported, port: server.address().port,
      close: () => new Promise((done) => server.close(done)),
    }));
  });
}

function collectBody(request) {
  return new Promise((resolve, reject) => {
    let body = "";
    request.setEncoding("utf8");
    request.on("data", (chunk) => { body += chunk; });
    request.on("end", () => resolve(body));
    request.on("error", reject);
  });
}

function contentTypeOf(file) {
  if (file.endsWith(".html")) return "text/html; charset=utf-8";
  if (file.endsWith(".png")) return "image/png";
  if (file.endsWith(".json")) return "application/json; charset=utf-8";
  return "application/octet-stream";
}

function runPage(url, server) {
  return new Promise((resolve, reject) => {
    const child = spawn(EDGE,
      ["--headless=new", "--disable-gpu-sandbox", "--no-sandbox", "--hide-scrollbars",
       `--window-size=${WINDOW}`, url],
      { stdio: ["ignore", "ignore", "pipe"] });
    let stderr = "";
    let settled = false;
    const finish = (error, value) => {
      if (settled) return;
      settled = true;
      clearTimeout(timer);
      try { child.kill(); } catch { /* 已经退了 */ }
      if (error) reject(error);
      else resolve(value);
    };
    const timer = setTimeout(() => finish(new Error(
      `页面 /report 在 ${TIMEOUT_MS / 1000}s 内没回传（Edge 已杀）`)), TIMEOUT_MS);
    child.on("error", (error) => finish(new Error(`headless Edge 启动失败：${error.message}`)));
    child.stderr.on("data", (chunk) => { stderr += chunk; });
    child.on("close", (code) => {
      if (code !== 0) finish(new Error(`headless Edge 提前退出（code ${code}）：${stderr.slice(-600)}`));
    });
    server.reported.then((value) => finish(null, value),
                         (error) => finish(error));
  });
}

// ---------- 判定 ----------

function evaluate(metrics) {
  const failures = [];
  const gates = { errors: false, cases: false, mae: false, iou: false,
                  determinism: false, lastFrame2d: false, latencySamples: false,
                  latencyMedian: false, latencyWorst: false, webgl2Fallback: false,
                  motionsFallback: false, spriteFallback: false, sizeFallback: false,
                  staticIgnored: false, flagOff: false, flagOn: false, contact: false };
  if (!metrics) {
    failures.push("页面没有回传 metrics");
    return { metrics, gates, failures };
  }
  if (!metrics.ready) failures.push("#metrics 没标记 ready");
  gates.errors = Array.isArray(metrics.errors) && metrics.errors.length === 0;
  if (!gates.errors) failures.push(`页面内报错：${JSON.stringify(metrics.errors)}`);
  const cases = metrics.cases ?? [];
  gates.cases = cases.length > 0;
  for (const one of cases) {
    gates.mae = true;
    gates.iou = true;
    if (!(Number(one.worst.mae) <= ACCEPT.mae)) {
      gates.mae = false;
      failures.push(`${one.name}: 整帧 MAE ${show(one.worst.mae)} 超阈 ${ACCEPT.mae}` +
        `（差 ${show(one.worst.mae - ACCEPT.mae)}）`);
    }
    if (!(Number(one.worst.iou) >= ACCEPT.iou)) {
      gates.iou = false;
      failures.push(`${one.name}: alpha IoU ${show(one.worst.iou)} 低于 ${ACCEPT.iou}` +
        `（差 ${show(ACCEPT.iou - one.worst.iou)}）`);
    }
    if (one.lastFrameOwnedBy2d !== true) {
      failures.push(`${one.name}: 动画最后一帧没交回 2D（CPU 那帧是整行栅格裁切）`);
    } else {
      gates.lastFrame2d = true;
    }
    if (one.determinism?.equal !== true) {
      failures.push(`${one.name}: 同帧两次读回哈希不一致（${one.determinism?.a} vs ` +
        `${one.determinism?.b}）`);
    } else {
      gates.determinism = true;
    }
    if (typeof one.contact !== "string" || !one.contact.startsWith("data:image/png")) {
      failures.push(`${one.name}: contact 对照图没生成`);
    } else {
      gates.contact = true;
    }
  }
  const measure = metrics.measure ?? {};
  gates.latencySamples = Number(measure.samples) >= MIN_SAMPLES;
  if (!gates.latencySamples) failures.push(`切帧延迟样本不足：${show(measure.samples)} < ${MIN_SAMPLES}`);
  gates.latencyMedian = Number(measure.medianMs) <= ACCEPT.medianMs;
  if (!gates.latencyMedian) failures.push(`切帧中位延迟 ${show(measure.medianMs)}ms 超阈 ` +
    `${ACCEPT.medianMs}ms（差 ${show(measure.medianMs - ACCEPT.medianMs)}ms）`);
  gates.latencyWorst = Number(measure.worstMs) <= ACCEPT.worstMs;
  if (!gates.latencyWorst) failures.push(`切帧最差延迟 ${show(measure.worstMs)}ms 超阈 ` +
    `${ACCEPT.worstMs}ms（差 ${show(measure.worstMs - ACCEPT.worstMs)}ms）`);
  const fallbacks = metrics.fallbacks ?? {};
  gates.webgl2Fallback = fallbacks.webgl2 === true && fallbacks.contextLoss === true;
  gates.motionsFallback = fallbacks.motions === true;
  gates.spriteFallback = fallbacks.sprite === true;
  gates.sizeFallback = fallbacks.size === true;
  gates.staticIgnored = fallbacks.staticIgnored === true;
  if (!gates.webgl2Fallback) failures.push("无 WebGL2 或上下文丢失时没回退（create null / onFatal）");
  if (!gates.motionsFallback) failures.push("motions 404 时没标记 failed（会白等）");
  if (!gates.spriteFallback) failures.push("字图 404 时没标记 failed（会白等）");
  if (!gates.sizeFallback) failures.push("字图尺寸不符时没标记 failed");
  if (!gates.staticIgnored) failures.push("静态花字不该被 GL 登记 / 不该走 GL");
  const flags = metrics.flags ?? {};
  gates.flagOff = typeof flags.offUrl === "string" && !flags.offUrl.includes("gl=");
  gates.flagOn = typeof flags.onUrl === "string" && flags.onUrl.includes("gl=1");
  if (!gates.flagOff) failures.push(`flag 关时请求带了 gl 参数：${flags.offUrl}`);
  if (!gates.flagOn) failures.push(`flag 开时请求没带 gl=1：${flags.onUrl}`);
  const flagExpects = { autoWhenNoWebgl2: true, autoWhenProbeThrows: true, requestedDefault: true,
    requestedStoredOff: true, requestedStoredAuto: true, requestedStoredUpperCase: true,
    requestedUrlOnBeatsStoredOff: true, urlDidNotWriteStorage: true, requestedUrlOffBeatsStoredOn: true,
    requestedUrlAuto: true, requestedUrlInvalidFallsBack: true, defaultRequestHasGl: true, urlOffRequestHasNoGl: true };
  for (const [name, expected] of Object.entries(flagExpects)) {
    if (flags[name] !== expected) failures.push(`flag 语义 ${name} 应为 ${expected}（实际 ${flags[name]}）`);
  }
  return { metrics, gates, failures };
}

// ---------- 输出 ----------

function writeOutputs(result) {
  const metrics = result.metrics;
  for (const one of metrics?.cases ?? []) {
    saveDataUrl(one.contact, `contact_${one.name}.png`);
    saveDataUrl(one.diff, `diff_${one.name}.png`);
  }
  writeFileSync(path.join(OUT, "metrics.json"), JSON.stringify({
    generatedAt: new Date().toISOString(),
    acceptance: ACCEPT,
    metrics: metrics ? { ...metrics, cases: (metrics.cases ?? []).map(
      ({ contact, diff, ...rest }) => rest) } : null,
    gates: result.gates,
    failures: result.failures,
    passed: result.failures.length === 0,
  }, null, 2), "utf8");
  writeFileSync(path.join(OUT, "report.md"), buildReport(result), "utf8");
}

function saveDataUrl(dataUrl, name) {
  if (typeof dataUrl !== "string" || !dataUrl.startsWith("data:image/png")) return;
  writeFileSync(path.join(OUT, name), Buffer.from(dataUrl.split(",")[1], "base64"));
}

function buildReport(result) {
  const metrics = result.metrics ?? {};
  const measure = metrics.measure ?? {};
  const lines = [
    "# Phase 3 实测：动画花字 WebGL vs 2D 烘焙帧", "",
    `生成时间：${new Date().toISOString()}`,
    "复现：`node scripts/bench/gl_preview_huazi_check.mjs`", "",
    "| 用例 | 帧数 | 整帧 MAE（≤2） | alpha IoU（≥0.98） | 渲染尺寸 |",
    "| --- | --- | --- | --- | --- |",
  ];
  for (const one of metrics.cases ?? []) {
    lines.push(`| ${one.name}（${one.preset}） | ${one.frames.length} | ` +
      `${show(one.worst.mae)} | ${show(one.worst.iou)} | ` +
      `${one.native[0]}×${one.native[1]} |`);
  }
  lines.push(
    "", `- 切帧渲染延迟（60 次，gl.finish + 读 1 像素）：中位 ${show(measure.medianMs)}ms` +
    `（≤${ACCEPT.medianMs}）/ 最差 ${show(measure.worstMs)}ms（≤${ACCEPT.worstMs}）`,
    `- 连续 draw 吞吐：${show(measure.avgDrawMs)}ms/帧 ≈ ${show(measure.fps)}fps（信息项）`,
    `- 确定性：同帧两次读回哈希一致 = ${result.gates.determinism}`,
    `- 动画最后一帧交回 2D（整行栅格裁切，不是逐字合成）= ${result.gates.lastFrame2d}`,
    `- 回退：无 WebGL2/上下文丢失=${result.gates.webgl2Fallback}、motions 404=${result.gates.motionsFallback}、` +
    `字图 404=${result.gates.spriteFallback}、尺寸不符=${result.gates.sizeFallback}、` +
    `静态花字不登记=${result.gates.staticIgnored}`,
    `- flag：默认 auto、URL>存储>auto、无 WebGL2 回退（明细见 metrics.json 的 flags）`,
    "", "## 口径", "",
    "- 对比对象 = 同一条花字的 2D 烘焙帧；两边都在**烘焙裁切区域的原生分辨率**下比，",
    "  黑底合成后算 RGB 平均绝对差；alpha IoU = alpha>8/255 的交并比（同 Phase 1/2）。",
    "- 切帧延迟 = 换渲染帧 → 画进视图 → `gl.finish()` + 读 1 像素排空 GPU 队列；",
    "  不含 vsync（headless 没有）。",
    "- 渲染分辨率 = 烘焙帧的裁切区域原生大小，和现有 2D 花字一致，不擅自提清晰度。",
    "", `**结论：${result.failures.length === 0 ? "pass" : "fail"}**`);
  return lines.join("\n");
}

function printSummary(result) {
  const metrics = result.metrics;
  for (const one of metrics?.cases ?? []) {
    console.log(`[case ${one.name}] ${one.preset}：${one.frames.length} 帧，` +
      `MAE 最差 ${show(one.worst.mae)}/255（≤${ACCEPT.mae}），` +
      `IoU 最低 ${show(one.worst.iou)}（≥${ACCEPT.iou}），` +
      `尺寸 ${one.native[0]}×${one.native[1]}，确定性=${one.determinism?.equal}，` +
      `末帧归 2D=${one.lastFrameOwnedBy2d}`);
  }
  if (metrics) {
    console.log(`[latency] 中位 ${show(metrics.measure?.medianMs)}ms（≤${ACCEPT.medianMs}）` +
      ` 最差 ${show(metrics.measure?.worstMs)}ms（≤${ACCEPT.worstMs}）` +
      ` 样本 ${show(metrics.measure?.samples)}`);
    console.log(`[fps] 连续 draw 平均 ${show(metrics.measure?.avgDrawMs)}ms/帧 → ` +
      `${show(metrics.measure?.fps)}fps（信息项）`);
  }
  for (const [name, passed] of Object.entries(result.gates)) {
    console.log(`[gate] ${name}: ${passed ? "PASS" : "FAIL"}`);
  }
  for (const failure of result.failures) console.log(`[fail] ${failure}`);
  console.log(`[report] ${path.relative(ROOT, OUT)}`);
  console.log(result.failures.length === 0 ? "[result] pass" : "[result] fail");
}

function show(value) {
  return Number.isFinite(value) ? value : "缺失";
}

main().catch((error) => {
  console.error(`[fatal] ${error.message}`);
  process.exitCode = 1;
});
