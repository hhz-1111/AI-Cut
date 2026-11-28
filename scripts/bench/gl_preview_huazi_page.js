/**
 * 动画花字 Phase 3 验收的 headless 页面脚本（由 `gl_preview_huazi_check.mjs` 内联进 harness；
 * 不是 node 模块，也不要单独跑）。数据从 `<script id="payload">` 读。
 *
 * 1. 用**真的** `huaziGlRenderer` 逐帧渲染，按 region 原生分辨率和 2D 烘焙帧比 MAE/IoU；
 * 2. 同一帧连跑两次读回做确定性哈希；
 * 3. 切帧渲染延迟（60 次）+ 连续 draw 吞吐；
 * 4. 回退：无 WebGL2 / motions 404 / 字图 404 / 字图尺寸不符 / 静态花字不登记；
 * 5. flag 关时客户端 URL 不带 `gl=`、开时带 `gl=1`。
 *
 * 算完 POST 回 `/report`：node 收到就杀 Edge，不依赖 load/--dump-dom 时序。
 */

const PAYLOAD = JSON.parse(document.getElementById("payload").textContent);
const REAL_FETCH = window.fetch.bind(window);
const metrics = { ready: false, cases: [], errors: [] };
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

function newCanvas(width, height) {
  const canvas = document.createElement("canvas");
  canvas.width = width;
  canvas.height = height;
  document.body.appendChild(canvas);
  return canvas;
}

function loadImage(url) {
  return new Promise((resolve, reject) => {
    const image = new Image();
    image.onload = () => resolve(image);
    image.onerror = () => reject(new Error("图加载失败：" + url));
    image.src = url;
  });
}

