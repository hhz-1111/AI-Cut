#!/usr/bin/env node
/**
 * WebGL2 Phase 1 验证：CPU 材质基准(fixture) → 打包 GL 模块 → headless Edge 渲染 →
 * readPixels 回传 → MAE / alpha IoU / 单帧耗时 → workspace/reports/gl_preview/。
 *
 * 口径（Lead 定的，别自己放宽）：
 *   · 整帧 MAE = 合成到黑底（rgb*alpha）后的 RGB 平均绝对差；
 *     CPU 基准 = 生产代码路径减粒子（Phase 1 不搬粒子层，见 gl_fixtures.py）。
 *   · alpha IoU = alpha>8/255 的交并比（和 scripts/bench/effect_parity.py 同口径）。
 *   · vs 完整 CPU 帧（含粒子）只作参考数字，不入闸。
 *
 * 用法：node scripts/bench/gl_preview_check.mjs [--frames N] [--force] [--keep-build]
 */

import { spawnSync } from "node:child_process";
import { copyFileSync, existsSync, mkdirSync, mkdtempSync, readFileSync, rmSync,
         writeFileSync } from "node:fs";
import { tmpdir } from "node:os";
import path from "node:path";
import { fileURLToPath, pathToFileURL } from "node:url";

const ROOT = path.resolve(path.dirname(fileURLToPath(import.meta.url)), "../..");
const OUT = path.join(ROOT, "workspace/reports/gl_preview");
const FIXTURES = path.join(OUT, "fixtures");
const SHOTS = path.join(OUT, "shots");
const EDGE = "C:\\Program Files (x86)\\Microsoft\\Edge\\Application\\msedge.exe";
const ACCEPT = { mae: 3, iou: 0.98, frameMs: 5 };
const LOOP_FRAMES = 120;

const options = parseArgs(process.argv.slice(2));

function parseArgs(args) {
  const parsed = { frames: 3, force: false, keepBuild: false };
  args.forEach((arg, index) => {
    if (arg === "--frames") parsed.frames = Number(args[index + 1]) || 3;
    if (arg === "--force") parsed.force = true;
    if (arg === "--keep-build") parsed.keepBuild = true;
  });
  return parsed;
}

function main() {
  mkdirSync(SHOTS, { recursive: true });
  ensureFixtures();
  const manifest = readJson(path.join(FIXTURES, "manifest.json"));
  const frames = loadFrames(manifest).slice(0, options.frames);
  const build = buildBundles();
  const page = writeHarness(build, manifest, frames);
  const result = runEdge(page);
  report(result);
  if (!options.keepBuild) rmSync(build.dir, { recursive: true, force: true });
}

// ---------- fixture / 打包 ----------

function pythonPath() {
  const venv = path.join(ROOT, ".venv/Scripts/python.exe");
  if (existsSync(venv)) return venv;
  return process.platform === "win32" ? "py" : "python3";
}

/** Python 输出统一 UTF-8：Windows 管道默认 GBK，中文日志会变乱码。 */
function pythonEnv() {
  return { ...process.env, PYTHONIOENCODING: "utf-8" };
}

function ensureFixtures() {
  if (!options.force && existsSync(path.join(FIXTURES, "manifest.json"))) {
    console.log(`[fixture] 复用 ${path.relative(ROOT, FIXTURES)}（--force 重导）`);
    return;
  }
  const run = spawnSync(pythonPath(), ["scripts/bench/gl_fixtures.py", "--out", OUT, "--force"],
                        { cwd: ROOT, encoding: "utf8", env: pythonEnv() });
  console.log(run.stdout.trim());
  if (run.status !== 0) {
    throw new Error(`fixture 导出失败：${run.stderr || run.stdout}`);
  }
}

