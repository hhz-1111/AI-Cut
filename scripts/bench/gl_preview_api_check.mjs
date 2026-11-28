#!/usr/bin/env node
/**
 * Phase 2/2.5 集成验收：真实预览数据下，WebGL（材质+粒子）vs CPU 整帧基准的 MAE/IoU +
 * 粒子前景并集 + 参数覆盖延迟 + 回退用例 + flag 关行为。
 *
 * 做法：
 *   1. `gl_preview_api_fixtures.py` 真起后端（TestClient）导出真实预览数据（文字层图、
 *      2D 烘焙帧、每帧标量）；
 *   2. 把**真** `effectGlRenderer.ts` 和 `clientSubtitles.ts` 打成 iife，连同
 *      `gl_preview_api_page.js` 拼成 harness；
 *   3. 本地静态服务 + headless Edge 打开 harness；页面算完把 metrics POST 回 `/report`，
 *      node 收到就杀 Edge —— 不依赖 load/`--dump-dom` 时序，也不开虚拟时间（会压平延迟）；
 *   4. 断言：整帧 MAE ≤3/255、alpha IoU ≥0.98（黑底合成、alpha>8，同 Phase 1 口径）；
 *      参数覆盖 60 次中位 ≤16ms / 最差 ≤50ms；回退用例不抛异常；flag 默认 auto。
 *
 * 用法：node scripts/bench/gl_preview_api_check.mjs [--force]
 */

import { spawn, spawnSync } from "node:child_process";
import { createServer } from "node:http";
import { existsSync, mkdirSync, mkdtempSync, readFileSync, rmSync, statSync,
         writeFileSync } from "node:fs";