/** 两份都是「直通字节」：黑底合成后比 RGB；alpha>8 算 IoU（Phase 1/2 同口径）。 */
function compare(left, right) {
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

function hash(bytes) {
  let value = 2166136261;
  for (let index = 0; index < bytes.length; index += 1) {
    value ^= bytes[index];
    value = Math.imul(value, 16777619) >>> 0;
  }
  return value.toString(16);
}

function median(sorted) {
  const middle = Math.floor(sorted.length / 2);
  return sorted.length % 2 === 0
    ? (sorted[middle - 1] + sorted[middle]) / 2 : sorted[middle];
}

/** 一帧对照图：上排 GL（读回字节）、下排烘焙帧；cell 宽 320。 */
function buildContact(glFrames, bakedImages, indexes) {
  const first = glFrames[0];
  const cellWidth = 320;
  const cellHeight = Math.round(cellWidth * first.height / first.width);
  const canvas = newCanvas(cellWidth * indexes.length, cellHeight * 2);
  const context = canvas.getContext("2d");
  context.fillStyle = "#000";
  context.fillRect(0, 0, canvas.width, canvas.height);
  indexes.forEach((frameIndex, column) => {
    const frame = glFrames[frameIndex];
    const source = newCanvas(frame.width, frame.height);
    const image = source.getContext("2d").createImageData(frame.width, frame.height);
    image.data.set(frame.rgba);
    source.getContext("2d").putImageData(image, 0, 0);
    context.drawImage(source, column * cellWidth, 0, cellWidth, cellHeight);
    context.drawImage(bakedImages[frameIndex], column * cellWidth, cellHeight,
                      cellWidth, cellHeight);
  });
  return canvas.toDataURL("image/png");
}

/** 最差帧的差异图（RGB×8 / alpha 差×6），人眼能看出差在哪些像素。 */
function buildDiff(glFrame, reference) {
  const canvas = newCanvas(glFrame.width, glFrame.height);
  const context = canvas.getContext("2d");
  const image = context.createImageData(glFrame.width, glFrame.height);
  for (let offset = 0; offset < reference.length; offset += 4) {
    const glAlpha = glFrame.rgba[offset + 3];
    for (let c = 0; c < 3; c += 1) {
      const diff = Math.abs(Math.round(glFrame.rgba[offset + c] * glAlpha / 255)
        - Math.round(reference[offset + c] * reference[offset + 3] / 255));
      image.data[offset + c] = Math.min(255, diff * 8);
    }
    image.data[offset + 2] = Math.min(255,
      Math.abs(glAlpha - reference[offset + 3]) * 6);
    image.data[offset + 3] = 255;
  }
  context.putImageData(image, 0, 0);
  return canvas.toDataURL("image/png");
}

async function runCase(renderer, caseData) {
  const item = caseData.item;
  const gl = item.gl;
  renderer.setItems([item], () => {});
  renderer.preload(item.start_sec, () => {});
  await waitFor(() => renderer.itemStatus(gl.key) === "ok", 20000);
  const width = gl.canvas[0];
  const height = gl.canvas[1];
  const nativeCanvas = newCanvas(width, height);
  const nativeContext = nativeCanvas.getContext("2d", { willReadFrequently: true });
  const baked = [];
  for (const url of caseData.frames) baked.push(await loadImage(url));
  const fps = item.anim.fps;
  const glFrames = [];
  const frames = [];
  const frameCount = gl.frame_count;   // GL 只负责前 frames-1 帧；最后一帧/定格图归 2D
  let worstMae = 0;
  let minIou = 1;
  let worstIndex = 0;
  for (let index = 0; index < frameCount; index += 1) {
    const frame = renderer.readFrame(gl.key, index);
    if (!frame) throw new Error("第 " + index + " 帧读不回来");
    glFrames.push(frame);
    nativeContext.clearRect(0, 0, width, height);
    nativeContext.drawImage(baked[index], 0, 0, width, height);
    const reference = nativeContext.getImageData(0, 0, width, height).data;
    const score = compare(frame.rgba, reference);
    frames.push({ index, mae: score.mae, iou: score.iou });
    worstMae = Math.max(worstMae, score.mae);
    if (score.iou < minIou) { minIou = score.iou; worstIndex = index; }
  }
  const probeIndex = Math.min(8, frameCount - 1);
  const first = renderer.readFrame(gl.key, probeIndex);
  const second = renderer.readFrame(gl.key, probeIndex);
  const determinism = { a: hash(first.rgba), b: hash(second.rgba) };
  determinism.equal = determinism.a === determinism.b
  const contact = buildContact(glFrames, baked,
    [0, probeIndex, frameCount - 1]);
  // 动画最后一帧必须交回 2D（CPU 那帧是整行栅格裁切，不是逐字合成）
  const lastTime = item.anim.start_sec + (item.anim.frame_count - 1) / fps;
  const lastFrameOwnedBy2d = !renderer.draw([item], lastTime).has(gl.key);
  nativeContext.clearRect(0, 0, width, height);
  nativeContext.drawImage(baked[worstIndex], 0, 0, width, height);
  const diff = buildDiff(glFrames[worstIndex],
    nativeContext.getImageData(0, 0, width, height).data);
  return { name: caseData.name, preset: caseData.preset, frames,
           worst: { mae: worstMae, iou: minIou }, determinism, lastFrameOwnedBy2d,
           contact, diff, native: [width, height] };
}

/** 切帧渲染延迟 + 连续 draw 吞吐（headless 无 vsync 口径，同 Phase 2）。 */
function measure(renderer, caseData, canvas) {
  const item = caseData.item;
  const gl = canvas.getContext("webgl2");
  const probe = new Uint8Array(4);
  const fps = item.anim.fps;
  const times = [];
  const frameCount = item.gl.frame_count;
  for (let index = 0; index < 60; index += 1) {
    const at = index % frameCount;
    const started = performance.now();
    renderer.draw([item], item.anim.start_sec + at / fps);
    gl.finish();
    gl.readPixels(0, 0, 1, 1, gl.RGBA, gl.UNSIGNED_BYTE, probe);
    times.push(performance.now() - started);
  }
  const sorted = times.slice().sort((left, right) => left - right);
  const loopStarted = performance.now();
  for (let index = 0; index < 120; index += 1) {
    renderer.draw([item], item.anim.start_sec
      + (index % frameCount) / fps);
  }
  gl.finish();
  gl.readPixels(0, 0, 1, 1, gl.RGBA, gl.UNSIGNED_BYTE, probe);
  const avgDrawMs = (performance.now() - loopStarted) / 120;
  return { samples: sorted.length, medianMs: median(sorted),
           worstMs: sorted[sorted.length - 1], avgDrawMs, fps: 1000 / avgDrawMs };
}

function cloneItem(item, key, motionsUrl) {
  return Object.assign({}, item, {
    gl: Object.assign({}, item.gl, { key: key, motions_url: motionsUrl }),
  });
}

async function fallbackChecks(width, height, caseData) {
  const result = {};
  const fake = document.createElement("canvas");
  fake.getContext = function () { return null; };
  result.webgl2 = HuaziGL.HuaziGlRenderer.create(fake, () => {}) === null;
  // 上下文丢失：真 renderer 收到 webglcontextlost 必须回调一次（图层据此整层回 2D）
  const lossCanvas = newCanvas(width, height), lost = { count: 0 };
  const lossRenderer = HuaziGL.HuaziGlRenderer.create(lossCanvas, () => { lost.count += 1; });
  lossCanvas.dispatchEvent(new Event("webglcontextlost", { cancelable: true }));
  result.contextLoss = lossRenderer !== null && lost.count === 1;
  lossRenderer?.dispose();
  const item = caseData.item;
  const missing = cloneItem(item, "missing", "/api/subtitles/huazi/gl/missing/motions.json");
  const badSprite = cloneItem(item, "bad_sprite", caseData.badSpriteMotionsUrl);
  const badSize = cloneItem(item, "bad_size", caseData.badSizeMotionsUrl);
  const canvas = newCanvas(width, height);
  const renderer = HuaziGL.HuaziGlRenderer.create(canvas, () => {});
  renderer.setItems([missing, badSprite, badSize], () => {});
  await waitFor(() => renderer.itemStatus("bad_sprite") === "failed", 15000);
  await waitFor(() => renderer.itemStatus("bad_size") === "failed", 15000);
  result.motions = renderer.itemStatus("missing") === "failed";
  result.sprite = renderer.itemStatus("bad_sprite") === "failed";
  result.size = renderer.itemStatus("bad_size") === "failed";
  const staticItem = { style: "yellow", text: "静态", start_sec: 0, end_sec: 1,
                       w: width, h: height, image_url: "x.png" };
  renderer.setItems([staticItem], () => {});
  result.staticIgnored = renderer.itemStatus("") === "missing"
    && renderer.draw([staticItem], 0).size === 0;
  renderer.dispose();
  return result;
}

/** flag 语义交给共用脚本（`gl_preview_flags_page.js`），这里只提供请求桩。 */
async function flagChecks(body) {
  const stub = { lastUrl: "" };
  window.fetch = function (url) {
    stub.lastUrl = String(url);
    return Promise.resolve(new Response("{}", { status: 200,
      headers: { "Content-Type": "application/json" } }));
  };
  try {
    return await GlPreviewFlagChecks.run({
      requested: GlFlags.gpuEffectsRequested,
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

function finish() {
  metrics.ready = true;
  document.getElementById("metrics").textContent = JSON.stringify(metrics);
  REAL_FETCH("/report", { method: "POST", body: JSON.stringify(metrics) })
    .catch(() => undefined);
}

async function run() {
  const view = PAYLOAD.view;
  const canvas = newCanvas(view[0], view[1]);
  const renderer = HuaziGL.HuaziGlRenderer.create(canvas, () => record("上下文丢失"));
  if (!renderer) throw new Error("HuaziGlRenderer.create 返回 null");
  for (const caseData of PAYLOAD.cases) {
    metrics.cases.push(await runCase(renderer, caseData));
  }
  const first = PAYLOAD.cases[0];
  // 跑第二个用例时 setItems 会把第一个用例的行清掉了：量延迟前重新登记并等就绪
  renderer.setItems([first.item], () => {});
  await waitFor(() => renderer.itemStatus(first.item.gl.key) === "ok", 20000);
  metrics.measure = measure(renderer, first, canvas);
  metrics.fallbacks = await fallbackChecks(first.item.gl.canvas[0],
                                           first.item.gl.canvas[1], first);
  metrics.flags = await flagChecks(PAYLOAD.flagBody);
}

run().catch(record).then(finish)