function buildBundles() {
  const dir = mkdtempSync(path.join(tmpdir(), "gl-preview-build-"));
  const modules = [["src/preview/gl/effects/snow.ts", "SnowGL"],
                   ["src/preview/gl/context.ts", "SnowContext"]];
  const sources = {};
  for (const [entry, name] of modules) {
    const run = spawnSync(process.execPath,
                          ["apps/web/node_modules/vite/bin/vite.js", "build",
                           "--config", "scripts/bench/vite.gl.config.mjs"],
                          { cwd: ROOT, encoding: "utf8",
                            env: { ...process.env,
                                   GL_ENTRY: path.join(ROOT, "apps/web", entry),
                                   GL_NAME: name, GL_BUNDLE_OUT: dir } });
    if (run.status !== 0) {
      throw new Error(`打包 ${entry} 失败：${run.stderr || run.stdout}`);
    }
    sources[name] = readFileSync(path.join(dir, `${name}.js`), "utf8");
  }
  console.log(`[build] iife 打包完成（SnowGL + SnowContext）`);
  return { dir, sources };
}

function loadFrames(manifest) {
  return manifest.frames.map((frame) => {
    const params = readJson(path.join(FIXTURES, frame.json));
    params.canvas = manifest.canvas;
    params.roi = manifest.roi;
    const textPath = path.join(FIXTURES, frame.text);
    return {
      index: frame.index,
      progress: frame.progress,
      params,
      text: { file: textPath, width: params.text.width, height: params.text.height },
    };
  });
}

// ---------- harness ----------

function writeHarness(build, manifest, frames) {
  const payload = {
    canvas: manifest.canvas,
    frames: frames.map((frame) => ({
      index: frame.index,
      progress: frame.progress,
      params: frame.params,
      text: { width: frame.text.width, height: frame.text.height,
              b64: readFileSync(frame.text.file).toString("base64") },
    })),
  };
  const page = [
    "<!doctype html><html><head><meta charset='utf-8'><title>snow-gl-check</title></head>",
    "<body><pre id='result'>pending</pre>",
    `<script>${build.sources.SnowContext}</script>`,
    `<script>${build.sources.SnowGL}</script>`,
    `<script>var PAYLOAD = ${JSON.stringify(payload)};</script>`,
    `<script>${PAGE_SCRIPT}</script>`,
    "</body></html>",
  ].join("\n");
  const file = path.join(OUT, "harness.html");
  writeFileSync(file, page, "utf8");
  return file;
}

function runEdge(page) {
  const run = spawnSync(EDGE, ["--headless=new", "--disable-gpu-sandbox", "--no-sandbox",
                               "--window-size=360,640", "--dump-dom",
                               pathToFileURL(page).href],
                        { encoding: "utf8", maxBuffer: 512 * 1024 * 1024 });
  if (run.status !== 0) throw new Error(`headless Edge 失败：${run.stderr || ""}`);
  const match = (run.stdout || "").match(/<pre id="result">([\s\S]*?)<\/pre>/);
  if (!match) throw new Error("DOM 里没找到 <pre id='result'>");
  const result = JSON.parse(match[1]);
  if (result.errors && result.errors.length > 0) {
    throw new Error(`页面内报错：${result.errors.join(" | ")}`);
  }
  return result;
}

