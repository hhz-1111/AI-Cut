/**
 * snow 材质 WebGL2 手感验证页（独立调试页，不是产品预览，不进编辑器）。
 *
 * 复用 Phase 1 的 `context.ts` / `shader.ts` / `effects/snow.ts`：
 *   1. `debugPreviewParams.ts` 把滑块状态组装成 `SnowParams`（曲线不在这里算）；
 *   2. canvas 2D 栅格一行中文当文字层纹理（手感验证用，非像素对齐）；
 *   3. 每帧 `render()` → 取输出纹理 → 自己的全屏 blit 上屏（零回读）。
 *
 * 两个出口：`#metrics`（headless 检查脚本读的 JSON）和 `#hud`（人眼看的实时指标）。
 *
 * 口径（和 `scripts/bench/gl_debug_check.mjs` 一致）：
 * · 延迟 = slider input 事件 → 重算标量 + render + blit → gl.finish + 读 1 像素排空；
 *   取最近 60 次中位/最差。headless 无 vsync，所以不含"等垂直同步"。
 * · FPS = 120 次连续 draw（render + blit）平均耗时换算（同 Phase 1 §6 口径）；
 *   HUD 里另显示 rAF 实测帧率，两个数不混。
 */

import { getGlContext } from "./context";
import type { GlInfo } from "./context";
import { SnowMaterialRenderer } from "./effects/snow";
import type { SnowTextLayer } from "./effects/snow";
import { beginPass, createFullscreenVao, createProgram, drawFullscreen } from "./shader";
import { createDebugPanel, showFallbackPanel } from "./debugPreviewPanel";
import type { DebugPanel, DebugParamName, DebugState } from "./debugPreviewPanel";
import {
  CANVAS_HEIGHT, CANVAS_WIDTH, CHANGED_STATE, DEFAULT_STATE, FONT_PX, TEXT, TEXT_CENTER_Y,
  buildParams,
} from "./debugPreviewParams";

const LATENCY_SAMPLES = 60;
const LATENCY_TOTAL = 120;
const FPS_FRAMES = 120;

/** 上屏 pass：把 snow 的输出纹理画到 canvas。黑底合成，和 Phase 1 的 contact 图同口径。 */
const DISPLAY_FS = `#version 300 es
precision highp float;
uniform sampler2D uFrame;
out vec4 outColor;
void main() {
  ivec2 size = textureSize(uFrame, 0);
  ivec2 p = ivec2(floor(gl_FragCoord.xy));
  // FBO 底行存的是文字层顶行（Phase 1 readPixels 的约定），上屏要翻 Y，否则字是倒的
  vec4 straight = texelFetch(uFrame, ivec2(p.x, size.y - 1 - p.y), 0);
  outColor = vec4(straight.rgb * straight.a, 1.0);
}`;

const pageErrors: string[] = [];
window.addEventListener("error", (event) => pageErrors.push(String(event.message)));
window.addEventListener("unhandledrejection", (event) => pageErrors.push(String(event.reason)));

type TextLayer = { layer: SnowTextLayer; box: readonly [number, number, number, number] };
type LatencySummary = { count: number; median: number; worst: number };
type FpsSummary = { fps: number; avgDrawMs: number };

type Display = {
  program: WebGLProgram;
  vao: WebGLVertexArrayObject;
  frameLocation: WebGLUniformLocation;
};

type Session = {
  gl: WebGL2RenderingContext;
  renderer: SnowMaterialRenderer;
  display: Display;
  text: TextLayer;
  state: DebugState;
  params: ReturnType<typeof buildParams>;
  latencies: number[];
  dirty: boolean;
};

function startDebugPreview(): void {
  const metricsElement = findElement("metrics");
  const state = readState();
  if (new URLSearchParams(location.search).has("force-no-webgl2")) forceGetContextNull();
  const context = getGlContext(findElement<HTMLCanvasElement>("preview"));
  if (!context) {
    renderFallback(metricsElement, "createGlContext 返回 null（WebGL2 不可用）");
    return;
  }
  const renderer = SnowMaterialRenderer.create(context.gl, {
    floatTargets: context.info.floatTargets,
  });
  if (!renderer) {
    renderFallback(metricsElement, "snow 材质 shader 编译/链接失败");
    return;
  }
  const text = rasterizeText();
  const session: Session = {
    gl: context.gl, renderer, display: createDisplay(context.gl), text, state,
    params: buildParams(state, text.box), latencies: [], dirty: false,
  };
  runSession(session, context.info, metricsElement);
}

