/**
 * 预览音频/音画同步验收：headless Edge 量播放/seek/预览轴 + 540p 代理 ffmpeg 全解码。
 * muted/volume/currentTime/paused/webkitAudioDecodedByteCount 足以排除"静音残留 / 第二个
 * 未静音播放器 / 音轨死掉 / seek 映射错"；体感只能手测（docs/PREVIEW_AUDIO.md）。
 * 跑法：node scripts/bench/preview_audio_check.mjs；退出码 0=全过。
 */
import { spawnSync } from "node:child_process";
import { mkdtempSync, rmSync, statSync, writeFileSync } from "node:fs";
import { tmpdir } from "node:os";
import path from "node:path";
import { fileURLToPath } from "node:url";
import { evaluate, exposePage, launchEdge, sleep } from "./coop_coep_cdp.mjs";
const ROOT = path.resolve(path.dirname(fileURLToPath(import.meta.url)), "..", "..");
const argOf = (name, fallback) => (process.argv.find((item) => item.startsWith(`--${name}=`)) || "")
  .split("=")[1] || fallback;
const BASE = argOf("base", "http://127.0.0.1:8000"); const PROJECT = argOf("project", "prj_eb177c7f378c");

/** 页面媒体元素快照。基座 = .ed-phone-video 且不是 .ed-phone-broll 的那个。 */
const MEDIA_PROBE = `(() => {
  const media = [...document.querySelectorAll('video,audio')].map((n) => ({
    tag: n.tagName, cls: n.className, src: (n.currentSrc || n.src || '').slice(-80),
    muted: n.muted, volume: Number(n.volume), paused: n.paused, readyState: n.readyState,
    currentTime: +Number(n.currentTime || 0).toFixed(3),
    decoded: typeof n.webkitAudioDecodedByteCount === 'number' ? n.webkitAudioDecodedByteCount : null,
  }));
  const base = media.find((m) => m.tag === 'VIDEO' && String(m.cls).includes('ed-phone-video') && !String(m.cls).includes('ed-phone-broll')) || null;
  return { media, base, audioTags: document.querySelectorAll('audio').length,
    playingAudio: media.filter((m) => !m.muted && m.volume > 0 && !m.paused),
    timecode: document.querySelector('.ed-tl-time')?.textContent || '' };
})()`;
const state = (edge) => evaluate(edge.browser, edge.sessionId, MEDIA_PROBE);
const near = (actual, expected, tolerance) => Math.abs(actual - expected) <= tolerance;
function check(rows, ok, name, detail = "") {
  rows.push({ ok, name, detail }); console.log(`${ok ? "PASS" : "FAIL"}  ${name}${detail ? "：" + detail : ""}`); }
async function mouse(edge, type, x, y) {
  await edge.browser.send("Input.dispatchMouseEvent", { type, x, y,
    button: type === "mouseMoved" ? "none" : "left",
    buttons: type === "mouseMoved" ? 0 : 1, clickCount: type === "mouseMoved" ? 0 : 1 }, edge.sessionId);
}
/** 点手机预览：pressPreview → toggle/playRange，真实用户手势（headless 不拦声音）。
 *  先滚进视口：前面点过时间码输入框后页面可能滚到时间轴，手机跑到视口外会点空。 */
