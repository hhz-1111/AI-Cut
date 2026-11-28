/**
 * Phase 2 集成验收的 headless 页面脚本（由 `gl_preview_api_check.mjs` 内联进 harness；
 * 不是 node 模块，也不要单独跑）。数据从 harness 里的 `<script id="payload">` 读。
 *
 * 做四件事：
 *  1. 用**真的** `effectGlRenderer` 逐帧渲染（文字层图/标量都从本地静态服务拿）；
 *  2. 和同一时刻的 2D 烘焙帧比 MAE / alpha IoU（黑底合成，Phase 1 口径）；
 *  3. 测参数覆盖延迟（60 次 gl.finish + 读 1 像素）和连续 draw 吞吐；
 *  4. 回退用例（无 WebGL2 / 图 404 / 尺寸不符）和 flag 关时不带 gl 参数。
 *
 * 算完 POST 回 `/report`：node 侧 await 到它再杀 Edge，不依赖 load/`--dump-dom` 时序，
 * 也不开 `--virtual-time-budget`（虚拟时间会把延迟测量压成假 0）。
 */

const PAYLOAD = JSON.parse(document.getElementById("payload").textContent);
const REAL_FETCH = window.fetch.bind(window);
const metrics = { ready: false, frames: [], errors: [] };
const record = (message) => metrics.errors.push(String(message));
window.addEventListener("error", (event) => record(event.message));

function waitFor(check, timeoutMs) {
  return new Promise((resolve, reject) => {
    const started = performance.now();
    const tick = () => {
      let value = false;
      try { value = check(); } catch (error) { reject(error); return; }
      if (value) { resolve(value); return; }
      if (performance.now() - started > timeoutMs) { reject(new Error("等超时")); return; }
      setTimeout(tick, 16);
    };
    tick();
  });
}

function median(sorted) {
  const middle = Math.floor(sorted.length / 2);
  return sorted.length % 2 === 0
    ? (sorted[middle - 1] + sorted[middle]) / 2 : sorted[middle];
}

function loadImage(url) {
  return new Promise((resolve, reject) => {
    const image = new Image();
    image.onload = () => resolve(image);
    image.onerror = () => reject(new Error("图加载失败：" + url));
    image.src = url;
  });
}

/** 粒子前景并集（两边 alpha>8）上的黑底合成 RGB MAE；整帧另一条 gate 不放宽。 */
function compareForeground(glPixels, refPixels, width, height) {
  let sum = 0;
  let pixels = 0;
  for (let y = 0; y < height; y += 1) {
    const glRow = y * width * 4;   // 顶行在 row0，和 compareStraight 同口径
    const refRow = y * width * 4;
    for (let x = 0; x < width; x += 1) {
      const g = glRow + x * 4;
      const r = refRow + x * 4;
      const glAlpha = glPixels[g + 3];
      const refAlpha = refPixels[r + 3];
      if (glAlpha <= 8 && refAlpha <= 8) continue;
      for (let c = 0; c < 3; c += 1) {
        sum += Math.abs(Math.round(glPixels[g + c] * glAlpha / 255)
          - Math.round(refPixels[r + c] * refAlpha / 255));
      }
      pixels += 1;
    }
  }
  return { mae: pixels > 0 ? sum / (pixels * 3) : 0, pixels };
}

/** 确定性：同一帧连跑两次读回做哈希。 */
function hashBytes(bytes) {
  let value = 2166136261;
  for (let index = 0; index < bytes.length; index += 1) {
    value ^= bytes[index];
    value = Math.imul(value, 16777619) >>> 0;
  }
  return value.toString(16);
}

function newCanvas(width, height) {
  const canvas = document.createElement("canvas");
  canvas.width = width;
  canvas.height = height;
  document.body.appendChild(canvas);
  return canvas;
}

/** 两份都是直通 alpha：黑底合成后比 RGB，alpha>8 算 IoU（Phase 1 口径）。 */
function compareStraight(left, right, width, height) {
  let sum = 0;
  let count = 0;
  let intersection = 0;
  let union = 0;
  for (let offset = 0; offset < left.length; offset += 4) {
    const leftAlpha = left[offset + 3];
    const rightAlpha = right[offset + 3];
    for (let c = 0; c < 3; c += 1) {
      sum += Math.abs(Math.round(left[offset + c] * leftAlpha / 255)
        - Math.round(right[offset + c] * rightAlpha / 255));
      count += 1;
    }
    if (leftAlpha > 8 || rightAlpha > 8) union += 1;
    if (leftAlpha > 8 && rightAlpha > 8) intersection += 1;
  }
  return { mae: sum / count, iou: union > 0 ? intersection / union : 1 };
}

