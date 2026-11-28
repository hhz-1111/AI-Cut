/**
 * COOP/COEP 灰度验证：开/关各起一次真服务 + headless Edge，对同一工程跑同一套检查。
 *
 * 查什么（与 task-23 验收口径一致）：
 *   1. `window.crossOriginIsolated` / `typeof SharedArrayBuffer`（跨源隔离到底有没有生效）
 *   2. worker target 数量：`jassub@2.5.23` 的 `dist/worker/util.js` 写着
 *      `THREAD_COUNT = crossOriginIsolated ? min(max(1, hardwareConcurrency-2), 8) : 1`，
 *      worker 用它预生线程池。开 → 1 个 JASSUB + N 个 em-pthread；关 → 只有 1 个 JASSUB。
 *   3. 视频能不能播、JASSUB 字幕 canvas 在不在、GL 预览 canvas 在不在
 *   4. 编辑器各面板打开时：素材库缩略图、导出弹窗、花字/样式/动画子页有没有资源被 COEP 拦，
 *      有没有 console error / 未捕获异常 / 渲染进程崩溃
 *
 * 口径是"结构证据"，不是性能数字：本机 headless 的 JASSUB 绘制耗时不可信，
 * 拿不到就不写收益，只看线程数和资源加载。CDP 细节在 `coop_coep_cdp.mjs`。
 *
 * 跑法（仓库根目录）：
 *   node scripts/bench/coop_coep_check.mjs
 * 可选：
 *   node scripts/bench/coop_coep_check.mjs --project=prj_xxx
 *   COP_COEP_ONLY=on|off  只跑一侧调试；
 *   COP_COEP_SKIP_PANELS=1 跳过字幕子页（定位问题用）
 *
 * 退出码：0 = 两个用例的结构检查都过；1 = 有 FAIL（详情见输出）。
 */

import { spawn, spawnSync } from "node:child_process";
import { mkdtempSync, rmSync } from "node:fs";
import { tmpdir } from "node:os";
import path from "node:path";
import { fileURLToPath } from "node:url";

import { exposePage, launchEdge, probe, sleep } from "./coop_coep_cdp.mjs";

const ROOT = path.resolve(path.dirname(fileURLToPath(import.meta.url)), "..", "..");
const PY = path.join(ROOT, ".venv", "Scripts", "python.exe");
const PORT_OFF = 8123;
const PORT_ON = 8124;
const PROJECT = (process.argv.find((item) => item.startsWith("--project=")) || "")
  .split("=")[1] || "prj_eb177c7f378c";

// ---------- 服务端 ----------

function headersOf(url) {
  return fetch(url).then((response) => ({
    status: response.status,
    coop: response.headers.get("cross-origin-opener-policy"),
    coep: response.headers.get("cross-origin-embedder-policy"),
    type: response.headers.get("content-type"),
  }));
}

async function startServer(port, coop) {
  const child = spawn(PY, ["-m", "uvicorn", "server.api.web:create_web_app",
    "--factory", "--port", String(port), "--app-dir", "apps"],
  { cwd: ROOT, env: { ...process.env, CUT_COOP_COEP: coop ? "1" : "0" }, stdio: "ignore" });
  let exited = false;
  child.on("exit", () => { exited = true; });
  const base = `http://127.0.0.1:${port}`;
  const deadline = Date.now() + 60000;
  while (Date.now() < deadline) {
    if (exited) throw new Error(`服务起不来（端口 ${port} 提前退出）`);
    try {
      const health = await fetch(`${base}/api/system/health`);
      if (health.ok) return { child, base };
    } catch { /* 端口还没就绪，下一轮 */ }
    await sleep(300);
  }
  throw new Error(`服务 ${base} 60s 内没起来`);
}

function stopServer(server) {
  if (!server?.child) return;
  spawnSync("taskkill", ["/PID", String(server.child.pid), "/T", "/F"], { stdio: "ignore" });
}

// ---------- 一次浏览器会话 ----------