import { tmpdir } from "node:os";
import path from "node:path";
import { fileURLToPath } from "node:url";
const ROOT = path.resolve(path.dirname(fileURLToPath(import.meta.url)), "../..");
const OUT = path.join(ROOT, "workspace/reports/gl_preview/api");
const FIXTURES = path.join(ROOT, "scripts/bench/gl_preview_api_fixtures.py");
const PAGE_SCRIPT = path.join(ROOT, "scripts/bench/gl_preview_api_page.js");
const FLAG_SCRIPT = path.join(ROOT, "scripts/bench/gl_preview_flags_page.js");
const EDGE = "C:\\Program Files (x86)\\Microsoft\\Edge\\Application\\msedge.exe";
const ACCEPT = { mae: 3, iou: 0.98, foregroundMae: 3, medianMs: 16, worstMs: 50, fps: 50 };
const MIN_SAMPLES = 60;
const WINDOW = "900,1000";
/** 硬超时：页面没回传就杀 Edge 并 fail，不许挂着 */
const TIMEOUT_MS = 120000;
async function main() {
  mkdirSync(OUT, { recursive: true });
  ensureFixtures();
  const buildDirs = [];
  let server = null;
  let metrics = null;
  try {
    const rows = buildBundle("apps/web/src/preview/gl/effectGlRenderer.ts", "GlRows", buildDirs);
    const client = buildBundle("apps/web/src/api/clientSubtitles.ts", "ApiClient", buildDirs);
    writeHarness(rows, client);
    server = await startServer(OUT);
    const url = `http://127.0.0.1:${server.port}/harness.html`;
    metrics = await runPage(url, server);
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
  const run = spawnSync(pythonPath(), [FIXTURES], {
    cwd: ROOT, encoding: "utf8", env: { ...process.env, PYTHONIOENCODING: "utf-8" },
  });
  if (run.status !== 0) throw new Error(`fixture 导出失败：${run.stderr || run.stdout}`);
  console.log(run.stdout.trim());
}

function buildBundle(entry, name, dirs) {
  const dir = mkdtempSync(path.join(tmpdir(), "gl-api-build-"));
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
function writeHarness(rowsBundle, clientBundle) {
  const payload = readFileSync(path.join(OUT, "payload.json"), "utf8");
  const page = readFileSync(PAGE_SCRIPT, "utf8") + "\n" + readFileSync(FLAG_SCRIPT, "utf8");
  const escape = (source) => source.replace(/<\/script/gi, "<\\/script");
  const html = [
    "<!doctype html><html><head><meta charset='utf-8'>",
    "<title>gl-preview-api-check</title>",
    "<style>body{margin:0;background:#000;color:#ccc;font:12px monospace}" +
      "canvas{display:block}pre{white-space:pre-wrap}</style></head><body>",
    "<pre id='metrics'>pending</pre>",
    // 数据走 JSON script 标签：不拼字符串，避免占位符被注释里的同名 token 抢掉
    `<script id="payload" type="application/json">${escape(payload)}</script>`,
    `<script>${escape(rowsBundle)}</script>`,
    `<script>${escape(clientBundle)}</script>`,
    `<script>${page}</script>`,
    "</body></html>",
  ].join("\n");
  writeFileSync(path.join(OUT, "harness.html"), html, "utf8");
  console.log(`[harness] ${path.relative(ROOT, path.join(OUT, "harness.html"))}`);
}
// ---------- 本地静态服务（/report 收页面 metrics） ----------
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
            rejectReport(new Error(`/report 的 JSON 解析失败：${error.message}`));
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
// ---------- headless Edge ----------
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
  const gates = {
    mae: false, iou: false, fullMae: false, fullIou: false, foregroundMae: false,
    determinism: false, latencySamples: false, latencyMedian: false,
    latencyWorst: false, imageFallback: false, sizeFallback: false,
    particleFallback: false, webglFallback: false, flagOff: false, flagOn: false,
    contact: false,
  };
  if (!metrics) {
    failures.push("页面没有回传 metrics");
    return { metrics, accept: ACCEPT, gates, failures };
  }
  if (!metrics.ready) failures.push("#metrics 没标记 ready");
  if (Array.isArray(metrics.errors) && metrics.errors.length > 0) {
    failures.push(`页面内报错：${metrics.errors.join(" | ")}`);
  }
  const worst = metrics.worst ?? {};
  const latency = metrics.latency ?? {};
  const fallbacks = metrics.fallbacks ?? {};
  const flags = metrics.flags ?? {};
  gates.mae = Number(worst.mae) <= ACCEPT.mae;
  if (!gates.mae) failures.push(`整帧 MAE ${show(worst.mae)} 超阈 ${ACCEPT.mae}` +
    `（差 ${show(worst.mae - ACCEPT.mae)}）`);
  gates.iou = Number(worst.iou) >= ACCEPT.iou;
  if (!gates.iou) failures.push(`alpha IoU ${show(worst.iou)} 低于 ${ACCEPT.iou}` +
    `（差 ${show(ACCEPT.iou - worst.iou)}）`);
  const full = metrics.full ?? {};
  const foreground = metrics.foreground ?? {};
  gates.fullMae = Number(full.mae) <= ACCEPT.mae;
  if (!gates.fullMae) failures.push(`材质+粒子 vs 2D 烘焙帧 MAE ${show(full.mae)} 超阈 ` +
    `${ACCEPT.mae}（差 ${show(full.mae - ACCEPT.mae)}）`);
  gates.fullIou = Number(full.iou) >= ACCEPT.iou;
  if (!gates.fullIou) failures.push(`材质+粒子 vs 2D 烘焙帧 IoU ${show(full.iou)} 低于 ` +
    `${ACCEPT.iou}（差 ${show(ACCEPT.iou - full.iou)}）`);
  gates.foregroundMae = Number(foreground.mae) <= ACCEPT.foregroundMae;
  if (!gates.foregroundMae) failures.push(`粒子前景并集 MAE ${show(foreground.mae)} 超阈 ` +
    `${ACCEPT.foregroundMae}（差 ${show(foreground.mae - ACCEPT.foregroundMae)}）`);
  gates.determinism = metrics.determinism?.equal === true;
  if (!gates.determinism) failures.push(`同一帧两次读回哈希不一致（${metrics.determinism?.a} vs ` +
    `${metrics.determinism?.b}）`);
  gates.latencySamples = Number(latency.samples) >= MIN_SAMPLES;
  if (!gates.latencySamples) failures.push(`延迟样本不足：${show(latency.samples)} < ${MIN_SAMPLES}`);
  gates.latencyMedian = Number(latency.medianMs) <= ACCEPT.medianMs;
  if (!gates.latencyMedian) failures.push(`参数覆盖中位 ${show(latency.medianMs)}ms 超阈 ${ACCEPT.medianMs}ms` +
    `（差 ${show(latency.medianMs - ACCEPT.medianMs)}ms）`);
  gates.latencyWorst = Number(latency.worstMs) <= ACCEPT.worstMs;
  if (!gates.latencyWorst) failures.push(`参数覆盖最差 ${show(latency.worstMs)}ms 超阈 ${ACCEPT.worstMs}ms` +
    `（差 ${show(latency.worstMs - ACCEPT.worstMs)}ms）`);
  gates.webglFallback = fallbacks.webgl2 === true && fallbacks.contextLoss === true;
  gates.imageFallback = fallbacks.image === true;
  gates.sizeFallback = fallbacks.size === true;
  gates.particleFallback = fallbacks.particle === true;
  if (!gates.webglFallback) failures.push("无 WebGL2 或上下文丢失时没回退（create null / onFatal）");
  if (!gates.imageFallback) failures.push("文字层图 404 时那一行没标记 failed（会白等）");
  if (!gates.sizeFallback) failures.push("文字层图尺寸不符时那一行没标记 failed");
  if (!gates.particleFallback) failures.push("粒子图 404 时那一行没标记 failed（会少一层还照画）");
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
  gates.contact = typeof metrics.contact === "string" && metrics.contact.startsWith("data:image/png");
  if (!gates.contact) failures.push("contact 拼图没生成");
  return { metrics, accept: ACCEPT, gates, failures };
}
// ---------- 输出 ----------
function diskStats() {
  // 磁盘增量：粒子层是这期新增的，一行材料总大小也记上，以后涨了有据可查
  try {
    const payload = JSON.parse(readFileSync(path.join(OUT, "payload.json"), "utf8"));
    const particles = (payload.frames ?? []).map((frame) => frame.particle);
    const texts = (payload.frames ?? []).map((frame) => frame.text);
    const sizeOf = (name) => statSync(path.join(OUT, name)).size;
    const particleTotal = particles.reduce((sum, name) => sum + sizeOf(name), 0);
    const textTotal = texts.reduce((sum, name) => sum + sizeOf(name), 0);
    return { particleFrames: particles.length,
             particleAvgBytes: particleTotal / Math.max(particles.length, 1),
             particleTotalBytes: particleTotal,
             textTotalBytes: textTotal };
  } catch {
    return null;
  }
}
function writeOutputs(result) {
  const metrics = result.metrics;
  const disk = diskStats();
  result.disk = disk;
  if (metrics) metrics.disk = disk;
  if (metrics?.contact) {
    writeFileSync(path.join(OUT, "contact.png"),
                  Buffer.from(String(metrics.contact).split(",")[1], "base64"));
  }
  for (const name of ["gl", "baked", "diff"]) {
    const dataUrl = metrics?.sampleFull?.[name];
    if (typeof dataUrl === "string" && dataUrl.startsWith("data:image/png")) {
      writeFileSync(path.join(OUT, `full_${name}.png`),
                    Buffer.from(dataUrl.split(",")[1], "base64"));
    }
  }
  for (const name of ["gl", "mat", "diff"]) {
    const dataUrl = metrics?.sample?.[name];
    if (typeof dataUrl === "string" && dataUrl.startsWith("data:image/png")) {
      writeFileSync(path.join(OUT, `sample_${name}.png`),
                    Buffer.from(dataUrl.split(",")[1], "base64"));
    }
  }
  writeFileSync(path.join(OUT, "metrics.json"), JSON.stringify({
    generatedAt: new Date().toISOString(),
    acceptance: result.accept,
    metrics: metrics ? { ...metrics, contact: undefined } : null,
    gates: result.gates,
    failures: result.failures,
    passed: result.failures.length === 0,
  }, null, 2), "utf8");
  writeFileSync(path.join(OUT, "report.md"), buildReport(result), "utf8");
}
function buildReport(result) {
  const metrics = result.metrics ?? {};
  const worst = metrics.worst ?? {};
  const latency = metrics.latency ?? {};
  const fps = metrics.fps ?? {};
  const disk = metrics.disk ?? {};
  return [
    "# Phase 2/2.5 集成实测：WebGL（材质+粒子）vs CPU 整帧基准", "",
    `生成时间：${new Date().toISOString()}`,
    "复现：`node scripts/bench/gl_preview_api_check.mjs`", "",
    `- 帧数：${(metrics.frames ?? []).length}（渲染分辨率 ${JSON.stringify(metrics.canvas ?? [])}，` +
      `展示尺寸 ${JSON.stringify(metrics.view ?? [])}）`,
    `- **参考 2 · 材质门禁回归：MAE ${show(worst.mae)}/255（≤${ACCEPT.mae}）/ ` +
      `IoU ${show(worst.iou)}（≥${ACCEPT.iou}）**（基准=CPU 材质段减粒子，Phase 1 口径）`,
    `- 展示口径（放大到 540×960 后 vs 生产 2D 烘焙帧）：MAE ${show(metrics.display?.mae)} / ` +
      `IoU ${show(metrics.display?.iou)}（信息项）`,
    `- **材质+粒子 vs CPU 整帧基准（门禁，四舍五入口径）：MAE ${show(metrics.full?.mae)}/255 ` +
      `（≤${ACCEPT.mae}）/ IoU ${show(metrics.full?.iou)}（≥${ACCEPT.iou}）**`,
    `- 参考（不入闸）：vs 生产 2D 烘焙帧（PNG 截断量化）MAE ${show(metrics.production?.mae)} ` +
      `/ IoU ${show(metrics.production?.iou)}`,
    `- **粒子前景并集 MAE（门禁）：${show(metrics.foreground?.mae)}/255 ` +
      `（≤${ACCEPT.foregroundMae}）**`,
    `- 确定性：同帧两次读回哈希一致 = ${metrics.determinism?.equal}`,
    `- 磁盘：粒子图 ${disk?.particleFrames ?? "?"} 帧、平均 ` +
      `${show(Math.round((disk?.particleAvgBytes ?? 0) / 10.24) / 100)}KB、合计 ` +
      `${show(Math.round((disk?.particleTotalBytes ?? 0) / 1024))}KB；` +
      `文字层合计 ${show(Math.round((disk?.textTotalBytes ?? 0) / 1024))}KB`,
    `- 参数覆盖延迟（60 次，gl.finish + 读 1 像素）：中位 ${show(latency.medianMs)}ms` +
      `（≤${ACCEPT.medianMs}）/ 最差 ${show(latency.worstMs)}ms（≤${ACCEPT.worstMs}）`,
    `- 连续 draw 吞吐：${show(fps.avgDrawMs)}ms/帧 ≈ ${show(fps.fps)}fps（信息项，非门禁）`,
    `- 回退：无 WebGL2/上下文丢失=${result.gates.webglFallback}、图 404=${result.gates.imageFallback}、` +
      `尺寸不符=${result.gates.sizeFallback}、粒子图 404=${result.gates.particleFallback}`,
    `- flag：默认 auto、URL>存储>auto、无 WebGL2 回退（明细见 metrics.json 的 flags）`,
    "", "## 口径", "",
    "- 门禁 1：GL 渲染分辨率上，**材质+粒子**直通 alpha 字节 vs 同一次生产 `render_snow` 调用",
    "  + 四舍五入量化的 CPU 整帧基准；黑底合成 RGB MAE；alpha IoU = alpha>8/255 交并比。",
    "- 为什么不拿生产烘焙帧当门禁：烘焙 PNG 是**截断**量化，GL 是四舍五入；CPU 对 CPU 同口径",
    "  的 alpha>8 IoU 上限也只有 0.92~0.935（量化天花板），烘焙帧只报参考数字。",
    "- 门禁 2：粒子前景并集（两边 alpha>8 的并集像素）上的黑底合成 RGB MAE。",
    "- 门禁 3（回归）：GL 材质 vs CPU 材质基准（减粒子），证明加粒子没把材质数字搞坏。",
    "- 延迟 = 参数覆盖（radius/intensity/sweep/tint）→ 重算标量 + render + blit →",
    "  `gl.finish()` + 读 1 像素排空 GPU 队列；不含 vsync（headless 没有）。",
    "- 渲染分辨率与 2D 烘焙一致（预览小画布），清晰度上限就是现在的 2D 预览；",
    "  想要更清晰要单独开 540×960 GL 渲染（不在本次范围）。",
    "", `**结论：${result.failures.length === 0 ? "pass" : "fail"}**`,
  ].join("\n");
}
function printSummary(result) {
  const metrics = result.metrics;
  if (metrics) {
    console.log(`[frames] 对比 ${(metrics.frames ?? []).length} 帧，` +
      `画布 ${JSON.stringify(metrics.canvas ?? [])} → 视图 ${JSON.stringify(metrics.view ?? [])}`);
    console.log(`[mae] 最差 ${show(metrics.worst?.mae)}/255（≤${ACCEPT.mae}，渲染分辨率，基准=材质段减粒子）`);
    console.log(`[iou] 最低 ${show(metrics.worst?.iou)}（≥${ACCEPT.iou}）`);
    console.log(`[display] 放大到 540×960 后 vs 材质基准：MAE ${show(metrics.display?.mae)}` +
      ` / IoU ${show(metrics.display?.iou)}（信息项）`);
    console.log(`[full] 材质+粒子 vs CPU 整帧基准：MAE ${show(metrics.full?.mae)}` +
      `（≤${ACCEPT.mae}） / IoU ${show(metrics.full?.iou)}（≥${ACCEPT.iou}）`);
    console.log(`[production] vs 生产 2D 烘焙帧（截断量化，不入闸）：MAE ` +
      `${show(metrics.production?.mae)} / IoU ${show(metrics.production?.iou)}`);
    console.log(`[foreground] 粒子前景并集 MAE ${show(metrics.foreground?.mae)}` +
      `（≤${ACCEPT.foregroundMae}）`);
    console.log(`[determinism] 同帧两次哈希一致=${metrics.determinism?.equal}`);
    console.log(`[disk] 粒子 ${metrics.disk?.particleFrames} 帧、平均 ` +
      `${show(Math.round((metrics.disk?.particleAvgBytes ?? 0) / 10.24) / 100)}KB、合计 ` +
      `${show(Math.round((metrics.disk?.particleTotalBytes ?? 0) / 1024))}KB`);
    console.log(`[latency] 中位 ${show(metrics.latency?.medianMs)}ms（≤${ACCEPT.medianMs}）` +
      ` 最差 ${show(metrics.latency?.worstMs)}ms（≤${ACCEPT.worstMs}）` +
      ` 样本 ${show(metrics.latency?.samples)}`);
    console.log(`[fps] 连续 draw 平均 ${show(metrics.fps?.avgDrawMs)}ms/帧 → ` +
      `${show(metrics.fps?.fps)}fps（信息项）`);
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