/** 浏览器里同步跑完：GL 渲染 + readPixels + PNG + 120 帧循环 + 回退用例。 */
const PAGE_SCRIPT = `(function () {
  var LOOP = ${LOOP_FRAMES};
  var errors = [];
  var result = { errors: errors };
  function decode(b64) {
    var raw = atob(b64), out = new Uint8Array(raw.length);
    for (var i = 0; i < raw.length; i++) out[i] = raw.charCodeAt(i);
    return out;
  }
  function encode(bytes) {
    var parts = [], size = 0x8000;
    for (var i = 0; i < bytes.length; i += size) {
      parts.push(String.fromCharCode.apply(null, bytes.subarray(i, i + size)));
    }
    return btoa(parts.join(""));
  }
  function hash(bytes) {
    var value = 2166136261;
    for (var i = 0; i < bytes.length; i++) { value ^= bytes[i]; value = (value * 16777619) >>> 0; }
    return value.toString(16);
  }
  function toPng(frame) {
    var canvas = document.createElement("canvas");
    canvas.width = frame.width; canvas.height = frame.height;
    var context = canvas.getContext("2d");
    var image = context.createImageData(frame.width, frame.height);
    image.data.set(frame.rgba);
    context.putImageData(image, 0, 0);
    return canvas.toDataURL("image/png");
  }
  try {
    var canvas = document.createElement("canvas");
    canvas.width = PAYLOAD.canvas[0]; canvas.height = PAYLOAD.canvas[1];
    document.body.appendChild(canvas);
    var gl = SnowContext.createGlContext(canvas);
    if (!gl) throw new Error("createGlContext 返回 null");
    result.info = SnowContext.describeGl(gl);
    var renderer = SnowGL.SnowMaterialRenderer.create(gl, { floatTargets: result.info.floatTargets });
    if (!renderer) throw new Error("SnowMaterialRenderer.create 返回 null");
    var frames = PAYLOAD.frames.map(function (frame) {
      return {
        index: frame.index,
        layer: { width: frame.text.width, height: frame.text.height, data: decode(frame.text.b64) },
        params: frame.params,
      };
    });
    // 预热：shader 编译/FBO 分配都在计时之外，计时只量稳态。
    renderer.render(frames[0].layer, frames[0].params);
    renderer.readFrame();
    result.frames = frames.map(function (frame) {
      var start = performance.now();
      renderer.render(frame.layer, frame.params);
      var out = renderer.readFrame();
      var ms = performance.now() - start;
      return { index: frame.index, ms: ms, rgba: encode(out.rgba), png: toPng(out) };
    });
    var loopStart = performance.now();
    for (var i = 0; i < LOOP; i++) {
      var current = frames[i % frames.length];
      renderer.render(current.layer, current.params);
    }
    gl.finish();   // 不 finish 只量到 CPU 提交时间，GPU 还在队列里，数字会假
    // finish 在 ANGLE/D3D11 上不保证同步，再读 1 个像素把 GPU 队列彻底排空。
    gl.readPixels(0, 0, 1, 1, gl.RGBA, gl.UNSIGNED_BYTE, new Uint8Array(4));
    result.loopMs = (performance.now() - loopStart) / LOOP;
    var stableFrame = frames[frames.length > 1 ? 1 : 0];
    renderer.render(stableFrame.layer, stableFrame.params);
    var hashA = hash(renderer.readFrame().rgba);
    renderer.render(stableFrame.layer, stableFrame.params);
    var hashB = hash(renderer.readFrame().rgba);
    result.determinism = { hashA: hashA, hashB: hashB, equal: hashA === hashB };
    var returnedNull = false;
    try {
      returnedNull = SnowContext.createGlContext({ getContext: function () { return null; } }) === null
        && SnowContext.createGlContext({ getContext: function () { throw new Error("boom"); } }) === null;
    } catch (error) { errors.push("回退用例抛异常：" + error); }
    result.fallback = {
      returnedNull: returnedNull,
      rendererNull: SnowGL.SnowMaterialRenderer.create(null, { floatTargets: false }) === null,
    };
    renderer.dispose();
  } catch (error) {
    errors.push(String((error && error.stack) || error));
  }
  document.getElementById("result").textContent = JSON.stringify(result);
})();`;

// ---------- 指标 ----------