async function runBrowserCase(base, label) {
  const profile = mkdtempSync(path.join(tmpdir(), `coop-coep-${label}-`));
  const editor = `${base}/#/p/${PROJECT}/edit`;
  const edge = await launchEdge(profile);
  console.log("  [browser] Edge/CDP 就绪，导航到编辑页");
  let state;
  try {
    state = await exposePage(edge.browser, edge.sessionId);
    await edge.browser.send("Page.navigate", { url: editor }, edge.sessionId);
    console.log("  [browser] Page.navigate 返回，等 9s 让编辑器/JASSUB 起来");
    await sleep(9000);
    const first = await probe(edge.browser, edge.sessionId, "编辑器首帧探测");
    // 点第一条字幕行：该工程第一条是金粉行（469 帧），把播放头带进特效区间触发 GL 预览
    await probe(edge.browser, edge.sessionId, "点第一条字幕行",
      "document.querySelector('.ed-sub-row')?.click(); true");
    await sleep(4000);
    const effect = await probe(edge.browser, edge.sessionId, "特效区间探测");
    // 导出弹窗：会查导出默认设置 / 预检字幕角标
    await probe(edge.browser, edge.sessionId, "打开导出弹窗",
      "[...document.querySelectorAll('button')].find((b) => b.textContent.includes('导出视频'))?.click(); true");
    await sleep(3000);
    const exportState = await probe(edge.browser, edge.sessionId, "导出弹窗探测");
    await probe(edge.browser, edge.sessionId, "关掉导出弹窗",
      "document.querySelector('.dlg-close')?.click(); true");
    // 素材库页：缩略图全走 /api/media/.../thumb，COEP 若拦同源外的图会在这里露
    await probe(edge.browser, edge.sessionId, "切到素材库页",
      "window.location.hash = '#/library'; true");
    await sleep(7000);
    const library = await probe(edge.browser, edge.sessionId, "素材库探测");
    // 播放：muted 才能无手势播放；量 currentTime 有没有真的往前走
    await probe(edge.browser, edge.sessionId, "回到编辑页",
      "window.location.hash = '#/p/" + PROJECT + "/edit'; true");
    await sleep(4000);
    const play = await probe(edge.browser, edge.sessionId, "视频播放探测", `(async () => {
      const video = document.querySelector('video');
      if (!video) return { playing: false, advanced: 0 };
      video.muted = true;
      const before = video.currentTime;
      try { await video.play(); } catch (error) { return { playing: false, error: String(error) }; }
      await new Promise((resolve) => setTimeout(resolve, 900));
      return { playing: !video.paused, advanced: +(video.currentTime - before).toFixed(3) };
    })()`);
    await sleep(1200); // 等 worker target 的回调都收齐
    // 字幕子页（花字 / 样式 / 动画）放最后：最重，崩了也不影响前面已采到的证据
    const panels = [];
    if (!process.env.COP_COEP_SKIP_PANELS) {
      for (const text of ["花字", "字幕样式", "字幕动画"]) {
        const item = { name: text, ok: false, error: "" };
        try {
          await probe(edge.browser, edge.sessionId, `切《${text}》子页`,
            `[...document.querySelectorAll('button')].find((b) => b.textContent.trim() === '${text}')?.click(); true`);
          await sleep(1500);
          const panelState = await probe(edge.browser, edge.sessionId, `《${text}》探测`);
          item.ok = true;
          item.canvases = panelState.canvases.length;
        } catch (error) {
          item.error = String(error.message || error);
          panels.push(item);
          break;
        }
        panels.push(item);
      }
    }
    const hosts = [...new Set(state.requests.map((url) => {
      try { return new URL(url).host; } catch { return ""; }
    }).filter(Boolean))];
    return { label, editor, first, effect, exportState, library, play, panels,
      crashed: Boolean(state.crashed), workers: state.workers,
      workerTargets: state.workers.length, errors: state.errors,
      warnings: state.warnings, exceptions: state.exceptions, dialogs: state.dialogs,
      failures: state.failures, responses404: state.responses404, hosts };
  } catch (error) {
    console.log(`  [browser] 出错：${error.message}`);
    console.log(`  [browser] crashed=${state?.crashed} detached=${JSON.stringify(state?.detached)}`);
    console.log(`  [edge stderr 尾部] ${edge.stderr.join("").slice(-1200)}`);
    throw error;
  } finally {
    edge.child.kill();
    spawnSync("taskkill", ["/PID", String(edge.child.pid), "/T", "/F"], { stdio: "ignore" });
    edge.browser.socket.close();
    rmSync(profile, { recursive: true, force: true });
  }
}

// ---------- 判定与报告 ----------