async function clickPhone(edge) {
  const box = await evaluate(edge.browser, edge.sessionId, `(() => {
    const n = document.querySelector('.ed-phone');
    if (!n) return null;
    n.scrollIntoView({ block: 'center', inline: 'nearest' });
    const b = n.getBoundingClientRect();
    return { left: b.left, top: b.top, width: b.width, height: b.height };
  })()`);
  if (!box) throw new Error("找不到 .ed-phone 预览手机");
  await sleep(200);
  const x = box.left + box.width / 2; const y = box.top + box.height / 2;
  await mouse(edge, "mousePressed", x, y); await mouse(edge, "mouseReleased", x, y);
  await sleep(250);
}
/** 走时间轴时间码输入框跳帧（真实 UI 路径，最终调 film.seek）。 */
async function seekToFrame(edge, frame) {
  const opened = await evaluate(edge.browser, edge.sessionId, "(() => { const b = document.querySelector('.ed-tl-time'); if (!b) return false; b.click(); return true; })()");
  if (!opened) throw new Error("找不到时间码按钮 .ed-tl-time");
  await sleep(200);
  const result = await evaluate(edge.browser, edge.sessionId, `(() => {
    const input = document.querySelector('.ed-tl-time-input');
    if (!input) return 'no-input';
    Object.getOwnPropertyDescriptor(HTMLInputElement.prototype, 'value')
      .set.call(input, ${JSON.stringify(String(frame))});
    input.dispatchEvent(new Event('input', { bubbles: true }));
    input.dispatchEvent(new KeyboardEvent('keydown', { key: 'Enter', bubbles: true }));
    return 'ok';
  })()`);
  if (result !== "ok") throw new Error(`时间码输入失败：${result}`);
  await sleep(700);
}

/** 预览轴悬停：轨道可能一半在视口外，先 scrollIntoView 再发鼠标事件，否则事件落空。 */
async function hoverTrack(edge, ratio) {
  const box = await evaluate(edge.browser, edge.sessionId, `(() => {
    const n = document.querySelector('.ed-tl-track');
    if (!n) return null;
    n.scrollIntoView({ block: 'center', inline: 'nearest' });
    const b = n.getBoundingClientRect();
    return { left: b.left, top: b.top, width: b.width, height: b.height, viewport: window.innerHeight };
  })()`);
  if (!box) throw new Error("找不到时间轴轨道 .ed-tl-track");
  await sleep(300);
  const x = box.left + Math.min(Math.max(box.width * ratio, 8), box.width - 8);
  await mouse(edge, "mouseMoved", x, Math.min(box.top + box.height / 2, box.viewport - 40));
  await sleep(600);
}
async function checkPlayback(edge, rows, project) {
  const initial = await state(edge);
  check(rows, Boolean(initial.base), "编辑器加载出基座 <video>", initial.base?.src);
  check(rows, initial.audioTags === 0, "页面没有 <audio> 元素", `${initial.audioTags} 个`);
  if (!initial.base) return false;
  check(rows, initial.base.muted === false, "基座 <video> 不静音", `muted=${initial.base.muted}`);
  check(rows, initial.base.volume > 0, "基座 <video> 音量 > 0", `volume=${initial.base.volume}`);
  await clickPhone(edge);
  await sleep(3000);
  const playing = await state(edge);
  check(rows, playing.base && !playing.base.paused, "点播放后基座在播", `currentTime=${playing.base?.currentTime}`);
  check(rows, (playing.base?.currentTime ?? 0) >= 2.5, "播放 3s 后 currentTime 前进 ≥2.5s", `currentTime=${playing.base?.currentTime}`);
  check(rows, playing.playingAudio.length === 1 && playing.playingAudio[0].tag === "VIDEO",
    "播放时只有基座一个未静音媒体在响", JSON.stringify(playing.playingAudio.map((m) => m.cls)));
  if (initial.base.decoded !== null && playing.base?.decoded !== null) {
    check(rows, playing.base.decoded > initial.base.decoded, "webkitAudioDecodedByteCount 在增长（音频真在解码）",
      `${initial.base.decoded} → ${playing.base.decoded}`);
  } else {
    console.log("INFO  本环境读不到 webkitAudioDecodedByteCount：音频解码进度记「不可测」");
  }
  await clickPhone(edge);
  await sleep(400);
  check(rows, (await state(edge)).base?.paused === true, "再点一下能暂停");
  return true;
}

