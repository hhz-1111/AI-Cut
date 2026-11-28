/**
 * COOP/COEP 验证用的最小 CDP 辅助：启动 headless Edge、挂上页面/worker、读页面状态。
 *
 * 单独拆出来是因为 `coop_coep_check.mjs` 已经够长了（AGENTS 文件 ≤400 行）；
 * 这里只关心"怎么开浏览器、怎么从 CDP 拿数据"，不关心验收规则。
 *
 * 两个坑写在代码里，别再踩：
 *   1. 每条 CDP 调用都要有超时，否则页面主线程一卡，脚本就永远挂着；
 *   2. 不要往 em-pthread（park 在 Atomics.wait 的 WASM 线程）里注入 Runtime.evaluate —
 *      headless Edge 会崩渲染进程。线程数看 targetInfo.title 就够。
 */

import { spawn } from "node:child_process";

export const EDGE = "C:\\Program Files (x86)\\Microsoft\\Edge\\Application\\msedge.exe";

export function sleep(ms) { return new Promise((resolve) => setTimeout(resolve, ms)); }

/** 最小 CDP 客户端（Node 24 自带 WebSocket）。 */
class Cdp {
  constructor(socket) {
    this.socket = socket;
    this.next = 0;
    this.pending = new Map();
    this.listeners = [];
    socket.addEventListener("message", (event) => this.dispatch(JSON.parse(String(event.data))));
    socket.addEventListener("close", () => {
      for (const { reject } of this.pending.values()) reject(new Error("CDP 连接断了"));
      this.pending.clear();
    });
  }

  dispatch(message) {
    if (message.id && this.pending.has(message.id)) {
      const { resolve, reject } = this.pending.get(message.id);
      this.pending.delete(message.id);
      if (message.error) reject(new Error(`${message.error.message}（${message.error.code}）`));
      else resolve(message.result);
      return;
    }
    for (const listener of this.listeners) listener(message);
  }

  on(listener) { this.listeners.push(listener); }

  send(method, params = {}, sessionId) {
    const id = ++this.next;
    const payload = { id, method, params, ...(sessionId ? { sessionId } : {}) };
    this.socket.send(JSON.stringify(payload));
    return new Promise((resolve, reject) => {
      const timer = setTimeout(() => {
        this.pending.delete(id);
        reject(new Error(`CDP 调用超时 45s：${method}`));
      }, 45000);
      this.pending.set(id, {
        resolve: (value) => { clearTimeout(timer); resolve(value); },
        reject: (error) => { clearTimeout(timer); reject(error); },
      });
    });
  }
}

async function connect(socketUrl) {
  const socket = new WebSocket(socketUrl);
  await new Promise((resolve, reject) => {
    const timer = setTimeout(() => reject(new Error(`CDP 连接 15s 超时：${socketUrl}`)), 15000);
    socket.addEventListener("open", () => { clearTimeout(timer); resolve(); }, { once: true });
    socket.addEventListener("error", () => {
      clearTimeout(timer);
      reject(new Error(`连不上 CDP：${socketUrl}`));
    }, { once: true });
  });
  return new Cdp(socket);
}

async function waitTargets(port) {
  const deadline = Date.now() + 30000;
  while (Date.now() < deadline) {
    try {
      const info = await (await fetch(`http://127.0.0.1:${port}/json/version`)).json();
      if (info.webSocketDebuggerUrl) return info.webSocketDebuggerUrl;
    } catch { /* Edge 调试端口还没起来，下一轮再试 */ }
    await sleep(200);
  }
  throw new Error("等不到 Edge 调试端口");
}

/** 起一个只带一个 about:blank 页面的 headless Edge，返回 CDP 句柄。 */
export async function launchEdge(profile) {
  const port = 9400 + Math.floor(Math.random() * 300);
  const child = spawn(EDGE, ["--headless=new", "--disable-gpu-sandbox", "--no-sandbox",
    "--hide-scrollbars", "--window-size=1440,1000", `--remote-debugging-port=${port}`,
    `--user-data-dir=${profile}`, "about:blank"], { stdio: ["ignore", "ignore", "pipe"] });
  const stderr = [];
  child.stderr.on("data", (chunk) => stderr.push(String(chunk)));
  const socketUrl = await waitTargets(port);
  const browser = await connect(socketUrl);
  await browser.send("Target.setDiscoverTargets", { discover: true });
  const page = (await browser.send("Target.getTargets")).targetInfos
    .filter((target) => target.type === "page")[0];
  const { sessionId } = await browser.send("Target.attachToTarget",
    { targetId: page.targetId, flatten: true });
  return { child, browser, sessionId, stderr };
}