function runSession(session: Session, info: GlInfo, metricsElement: HTMLElement): void {
  const panel = createDebugPanel(findElement("panel"), session.state,
    (name, value) => applyParam(session, name, value));
  panel.setGpu(`GPU：${info.renderer}\n${info.floatTargets ? "中间精度 RGBA16F" : "无 float RT，走 RGBA8"}`);
  warmUp(session);
  const fps = measureFps(session);
  const latency = measureLatency(session, panel);
  restoreState(session, panel);
  metricsElement.textContent = JSON.stringify(buildMetrics(session, info, latency, fps));
  refreshHud(panel, session, fps.fps, 0);
  startLiveLoop(session, panel, fps.fps);
}

// ---------- 渲染 / 上屏 ----------

function drawFrame(session: Session): void {
  session.renderer.render(session.text.layer, session.params);
  present(session);
}

/** 把 renderer 的最终 RGBA8 纹理 blit 到 canvas 默认 framebuffer（零回读）。 */
function present(session: Session): void {
  const texture = session.renderer.getOutputTexture();
  if (!texture) throw new Error("SnowMaterialRenderer 取不到输出纹理（render 之前调用？）");
  const gl = session.gl;
  beginPass(gl, null, CANVAS_WIDTH, CANVAS_HEIGHT);
  gl.useProgram(session.display.program);
  gl.activeTexture(gl.TEXTURE0);
  gl.bindTexture(gl.TEXTURE_2D, texture);
  gl.uniform1i(session.display.frameLocation, 0);
  drawFullscreen(gl, session.display.vao);
}

function createDisplay(gl: WebGL2RenderingContext): Display {
  const program = createProgram(gl, DISPLAY_FS);
  const frameLocation = gl.getUniformLocation(program, "uFrame");
  if (!frameLocation) throw new Error("上屏 shader 缺少 uFrame uniform");
  return { program, vao: createFullscreenVao(gl), frameLocation };
}

// ---------- 文字层（手感用，不做像素对齐） ----------

function rasterizeText(): TextLayer {
  const canvas = document.createElement("canvas");
  canvas.width = CANVAS_WIDTH;
  canvas.height = CANVAS_HEIGHT;
  const context = canvas.getContext("2d", { willReadFrequently: true });
  if (!context) throw new Error("canvas 2D 上下文创建失败");
  const centerX = CANVAS_WIDTH / 2;
  const centerY = CANVAS_HEIGHT * TEXT_CENTER_Y;
  context.font = `600 ${FONT_PX}px "Microsoft YaHei", "Segoe UI", sans-serif`;
  context.textAlign = "center";
  context.textBaseline = "middle";
  context.fillStyle = "#ffffff";
  const metrics = context.measureText(TEXT);
  context.fillText(TEXT, centerX, centerY);
  const pixels = context.getImageData(0, 0, CANVAS_WIDTH, CANVAS_HEIGHT);
  return {
    layer: {
      width: CANVAS_WIDTH, height: CANVAS_HEIGHT,
      data: new Uint8Array(pixels.data.buffer as ArrayBuffer),
    },
    box: inkBox(metrics, centerX, centerY),
  };
}

function inkBox(metrics: TextMetrics, centerX: number, centerY: number):
  readonly [number, number, number, number] {
  const left = Math.max(0, Math.floor(centerX - metrics.actualBoundingBoxLeft));
  const right = Math.min(CANVAS_WIDTH, Math.ceil(centerX + metrics.actualBoundingBoxRight));
  const top = Math.max(0, Math.floor(centerY - metrics.actualBoundingBoxAscent));
  const bottom = Math.min(CANVAS_HEIGHT, Math.ceil(centerY + metrics.actualBoundingBoxDescent));
  return [left, top, right, bottom];
}