async function checkSeeks(edge, rows, project) {
  const { fps, inFrame } = project;
  const start = inFrame / fps;
  const frames = 1 / fps + 0.02;
  for (const sec of [5, 20, 40]) {
    const target = Math.min(sec, project.timelineSec);
    await seekToFrame(edge, Math.round(target * fps));
    const seeked = await state(edge);
    check(rows, near(seeked.base?.currentTime ?? -1, start + target, frames), `seek 到 ${sec}s 后 currentTime 对得上`,
      `期望 ${(start + target).toFixed(2)}s，实际 ${seeked.base?.currentTime}`);
    if (target >= project.timelineSec - 1.5) {
      console.log(`INFO  ${sec}s 已到工程末尾（${project.timelineSec.toFixed(1)}s），只验 seek 不验继续播放`);
      continue;
    }
    await clickPhone(edge);
    await sleep(1000);
    const played = await state(edge);
    check(rows, (played.base?.currentTime ?? 0) > start + target + 0.5, `${sec}s 处播放 1s 后时间继续前进`,
      `currentTime=${played.base?.currentTime}`);
    check(rows, played.playingAudio.length === 1, `${sec}s 处播放时仍只有一个声音源`, `${played.playingAudio.length} 个`);
    await clickPhone(edge);
    await sleep(300);
  }
}

async function checkPreviewAxis(edge, rows, project) {
  const start = project.inFrame / project.fps;
  const before = await state(edge);
  await hoverTrack(edge, 0.35);
  const hovered = await state(edge);
  const expected = start + 0.35 * project.timelineSec;
  check(rows, hovered.base !== null && Math.abs(hovered.base.currentTime - before.base.currentTime) > 1
    && near(hovered.base.currentTime, expected, 2 / project.fps + 0.2),
    "预览轴悬停把画面 seek 到鼠标位置", `期望 ≈${expected.toFixed(2)}s，实际 ${hovered.base?.currentTime}`);
  check(rows, hovered.timecode === before.timecode, "预览轴悬停不改播放头时间码",
    `${before.timecode} → ${hovered.timecode}`);
  await mouse(edge, "mouseMoved", 4, 4);
  await sleep(500);
  const left = await state(edge);
  check(rows, near(left.base?.currentTime ?? -1, before.base.currentTime, 0.5), "鼠标离开时间轴后画面回到播放头",
    `回位 ${left.base?.currentTime}（播放头 ${before.base.currentTime}）`);
}