/** GL 读回来是行倒序（readPixels 左下起），按顶行对顶行翻转后比较。 */
function compare(glPixels, refPixels, width, height) {
  let sum = 0;
  let count = 0;
  let intersection = 0;
  let union = 0;
  for (let y = 0; y < height; y += 1) {
    const glRow = (height - 1 - y) * width * 4;
    const refRow = y * width * 4;
    for (let x = 0; x < width; x += 1) {
      const g = glRow + x * 4;
      const r = refRow + x * 4;
      const refAlpha = refPixels[r + 3];
      for (let c = 0; c < 3; c += 1) {
        sum += Math.abs(glPixels[g + c] - Math.round(refPixels[r + c] * refAlpha / 255));
        count += 1;
      }
      const glAlpha = glPixels[g + 3];
      if (glAlpha > 8 || refAlpha > 8) union += 1;
      if (glAlpha > 8 && refAlpha > 8) intersection += 1;
    }
  }
  return { mae: sum / count, iou: union > 0 ? intersection / union : 1 };
}

function buildContact(items, mats, baked) {
  const width = 270;
  const height = 480;
  const canvas = newCanvas(width * 3, height * 3);
  const context = canvas.getContext("2d");
  context.fillStyle = "#000";
  context.fillRect(0, 0, canvas.width, canvas.height);
  items.forEach((item, column) => {
    context.drawImage(item.gl, column * width, 0, width, height);
    context.drawImage(mats[item.index], column * width, height, width, height);
    context.drawImage(baked[item.index], column * width, height * 2, width, height);
  });
  return canvas.toDataURL("image/png");
}

async function fallbackChecks(width, height, effect, gl) {
  const fake = document.createElement("canvas");
  fake.getContext = function () { return null; };
  const checks = { webgl2: GlRows.EffectGlRenderer.create(fake, () => {}) === null };
  // 上下文丢失：真 renderer 收到 webglcontextlost 必须回调一次（图层据此整层回 2D）
  const lossCanvas = newCanvas(width, height), lost = { count: 0 };
  const lossRenderer = GlRows.EffectGlRenderer.create(lossCanvas, () => { lost.count += 1; });
  lossCanvas.dispatchEvent(new Event("webglcontextlost", { cancelable: true }));
  checks.contextLoss = lossRenderer !== null && lost.count === 1;
  lossRenderer?.dispose();
  const badParticle = Object.assign({}, effect, {
    gl: Object.assign({}, gl, { particle_url: "missing_particle_{index}.png" }),
  });
  const particleRenderer = GlRows.EffectGlRenderer.create(newCanvas(width, height), () => {});
  particleRenderer.setEffects([badParticle], () => {});
  particleRenderer.preload(0, () => {});

  const badImage = Object.assign({}, effect, {
    gl: Object.assign({}, gl, { frame_url: "missing_{index}.png" }),
  });
  const badRenderer = GlRows.EffectGlRenderer.create(newCanvas(width, height), () => {});
  badRenderer.setEffects([badImage], () => {});
  badRenderer.preload(0, () => {});

  const wrongSize = Object.assign({}, effect, {
    gl: Object.assign({}, gl,
      { roi: [0, 0, gl.roi[2] - gl.roi[0] + 1, gl.roi[3] - gl.roi[1]] }),
  });
  const sizeRenderer = GlRows.EffectGlRenderer.create(newCanvas(width, height), () => {});
  sizeRenderer.setEffects([wrongSize], () => {});
  sizeRenderer.preload(0, () => {});

  await waitFor(() => badRenderer.rowStatus(GlRows.effectKeyOf(badImage)) === "failed", 15000);
  await waitFor(() => sizeRenderer.rowStatus(GlRows.effectKeyOf(wrongSize)) === "failed", 15000);
  await waitFor(() => particleRenderer.rowStatus(
    GlRows.effectKeyOf(badParticle)) === "failed", 15000);
  checks.image = badRenderer.rowStatus(GlRows.effectKeyOf(badImage)) === "failed";
  checks.size = sizeRenderer.rowStatus(GlRows.effectKeyOf(wrongSize)) === "failed";
  checks.particle = particleRenderer.rowStatus(GlRows.effectKeyOf(badParticle)) === "failed";
  return checks;
}