function report(result) {
  const frames = loadFrames(readJson(path.join(FIXTURES, "manifest.json")))
    .slice(0, options.frames);
  const scored = frames.map((frame, index) => {
    const gl = Buffer.from(result.frames[index].rgba, "base64");
    const cpu = readFileSync(path.join(FIXTURES, `cpu_${String(frame.index).padStart(2, "0")}.rgba`));
    const complete = readFileSync(
      path.join(FIXTURES, `cpu_full_${String(frame.index).padStart(2, "0")}.rgba`));
    const metrics = compare(gl, cpu);
    return {
      index: frame.index,
      progress: frame.progress,
      mae: round(metrics.mae, 3),
      alphaIou: round(metrics.iou, 4),
      frameMs: round(result.frames[index].ms, 3),
      referenceMaeVsFullCpu: round(compare(gl, complete).mae, 3),
      png: result.frames[index].png,
    };
  });
  const gate = {
    mae: Math.max(...scored.map((item) => item.mae)) <= ACCEPT.mae,
    iou: Math.min(...scored.map((item) => item.alphaIou)) >= ACCEPT.iou,
    frameMs: Math.max(...scored.map((item) => item.frameMs)) <= ACCEPT.frameMs,
    loop: result.loopMs <= ACCEPT.frameMs,
    determinism: result.determinism.equal,
    fallback: result.fallback.returnedNull && result.fallback.rendererNull,
  };
  const metrics = {
    generatedAt: new Date().toISOString(),
    acceptance: ACCEPT,
    gpu: { renderer: result.info.renderer, floatTargets: result.info.floatTargets,
           precisionPath: result.info.floatTargets ? "RGBA16F" : "RGBA8" },
    frames: scored.map(({ png, ...rest }) => rest),
    worst: {
      mae: Math.max(...scored.map((item) => item.mae)),
      alphaIou: Math.min(...scored.map((item) => item.alphaIou)),
      frameMs: Math.max(...scored.map((item) => item.frameMs)),
    },
    loop: { frames: LOOP_FRAMES, avgMs: round(result.loopMs, 3) },
    determinism: result.determinism,
    fallback: result.fallback,
    gates: gate,
    passed: Object.values(gate).every(Boolean),
  };
  writeOutputs(scored, metrics);
  printSummary(scored, metrics);
  process.exitCode = metrics.passed ? 0 : 1;
}

/** 黑底合成后的 RGB 平均绝对差 + alpha>8 的 IoU（effect_parity 同口径）。 */
function compare(glPixels, cpuPixels) {
  let sum = 0, diffCount = 0, intersection = 0, union = 0;
  for (let index = 0; index < cpuPixels.length; index += 4) {
    const cpuAlpha = cpuPixels[index + 3], glAlpha = glPixels[index + 3];
    for (let channel = 0; channel < 3; channel += 1) {
      sum += Math.abs(Math.round(cpuPixels[index + channel] * cpuAlpha / 255)
        - Math.round(glPixels[index + channel] * glAlpha / 255));
      diffCount += 1;
    }
    const cpuInside = cpuAlpha > 8, glInside = glAlpha > 8;
    if (cpuInside || glInside) union += 1;
    if (cpuInside && glInside) intersection += 1;
  }
  return { mae: sum / diffCount, iou: union > 0 ? intersection / union : 1 };
}

function round(value, digits) {
  const factor = 10 ** digits;
  return Math.round(value * factor) / factor;
}

// ---------- 落盘 ----------

function writeOutputs(scored, metrics) {
  scored.forEach((frame) => {
    const name = `gl_${String(frame.index).padStart(2, "0")}`;
    writeFileSync(path.join(SHOTS, `${name}.png`),
                  Buffer.from(frame.png.replace(/^data:image\/png;base64,/, ""), "base64"));
    copyFileSync(path.join(FIXTURES, `cpu_${String(frame.index).padStart(2, "0")}.png`),
                 path.join(SHOTS, `cpu_${String(frame.index).padStart(2, "0")}.png`));
  });
  writeFileSync(path.join(OUT, "metrics.json"), JSON.stringify(metrics, null, 2), "utf8");
  writeFileSync(path.join(OUT, "report.md"), buildReport(scored, metrics), "utf8");
  if (scored.length < 3) return;   // 只跑 1 帧做冒烟时没有 contact 需要的 3 张图
  const contact = spawnSync(pythonPath(), ["scripts/bench/gl_fixtures.py", "--contact",
                                           "--dir", OUT],
                            { cwd: ROOT, encoding: "utf8", env: pythonEnv() });
  if (contact.status !== 0) {
    console.error(`[contact] 失败：${contact.stderr || contact.stdout}`);
  }
}