async function browserChecks(project) {
  const rows = [];
  const profile = mkdtempSync(path.join(tmpdir(), "preview-audio-"));
  const editor = `${BASE}/#/p/${PROJECT}/edit`; const edge = await launchEdge(profile);
  console.log(`\n=== headless Edge：${editor}（${project.fps}fps，in_frame=${project.inFrame}）===`);
  try {
    await exposePage(edge.browser, edge.sessionId);
    await edge.browser.send("Page.navigate", { url: editor }, edge.sessionId);
    await sleep(9000);
    if (await checkPlayback(edge, rows, project)) {
      await checkSeeks(edge, rows, project);
      await checkPreviewAxis(edge, rows, project);
    }
    return rows;
  } finally {
    edge.child.kill();
    spawnSync("taskkill", ["/PID", String(edge.child.pid), "/T", "/F"], { stdio: "ignore" });
    edge.browser.socket.close();
    try { rmSync(profile, { recursive: true, force: true }); } catch { /* Edge 还没退干净 */ }
  }
}
const PY = path.join(ROOT, ".venv", "Scripts", "python.exe");
function toolOf(name) {
  const code = "import sys; sys.path.insert(0, 'apps');"
    + "from server.infra.media import find_ffprobe, find_ffmpeg;"
    + `print(find_ffprobe() if '${name}' == 'ffprobe' else find_ffmpeg())`;
  const run = spawnSync(PY, ["-c", code], { cwd: ROOT, encoding: "utf8" });
  if (run.status !== 0) throw new Error(`找不到 ${name}：${run.stderr}`);
  return run.stdout.trim().split(/\r?\n/).pop();
}
function decodeErrors(tool, file, extra) {
  const run = spawnSync(tool, ["-v", "error", "-nostdin", "-i", file, ...extra, "-f", "null", "-"],
    { encoding: "utf8" });
  return (run.stderr || "").split(/\r?\n/).filter((line) => line.trim());
}
async function proxyChecks(project) {
  const rows = [];
  const ffprobe = toolOf("ffprobe"); const ffmpeg = toolOf("ffmpeg");
  const asset = project.assetId.split("/").map(encodeURIComponent).join("/"); const url = `${BASE}/api/media/${asset}/file?profile=540p`;
  console.log("\n=== 540p 代理音频 ===");
  const response = await fetch(url);
  const folder = mkdtempSync(path.join(tmpdir(), "preview-audio-proxy-"));
  const proxy = path.join(folder, "proxy-540p.mp4");
  try {
    writeFileSync(proxy, Buffer.from(await response.arrayBuffer()));
    const size = statSync(proxy).size;
    check(rows, response.status === 200 && size > 0, "代理下载成功",
      `HTTP ${response.status}，${(size / 1024 / 1024).toFixed(1)}MB`);
    const probe = spawnSync(ffprobe, ["-v", "error", "-show_entries", "format=duration:stream=codec_type,codec_name,sample_rate,channels", "-of", "json", proxy], { encoding: "utf8" });
    const info = JSON.parse(probe.stdout || "{}");
    const streams = info.streams || [];
    const audio = streams.find((item) => item.codec_type === "audio"); const video = streams.find((item) => item.codec_type === "video");
    const proxySec = Number(info.format?.duration || 0);
    check(rows, Boolean(audio), "代理里有音频流",
      audio ? `${audio.codec_name} ${audio.sample_rate}Hz ${audio.channels}ch` : "没有");
    check(rows, Boolean(video), "代理里有视频流", video?.codec_name || "没有");
    check(rows, proxySec >= project.timelineSec - 1, "代理时长达标",
      `代理 ${proxySec.toFixed(2)}s，工程 ${project.timelineSec.toFixed(2)}s`);
    const audioErrors = decodeErrors(ffmpeg, proxy, ["-vn"]);
    check(rows, audioErrors.length === 0, "代理音频能完整解码（0 错误）", audioErrors.slice(0, 3).join(" / ") || "0 条错误");
    const fullErrors = decodeErrors(ffmpeg, proxy, []);
    check(rows, fullErrors.length === 0, "代理整文件能完整解码（0 错误）", fullErrors.slice(0, 3).join(" / ") || "0 条错误");
    return rows;
  } finally {
    try { rmSync(folder, { recursive: true, force: true }); } catch { /* 文件可能还被占 */ }
  }
}
async function projectOf() {
  const response = await fetch(`${BASE}/api/projects/${encodeURIComponent(PROJECT)}`);
  if (!response.ok) throw new Error(`读工程失败：HTTP ${response.status}`);
  const timeline = (await response.json()).timeline || {};
  const [num, den] = String(timeline.fps ?? "25").split("/");
  const fps = den ? Number(num) / Number(den) : Number(num);
  const safeFps = Number.isFinite(fps) && fps > 0 ? fps : 25;
  return { fps: safeFps, timelineSec: Number(timeline.duration_frames || 0) / safeFps, assetId: String(timeline.base?.asset_id || ""), inFrame: Number(timeline.base?.in_frame || 0) };
}
async function main() {
  const project = await projectOf();
  console.log(`工程 ${PROJECT}：${project.fps}fps、${project.timelineSec.toFixed(1)}s、in_frame=${project.inFrame}、素材=${project.assetId}`);
  const rows = [...await browserChecks(project), ...await proxyChecks(project)];
  const failed = rows.filter((row) => !row.ok);
  console.log(`\n结果：${rows.length - failed.length}/${rows.length} PASS`);
  if (failed.length) {
    console.log("FAIL：", failed.map((row) => row.name).join("；"));
    process.exitCode = 1;
  } else {
    console.log("全部 PASS（体感项按 docs/PREVIEW_AUDIO.md 手测）");
  }
}
main().catch((error) => {
  console.error("检查失败：", error);
  process.exitCode = 1;
});