/** 开事件收集：错误/404/资源失败/worker target/JS 弹窗。 */
export async function exposePage(browser, sessionId) {
  const state = { errors: [], warnings: [], exceptions: [], failures: [], responses404: [],
    requests: [], workers: [], dialogs: [] };
  const urls = new Map();
  const autoAttach = (session) => browser.send("Target.setAutoAttach",
    { autoAttach: true, waitForDebuggerOnStart: false, flatten: true }, session)
    .catch(() => { /* 会话可能已关闭，忽略 */ });
  browser.on((message) => {
    const method = message.method;
    const params = message.params || {};
    if (message.sessionId === sessionId && method === "Inspector.targetCrashed") {
      state.crashed = true;
    }
    if (method === "Target.detachedFromTarget" && params.targetId) {
      state.detached = (state.detached || []).concat(params.targetId);
    }
    if (message.sessionId === sessionId && method === "Page.javascriptDialogOpening") {
      // alert/confirm 会冻住页面主线程，后续 Runtime.evaluate 全超时；自动点掉并记下来
      state.dialogs.push(params.message || "");
      browser.send("Page.handleJavaScriptDialog", { accept: true }, sessionId)
        .catch(() => { /* 页面可能已经关了 */ });
    }
    if (message.sessionId === sessionId && method === "Runtime.exceptionThrown") {
      const detail = params.exceptionDetails || {};
      state.exceptions.push(detail.exception?.description || detail.text || "未知异常");
    }
    if (message.sessionId === sessionId && method === "Runtime.consoleAPICalled"
        && params.type === "error") {
      state.errors.push((params.args || []).map((arg) => arg.value ?? arg.description ?? "")
        .join(" "));
    }
    if (message.sessionId === sessionId && method === "Runtime.consoleAPICalled"
        && params.type === "warning") {
      const text = (params.args || []).map((arg) => arg.value ?? arg.description ?? "").join(" ");
      if (/jassub|字幕|wasm/i.test(text)) state.warnings.push(text);
    }
    if (message.sessionId === sessionId && method === "Log.entryAdded"
        && params.entry?.level === "error") {
      state.errors.push(params.entry.text);
    }
    if (message.sessionId === sessionId && method === "Network.requestWillBeSent") {
      const url = params.request?.url || "";
      urls.set(params.requestId, url);
      state.requests.push(url);
    }
    if (message.sessionId === sessionId && method === "Network.responseReceived") {
      if (params.response?.status >= 400) {
        state.responses404.push({ status: params.response.status, url: params.response.url });
      }
    }
    if (message.sessionId === sessionId && method === "Network.loadingFailed") {
      const reason = params.blockedReason || params.errorText || "";
      // aborted 是正常取消（切页面/换请求），不算资源被拦
      if (reason && !reason.includes("ERR_ABORTED")) {
        state.failures.push({ url: urls.get(params.requestId) || params.requestId, reason });
      }
    }
    if (method === "Target.attachedToTarget" && params.targetInfo?.type === "worker") {
      state.workers.push({ sessionId: params.sessionId, url: params.targetInfo.url,
        title: params.targetInfo.title });
      // 只挂下一层看嵌套 worker，不在 worker 里求值（见文件头坑 2）
      autoAttach(params.sessionId);
    }
  });
  for (const domain of ["Page.enable", "Runtime.enable", "Log.enable", "Network.enable",
    "Inspector.enable"]) {
    await browser.send(domain, {}, sessionId);
  }
  await autoAttach(sessionId);
  return state;
}

export async function evaluate(browser, sessionId, expression) {
  const result = await browser.send("Runtime.evaluate",
    { expression, awaitPromise: true, returnByValue: true }, sessionId);
  if (result.exceptionDetails) {
    throw new Error(result.exceptionDetails.exception?.description || "页面求值抛异常");
  }
  return result.result?.value;
}

/** 一次页面状态快照。只读 DOM/性能计时，不改页面。 */
export const PROBE = `(() => ({
  isolated: window.crossOriginIsolated,
  sab: typeof SharedArrayBuffer,
  hardwareConcurrency: navigator.hardwareConcurrency,
  videos: [...document.querySelectorAll('video')].map((v) => ({
    readyState: v.readyState, currentTime: v.currentTime, paused: v.paused,
    src: (v.currentSrc || v.src || '').slice(-60), error: v.error?.message || null,
  })),
  canvases: [...document.querySelectorAll('canvas')].map((c) => ({
    cls: c.className, w: c.width, h: c.height,
    parent: (c.parentElement?.className || '').slice(0, 60),
    // 转给 OffscreenCanvas 的 canvas 再取 context 会抛，包一层
    webgl2: (() => { try { return !!(c.getContext && c.getContext('webgl2')); }
      catch { return false; } })(),
  })),
  assCanvas: document.querySelectorAll('.ed-ass-canvas').length,
  texCanvas: document.querySelectorAll('.ed-tex-canvas').length,
  phone: document.querySelectorAll('.ed-phone').length,
  domSubtitle: document.querySelectorAll('.ed-composite-sub').length,
  rows: document.querySelectorAll('.ed-sub-row').length,
  dialogs: document.querySelectorAll('.overlay .dialog').length,
  brokenImages: [...document.images].filter((i) => i.complete && i.naturalWidth === 0).length,
  images: document.images.length,
  previewAssWithGl: performance.getEntriesByType('resource')
    .filter((e) => e.name.includes('preview.ass') && e.name.includes('gl=1')).length,
  previewAss: performance.getEntriesByType('resource')
    .filter((e) => e.name.includes('preview.ass')).length,
}))()`;

/** 打一行步骤日志再求值，卡住时能看出停在哪一步。 */
export async function probe(browser, sessionId, what, expression = PROBE) {
  console.log(`  [browser] ${what}`);
  return evaluate(browser, sessionId, expression);
}