const EXPECTED_WORKERS = (hc) => Math.min(Math.max(1, hc - 2), 8);
// 两个用例端口不同，比较基线前把端口抹掉，否则每条 URL 都"不一样"
const norm = (text) => String(text).replace(/127\.0\.0\.1:\d+/g, "127.0.0.1:PORT");

function keySet(items, render) {
  return new Set(items.map((item) => norm(render(item))));
}

function newOnSide(on, off, render) {
  const baseline = keySet(off, render);
  return on.filter((item) => !baseline.has(norm(render(item))));
}

function judge(off, on) {
  const fails = [];
  const notes = [];
  if (off.first.isolated !== false) fails.push("关：crossOriginIsolated 应该是 false");
  if (on.first.isolated !== true) fails.push("开：crossOriginIsolated 应该是 true");
  if (on.first.sab !== "function") fails.push("开：SharedArrayBuffer 不可用");
  if (off.exceptions.length) fails.push(`关：有未捕获异常：${JSON.stringify(off.exceptions.slice(0, 3))}`);
  if (on.exceptions.length) fails.push(`开：有未捕获异常：${JSON.stringify(on.exceptions.slice(0, 3))}`);

  // 两个用例各自的 404 / 资源失败做对照：开侧多出来的才算 COEP 造成的
  const extra404 = newOnSide(on.responses404, off.responses404,
    (item) => `${item.status} ${item.url}`);
  if (extra404.length) fails.push(`开：比关多出 404：${JSON.stringify(extra404.slice(0, 5))}`);
  const extraFail = newOnSide(on.failures, off.failures, (item) => JSON.stringify(item));
  if (extraFail.length) fails.push(`开：比关多出资源失败：${JSON.stringify(extraFail.slice(0, 5))}`);

  const hc = on.first.hardwareConcurrency || 0;
  const onPthread = on.workers.filter((worker) => /em-pthread/i.test(worker.title || ""));
  if (onPthread.length !== EXPECTED_WORKERS(hc)) {
    notes.push(`开：em-pthread worker ${onPthread.length} 个，按公式预期 ${EXPECTED_WORKERS(hc)} 个`
      + "（对不上不等于失败，但报告里要写清实际值）");
  }
  if (off.workerTargets !== 1) {
    notes.push(`关：worker 目标 ${off.workerTargets} 个（预期 1 个 JASSUB 单线程）`);
  }
  for (const [name, result] of [["关", off], ["开", on]]) {
    if (result.library.brokenImages > 0) {
      fails.push(`${name}：素材库有 ${result.library.brokenImages} 张图裂了`);
    }
    if (!result.play.playing || result.play.advanced <= 0.05) {
      fails.push(`${name}：视频没播起来（${JSON.stringify(result.play)}）`);
    }
    if (result.exportState.dialogs === 0) {
      notes.push(`${name}：导出弹窗没打开（选择器可能变了）`);
    }
    if (!result.effect.assCanvas) {
      notes.push(`${name}：字幕区间里 JASSUB canvas 没出现（字幕没有交给 libass 画）`);
    }
  }
  if (on.first.previewAssWithGl + on.effect.previewAssWithGl === 0) {
    notes.push("开：没看到 preview.ass?gl=1（GL 预览可能没触发）");
  }
  if (on.crashed && !off.crashed) {
    fails.push("开：打开字幕子页时渲染进程崩溃（关侧不崩；headless 需真实窗口复验）");
  }
  if (off.crashed) notes.push("关：也崩过（headless 环境问题，与 COOP/COEP 无关）");
  if (on.panels.length < 3) {
    notes.push(`开：字幕子页只测了 ${on.panels.length}/3（崩溃或跳过中断）`);
  }
  if (off.responses404.length) {
    notes.push("基线（关侧就有、与 COEP 无关）的 404："
      + JSON.stringify(off.responses404.slice(0, 6)));
  }
  return { fails, notes };
}

function summarizeWorkers(workers) {
  return workers.map((worker) => ({ name: worker.title || worker.url || "?" }));
}