// ---------- 参数改动 → 计时 ----------

/** 一次参数改动：重算标量 → render + blit → 排空 GPU 队列，量「改动到画面更新」的真实耗时。 */
function applyParam(session: Session, name: DebugParamName, value: number): void {
  session.state = { ...session.state, [name]: value };
  session.params = buildParams(session.state, session.text.box);
  const started = performance.now();
  drawFrame(session);
  drainGpu(session.gl);
  pushLatency(session, performance.now() - started);
  session.dirty = true;
}

function warmUp(session: Session): void {
  for (let index = 0; index < 3; index += 1) {
    drawFrame(session);
    drainGpu(session.gl);
  }
}

/** 连续 draw 平均耗时 → FPS；末尾排空一次，否则量到的是 CPU 提交时间（§6.4 坑 4）。 */
function measureFps(session: Session): FpsSummary {
  const started = performance.now();
  for (let index = 0; index < FPS_FRAMES; index += 1) drawFrame(session);
  drainGpu(session.gl);
  const avgDrawMs = (performance.now() - started) / FPS_FRAMES;
  return { fps: 1000 / avgDrawMs, avgDrawMs };
}

/** 用真实滑块派发 input 事件测延迟，走的就是用户拖动那条路径。 */
function measureLatency(session: Session, panel: DebugPanel): LatencySummary {
  const names: readonly DebugParamName[] = [
    "progress", "glowRadius", "glowIntensity", "sweepOffset", "tintHue",
  ];
  for (let round = 0; round < LATENCY_TOTAL; round += 1) {
    const input = panel.slider(names[round % names.length]);
    const min = Number(input.min);
    const fraction = ((round % 30) + 1) / 30;
    input.value = String(min + (Number(input.max) - min) * fraction);
    input.dispatchEvent(new Event("input", { bubbles: true }));
  }
  return latestLatency(session);
}

function restoreState(session: Session, panel: DebugPanel): void {
  session.state = readState();
  session.params = buildParams(session.state, session.text.box);
  panel.setState(session.state);
  drawFrame(session);
  drainGpu(session.gl);
  session.dirty = false;
}

function pushLatency(session: Session, milliseconds: number): void {
  session.latencies.push(milliseconds);
  if (session.latencies.length > LATENCY_SAMPLES * 4) {
    session.latencies = session.latencies.slice(-LATENCY_SAMPLES * 2);
  }
}

function latestLatency(session: Session): LatencySummary {
  const recent = session.latencies.slice(-LATENCY_SAMPLES).sort((left, right) => left - right);
  if (recent.length === 0) return { count: 0, median: 0, worst: 0 };
  return { count: recent.length, median: medianOf(recent), worst: recent[recent.length - 1] };
}

function medianOf(sorted: readonly number[]): number {
  const middle = Math.floor(sorted.length / 2);
  return sorted.length % 2 === 0
    ? (sorted[middle - 1] + sorted[middle]) / 2
    : sorted[middle];
}

// ---------- 指标 / HUD / 实时 ----------

function buildMetrics(session: Session, info: GlInfo, latency: LatencySummary,
                     fps: FpsSummary): Record<string, unknown> {
  return {
    ready: true,
    webgl2: true,
    fallback: false,
    renderer: info.renderer,
    floatTargets: info.floatTargets,
    canvas: [CANVAS_WIDTH, CANVAS_HEIGHT],
    display: "blit（renderer 输出纹理 → 全屏 pass 上屏，零回读）",
    state: session.state,
    latency: {
      samples: latency.count,
      medianMs: round(latency.median, 3),
      worstMs: round(latency.worst, 3),
      caliber: "slider input → 重算标量 + render + blit → gl.finish + 读 1 像素排空 GPU 队列；样本=最近 60 次",
    },
    fps: {
      frames: FPS_FRAMES,
      avgDrawMs: round(fps.avgDrawMs, 3),
      fps: round(fps.fps, 1),
      caliber: "120 次连续 draw（render + blit）平均耗时换算；末尾 finish + 读 1 像素排空；headless 无 vsync",
    },
    errors: pageErrors.slice(),
  };
}