function buildReport(scored, metrics) {
  const rows = scored.map((frame) =>
    `| ${frame.index} | ${frame.progress} | ${frame.mae} | ${frame.alphaIou} | ` +
    `${frame.frameMs} | ${frame.referenceMaeVsFullCpu} |`).join("\n");
  return [
    "# Phase 1 实测：snow 材质段 WebGL2 vs CPU", "",
    `生成时间：${metrics.generatedAt}`,
    `GPU：${metrics.gpu.renderer}`,
    `中间 pass 精度：${metrics.gpu.precisionPath}`,
    `复现：\`node scripts/bench/gl_preview_check.mjs\`（首次会先导 fixture）`, "",
    "> 口径：整帧 MAE = 黑底合成 rgb*alpha 后 RGB 平均绝对差（0~255）；",
    "> CPU 基准 = `snow_effect` 生产函数减粒子层（Phase 1 不搬粒子，见 `gl_fixtures.py`）；",
    "> alpha IoU = alpha>8/255 交并比。最后一列「vs 含粒子完整帧」只作参考，不入闸 ——",
    "> 粒子层本身对整帧均值贡献只有 ~0.2/255（稀疏小点），所以参考值和材质段基准同量级。", "",
    "| 帧 | progress | MAE(≤3) | alpha IoU(≥0.98) | 单帧 ms(≤5) | 参考 MAE(含粒子) |",
    "| --- | --- | --- | --- | --- | --- |", rows, "",
    `- 120 帧循环均值：${metrics.loop.avgMs} ms/帧（不读回，末尾 gl.finish + 读 1 像素排空 GPU 队列）`,
    `- 确定性：同一帧两次 readPixels 哈希 ${metrics.determinism.hashA} / ` +
    `${metrics.determinism.hashB}（${metrics.determinism.equal ? "一致" : "不一致"}）`,
    `- 无 WebGL2 回退：createGlContext 返回 null=${metrics.fallback.returnedNull}，` +
    `SnowMaterialRenderer.create(null)=null=${metrics.fallback.rendererNull}`, "",
    "> 回读是 8bit 直通 alpha：alpha≈0 的区域，直通 RGB 是 `预乘/alpha` 放大后的值，",
    "> 看着有环状噪点但合成后不可见（contact.png 按黑底合成显示，和 MAE 同口径）。", "",
    `**结论：${metrics.passed ? "三条门禁全过" : "有门禁未过"}**`,
  ].join("\n");
}

function printSummary(scored, metrics) {
  console.log(`[gpu] ${metrics.gpu.renderer} | 中间精度 ${metrics.gpu.precisionPath}`);
  scored.forEach((frame) => {
    console.log(`[frame ${frame.index}] p=${frame.progress} MAE=${frame.mae}/255 ` +
      `IoU=${frame.alphaIou} 单帧=${frame.frameMs}ms 含粒子参考MAE=${frame.referenceMaeVsFullCpu}`);
  });
  console.log(`[loop] 120 帧均值 ${metrics.loop.avgMs}ms/帧`);
  console.log(`[determinism] 两次哈希 ${metrics.determinism.equal ? "一致" : "不一致"}`);
  const gates = metrics.gates;
  const line = (name, ok, detail) =>
    console.log(`[gate] ${name}: ${ok ? "PASS" : "FAIL"} (${detail})`);
  line("整帧 MAE ≤3/255", gates.mae, `worst=${metrics.worst.mae}`);
  line("alpha IoU ≥0.98", gates.iou, `worst=${metrics.worst.alphaIou}`);
  line("单帧 ≤5ms（含 readPixels）", gates.frameMs, `worst=${metrics.worst.frameMs}ms`);
  line("120 帧均值 ≤5ms", gates.loop, `avg=${metrics.loop.avgMs}ms`);
  line("确定性", gates.determinism, "同帧两次 readPixels 一致");
  line("无 WebGL2 回退", gates.fallback, "返回 null、不抛异常");
  console.log(`[report] ${path.relative(ROOT, OUT)}`);
}

function readJson(file) {
  return JSON.parse(readFileSync(file, "utf8"));
}

main();