function printCase(result) {
  const first = result.first;
  console.log(`\n=== ${result.label} @ ${result.editor} ===`);
  console.log(`crossOriginIsolated=${first.isolated}  SharedArrayBuffer=${first.sab}`
    + `  hardwareConcurrency=${first.hardwareConcurrency}`);
  console.log(`视频：${JSON.stringify(result.play)}`);
  for (const [name, snapshot] of [["首帧", first], ["特效区间", result.effect]]) {
    console.log(`  ${name} DOM：JASSUB canvas=${snapshot.assCanvas}，特效 canvas=${snapshot.texCanvas}，`
      + `手机预览=${snapshot.phone}，DOM 兜底字幕=${snapshot.domSubtitle}`);
    console.log(`  ${name} canvas 明细：${JSON.stringify(snapshot.canvases)}`);
  }
  console.log(`preview.ass 请求：${first.previewAss} 次（gl=1：${first.previewAssWithGl} 次），`
    + `特效区间处 gl=1：${result.effect.previewAssWithGl} 次`);
  console.log(`worker 目标：${result.workerTargets} 个 ${JSON.stringify(summarizeWorkers(result.workers))}`);
  console.log(`素材库图片：${result.library.images} 张，裂图 ${result.library.brokenImages} 张；`
    + `导出弹窗：${result.exportState.dialogs} 个；字幕行：${first.rows} 行`);
  console.log(`字幕子页：${JSON.stringify(result.panels)}；渲染进程崩溃=${result.crashed}`);
  console.log(`资源失败：${result.failures.length}；404：${result.responses404.length}；`
    + `页面 error：${result.errors.length}；未捕获异常：${result.exceptions.length}；`
    + `JS 弹窗：${result.dialogs.length}；请求 host：${JSON.stringify(result.hosts)}`);
  if (result.dialogs.length) console.log("  弹窗内容：", JSON.stringify(result.dialogs));
  if (result.warnings.length) console.log("  warning（含 jassub/字幕/wasm）：", result.warnings.slice(0, 6));
  if (result.responses404.length) console.log("  404 明细（前 8 条）：", result.responses404.slice(0, 8));
  if (result.failures.length) console.log("  失败明细（前 8 条）：", result.failures.slice(0, 8));
  if (result.errors.length) console.log("  error 明细（前 8 条）：", result.errors.slice(0, 8));
}

async function main() {
  const cases = [];
  const servers = [];
  // 调试用：COP_COEP_ONLY=on/off 只跑一侧（正常验收不设）
  const only = (process.env.COP_COEP_ONLY || "").trim().toLowerCase();
  const definitions = [["CUT_COOP_COEP=0（默认关）", false, PORT_OFF],
    ["CUT_COOP_COEP=1（灰度开）", true, PORT_ON]];
  const chosen = only
    ? definitions.filter(([, coop]) => (coop ? "on" : "off") === only)
    : definitions;
  // 硬看门狗：任何一步卡住都要留下日志退出，不能把 CI/终端吊死
  const watchdog = setTimeout(() => {
    console.error("[timeout] 检查 300s 没跑完，强制退出（可能卡在浏览器/服务启动）");
    process.exit(3);
  }, 300000);
  try {
    for (const [label, coop, port] of chosen) {
      console.log(`[step] ${label}：起服务 :${port}`);
      const server = await startServer(port, coop);
      servers.push(server);
      console.log(`[step] ${label}：服务就绪，查响应头`);
      const index = await headersOf(`${server.base}/`);
      const api = await headersOf(`${server.base}/api/system/health`);
      console.log(`\n--- ${label}：首页头 COOP=${index.coop} COEP=${index.coep}；`
        + `API 头 COOP=${api.coop} COEP=${api.coep} ---`);
      console.log(`[step] ${label}：启动 headless Edge 跑编辑器检查`);
      const result = await runBrowserCase(server.base, label);
      console.log(`[step] ${label}：浏览器检查完成`);
      cases.push(result);
    }
    for (const result of cases) printCase(result);
    if (cases.length < 2) {
      console.log("\n（只跑了一侧：COP_COEP_ONLY 调试模式，不做开/关对照判定）");
      return;
    }
    const { fails, notes } = judge(cases[0], cases[1]);
    if (notes.length) console.log("\n注意：", notes.join("\n      "));
    if (fails.length) {
      console.log("\nFAIL：", fails.join("\n      "));
      process.exitCode = 1;
    } else {
      console.log("\nPASS：开/关两侧的结构检查都过；收益口径见报告");
    }
  } finally {
    clearTimeout(watchdog);
    for (const server of servers) stopServer(server);
  }
}

main().catch((error) => {
  console.error("检查失败：", error);
  process.exitCode = 1;
});