/** flag 语义交给共用脚本（`gl_preview_flags_page.js`），这里只提供请求桩。 */
async function flagChecks() {
  const stub = { lastUrl: "" }, body = { subtitles: {}, canvas: { w: 1080, h: 1920 }, fps: "30" };
  window.fetch = function (url) {
    stub.lastUrl = String(url);
    return Promise.resolve(new Response("{}", { status: 200,
      headers: { "Content-Type": "application/json" } }));
  };
  try {
    return await GlPreviewFlagChecks.run({
      requested: GlRows.gpuEffectsRequested,
      request: async (flag) => {
        await ApiClient.getPreviewAss(body, flag);
        return stub.lastUrl;
      },
      record,
    });
  } finally {
    window.fetch = REAL_FETCH;
  }
}
async function run() {
  const width = PAYLOAD.view[0];
  const height = PAYLOAD.view[1];
  const canvas = newCanvas(width, height);
  const renderer = GlRows.EffectGlRenderer.create(canvas, () => record("上下文丢失"));
  if (!renderer) throw new Error("EffectGlRenderer.create 返回 null");
  const effect = Object.assign({}, PAYLOAD.effect, { gl: PAYLOAD.gl });
  renderer.setEffects([effect], () => {});
  renderer.preload(effect.start_sec, () => {});
  const key = GlRows.effectKeyOf(effect);
  await waitFor(() => renderer.rowStatus(key) === "ok", 20000);

  const baked = [];
  const mats = [];
  const cpus = [];
  for (const frame of PAYLOAD.frames) {
    baked.push(await loadImage(frame.baked));
    mats.push(await loadImage(frame.mat));
    cpus.push(await loadImage(frame.cpu));
  }
  const nativeWidth = PAYLOAD.gl.canvas[0];
  const nativeHeight = PAYLOAD.gl.canvas[1];
  const nativeCanvas = newCanvas(nativeWidth, nativeHeight);
  const nativeContext = nativeCanvas.getContext("2d", { willReadFrequently: true });
  const refCanvas = newCanvas(width, height);
  const refContext = refCanvas.getContext("2d", { willReadFrequently: true });
  const gl = canvas.getContext("webgl2");
  const probe = new Uint8Array(4);
  const pixels = new Uint8Array(width * height * 4);
  const fps = PAYLOAD.effect.anim.fps;
  const contact = [];
  let worstMae = 0;
  let minIou = 1;
  let displayMae = 0;
  let displayIou = 1;
  let fullWorstMae = 0;
  let fullMinIou = 1;
  let productionWorstMae = 0;
  let productionMinIou = 1;
  let foregroundWorstMae = 0;
  const fullFrames = [];
  const foregroundFrames = [];
  for (let index = 0; index < PAYLOAD.frames.length; index += 1) {
    const time = PAYLOAD.effect.anim.start_sec + index / fps;
    const drawn = renderer.draw(time);
    if (!drawn.has(key)) throw new Error("第 " + index + " 帧没走 GL");
    // 门禁：渲染分辨率下和 CPU 材质段比（Phase 1 口径，不经展示放大）
    const nativeFrame = renderer.readFrame(key, time);   // 材质+粒子（产品路径）
    if (!nativeFrame) throw new Error("第 " + index + " 帧读不回来");
    const materialFrame = renderer.readFrame(key, time, true);   // 只有材质，Phase 2 回归
    if (!materialFrame) throw new Error("第 " + index + " 帧材质读不回来");
    nativeContext.clearRect(0, 0, nativeWidth, nativeHeight);
    nativeContext.drawImage(mats[index], 0, 0, nativeWidth, nativeHeight);
    const materialNative = nativeContext
      .getImageData(0, 0, nativeWidth, nativeHeight).data;
    const score = compareStraight(materialFrame.rgba, materialNative, nativeWidth, nativeHeight);
    metrics.frames.push({ index, mae: score.mae, iou: score.iou });
    worstMae = Math.max(worstMae, score.mae);
    minIou = Math.min(minIou, score.iou);
    // 门禁：材质+粒子 vs CPU 整帧基准（同一次 render_snow 调用 + 四舍五入量化）；
    // 生产 2D 烘焙帧是截断量化，和 GL 的 RGBA8 取整口径不同，只作参考数字。
    nativeContext.clearRect(0, 0, nativeWidth, nativeHeight);
    nativeContext.drawImage(cpus[index], 0, 0, nativeWidth, nativeHeight);
    const cpuNative = nativeContext.getImageData(0, 0, nativeWidth, nativeHeight).data;
    const full = compareStraight(nativeFrame.rgba, cpuNative, nativeWidth, nativeHeight);
    const foreground = compareForeground(nativeFrame.rgba, cpuNative,
      nativeWidth, nativeHeight);
    // 生产 2D 烘焙帧（PNG 截断量化）只报数：和 GL 的舍入口径不同，不入闸
    nativeContext.clearRect(0, 0, nativeWidth, nativeHeight);
    nativeContext.drawImage(baked[index], 0, 0, nativeWidth, nativeHeight);
    const bakedNative = nativeContext.getImageData(0, 0, nativeWidth, nativeHeight).data;
    const production = compareStraight(nativeFrame.rgba, bakedNative,
      nativeWidth, nativeHeight);
    fullFrames.push({ index, mae: full.mae, iou: full.iou, production });
    foregroundFrames.push({ index, mae: foreground.mae, pixels: foreground.pixels });
    fullWorstMae = Math.max(fullWorstMae, full.mae);
    fullMinIou = Math.min(fullMinIou, full.iou);
    productionWorstMae = Math.max(productionWorstMae, production.mae);
    productionMinIou = Math.min(productionMinIou, production.iou);
    foregroundWorstMae = Math.max(foregroundWorstMae, foreground.mae);
    // 展示口径（放大到 540×960 后人眼看到的那张）vs 含粒子的烘焙帧
    gl.readPixels(0, 0, width, height, gl.RGBA, gl.UNSIGNED_BYTE, pixels);
    refContext.clearRect(0, 0, width, height);
    refContext.drawImage(baked[index], 0, 0, width, height);
    const displayRef = refContext.getImageData(0, 0, width, height).data;
    const displayScore = compare(pixels, displayRef, width, height);
    displayMae = Math.max(displayMae, displayScore.mae);
    displayIou = Math.min(displayIou, displayScore.iou);
    if (index === 0 || index === 8 || index === PAYLOAD.frames.length - 1) {
      // WebGL canvas 只有最新一帧，拷进 2D canvas 才留得住
      const snapshot = newCanvas(width, height);
      snapshot.getContext("2d").drawImage(canvas, 0, 0);
      contact.push({ index, gl: snapshot });
    }
  }
  metrics.worst = { mae: worstMae, iou: minIou };
  metrics.display = { mae: displayMae, iou: displayIou };
  metrics.full = { mae: fullWorstMae, iou: fullMinIou, frames: fullFrames };
  metrics.production = { mae: productionWorstMae, iou: productionMinIou,
    note: "生产 2D 烘焙帧是截断量化，和 GL 舍入口径不同，只报数不入闸" };
  metrics.foreground = { mae: foregroundWorstMae, frames: foregroundFrames };
  const probeTime = PAYLOAD.effect.anim.start_sec + 8 / fps;
  const firstProbe = renderer.readFrame(key, probeTime);
  const secondProbe = renderer.readFrame(key, probeTime);
  metrics.determinism = { a: hashBytes(firstProbe.rgba), b: hashBytes(secondProbe.rgba) };
  metrics.determinism.equal = metrics.determinism.a === metrics.determinism.b;
  // 最差那帧在渲染分辨率下留 GL / 材质基准 / 差异图，人眼能复核差在哪
  const worstIndex = metrics.frames.reduce(
    (best, item) => (item.iou < best.iou ? item : best), metrics.frames[0]).index;
  const worstTime = PAYLOAD.effect.anim.start_sec + worstIndex / fps;
  const worstFrame = renderer.readFrame(key, worstTime);
  const sampleMat = newCanvas(nativeWidth, nativeHeight);
  sampleMat.getContext("2d").drawImage(mats[worstIndex], 0, 0);
  const matPixels = sampleMat.getContext("2d")
    .getImageData(0, 0, nativeWidth, nativeHeight).data;
  const sampleGl = newCanvas(nativeWidth, nativeHeight);
  const glImage = sampleGl.getContext("2d")
    .createImageData(nativeWidth, nativeHeight);
  glImage.data.set(worstFrame.rgba);
  sampleGl.getContext("2d").putImageData(glImage, 0, 0);
  const diffCanvas = newCanvas(nativeWidth, nativeHeight);
  const diffContext = diffCanvas.getContext("2d");
  const diffImage = diffContext.createImageData(nativeWidth, nativeHeight);
  let mismatch = 0;
  let maxChannelDiff = 0;
  let bigDiffs = 0;
  for (let offset = 0; offset < matPixels.length; offset += 4) {
    const glAlpha = worstFrame.rgba[offset + 3];
    const matAlpha = matPixels[offset + 3];
    let channelMax = 0;
    for (let c = 0; c < 3; c += 1) {
      const diff = Math.abs(Math.round(worstFrame.rgba[offset + c] * glAlpha / 255)
        - Math.round(matPixels[offset + c] * matAlpha / 255));
      diffImage.data[offset + c] = Math.min(255, diff * 8);
      channelMax = Math.max(channelMax, diff);
    }
    diffImage.data[offset + 2] = Math.min(255, Math.abs(glAlpha - matAlpha) * 6);
    diffImage.data[offset + 3] = 255;
    maxChannelDiff = Math.max(maxChannelDiff, channelMax);
    if (channelMax > 8) bigDiffs += 1;
    if ((glAlpha > 8) !== (matAlpha > 8)) mismatch += 1;
  }
  diffContext.putImageData(diffImage, 0, 0);
  metrics.sample = { index: worstIndex, mismatch: mismatch,
                     maxChannelDiff: maxChannelDiff, bigDiffs: bigDiffs,
                     gl: sampleGl.toDataURL("image/png"),
                     mat: sampleMat.toDataURL("image/png"),
                     diff: diffCanvas.toDataURL("image/png") };
  metrics.canvas = PAYLOAD.gl.canvas;
  metrics.view = PAYLOAD.view;
  const times = [];
  for (let index = 0; index < 60; index += 1) {
    renderer.setOverrides({
      glowRadius: 0.8 + (index % 10) * 0.04,
      glowIntensity: 0.8 + (index % 7) * 0.06,
      sweepOffset: ((index % 9) - 4) * 0.02,
      tintHue: (index % 12) * 10 - 60,
    });
    const started = performance.now();
    renderer.draw(PAYLOAD.effect.anim.start_sec + (index % PAYLOAD.frames.length) / fps);
    gl.finish();
    gl.readPixels(0, 0, 1, 1, gl.RGBA, gl.UNSIGNED_BYTE, probe);
    times.push(performance.now() - started);
  }
  renderer.setOverrides({});
  const sorted = times.slice().sort((left, right) => left - right);
  metrics.latency = { samples: sorted.length, medianMs: median(sorted),
                      worstMs: sorted[sorted.length - 1] };
  const loopStarted = performance.now();
  for (let index = 0; index < 120; index += 1) {
    renderer.draw(PAYLOAD.effect.anim.start_sec + (index % PAYLOAD.frames.length) / fps);
  }
  gl.finish();
  gl.readPixels(0, 0, 1, 1, gl.RGBA, gl.UNSIGNED_BYTE, probe);
  const avgDrawMs = (performance.now() - loopStarted) / 120;
  metrics.fps = { avgDrawMs, fps: 1000 / avgDrawMs };
  metrics.fallbacks = await fallbackChecks(width, height, effect, PAYLOAD.gl);
  metrics.flags = await flagChecks();
  metrics.contact = buildContact(contact, mats, baked);
}
function finish() {
  metrics.ready = true;
  document.getElementById("metrics").textContent = JSON.stringify(metrics);
  REAL_FETCH("/report", { method: "POST", body: JSON.stringify(metrics) })
    .catch(() => undefined);
}
run().catch(record).then(finish);