function startLiveLoop(session: Session, panel: DebugPanel, drawFps: number): void {
  const started = performance.now();
  let frames = 0;
  let forceFrames = 3;
  const tick = (now: number): void => {
    frames += 1;
    if (session.dirty || forceFrames > 0) {
      session.dirty = false;
      forceFrames -= 1;
      drawFrame(session);
    }
    if (frames % 15 === 0) {
      refreshHud(panel, session, drawFps, (1000 * frames) / Math.max(now - started, 1));
    }
    requestAnimationFrame(tick);
  };
  requestAnimationFrame(tick);
}

function refreshHud(panel: DebugPanel, session: Session, drawFps: number,
                    rafFps: number): void {
  const latency = latestLatency(session);
  const state = session.state;
  panel.setHud([
    `FPS draw ${drawFps.toFixed(0)} / rAF ${rafFps > 0 ? rafFps.toFixed(0) : "计时中"}`,
    `延迟 ${latency.median.toFixed(2)}ms 中位 / ${latency.worst.toFixed(2)}ms 最差 / n=${latency.count}`,
    `progress ${state.progress.toFixed(2)}  半径 ${state.glowRadius.toFixed(2)}  强度 ${state.glowIntensity.toFixed(2)}`,
    `扫光 ${state.sweepOffset.toFixed(2)}  色相 ${state.tintHue.toFixed(0)}°`,
  ].join("\n"));
}

// ---------- 回退 / 异常 ----------

function renderFallback(metricsElement: HTMLElement, reason: string): void {
  const placeholder = findElement("placeholder");
  placeholder.hidden = false;
  placeholder.textContent = "";
  const title = document.createElement("strong");
  title.textContent = "没有 WebGL2，已停在占位画面";
  const detail = document.createElement("p");
  detail.textContent = `${reason}。页面不白屏、不抛异常；产品预览遇到同样情况会回退原来的 2D 方案。`;
  placeholder.append(title, detail);
  findElement("gpu").textContent = "WebGL2：不可用";
  showFallbackPanel(findElement("panel"), reason);
  metricsElement.textContent = JSON.stringify({
    ready: true, webgl2: false, fallback: true, reason, errors: pageErrors.slice(),
  });
}

function reportCrash(metricsElement: HTMLElement, error: unknown): void {
  pageErrors.push(error instanceof Error ? (error.stack ?? error.message) : String(error));
  console.error("调试页启动失败：", error);
  metricsElement.textContent = JSON.stringify({
    ready: false, webgl2: false, fallback: false, errors: pageErrors.slice(),
  });
}

/** `?force-no-webgl2=1`：把 getContext("webgl2") 换成返回 null，验证占位路径。 */
function forceGetContextNull(): void {
  const original = HTMLCanvasElement.prototype.getContext;
  const patched = function (this: HTMLCanvasElement, kind: string): unknown {
    if (kind === "webgl2") return null;
    return (original as (this: HTMLCanvasElement, kind: string) => unknown).call(this, kind);
  };
  HTMLCanvasElement.prototype.getContext = patched as unknown as typeof original;
}

// ---------- 小工具 ----------

function readState(): DebugState {
  const changed = new URLSearchParams(location.search).get("state") === "changed";
  return { ...(changed ? CHANGED_STATE : DEFAULT_STATE) };
}

function drainGpu(gl: WebGL2RenderingContext): void {
  gl.finish();
  gl.readPixels(0, 0, 1, 1, gl.RGBA, gl.UNSIGNED_BYTE, new Uint8Array(4));
}

function round(value: number, digits: number): number {
  const factor = 10 ** digits;
  return Math.round(value * factor) / factor;
}

function findElement<T extends HTMLElement = HTMLElement>(id: string): T {
  const element = document.getElementById(id);
  if (!element) throw new Error(`调试页缺少 #${id} 元素`);
  return element as T;
}

try {
  startDebugPreview();
} catch (error) {
  reportCrash(findElement("metrics"), error);
}
