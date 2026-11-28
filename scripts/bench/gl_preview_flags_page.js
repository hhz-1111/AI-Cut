/**
 * flag 语义验收（`gl_preview_api_page.js` / `gl_preview_huazi_page.js` 共用；由对应
 * check 脚本内联进 harness，不是 node 模块，也不要单独跑）。
 *
 * 验什么（对应 task-21 的"默认 auto"）：
 *  1. 默认 auto：无参数、无存储时，有 WebGL2 就走 GL；WebGL2 不可用（getContext 返
 *     null / 抛异常）时不走 GL，且探测失败**不缓存**（恢复后要能回到 true）；
 *  2. localStorage 记住用户选择（on/off/auto，大小写不敏感）；
 *  3. URL `?gpuEffects=` 临时覆盖 localStorage，且不写 localStorage；非法值忽略；
 *  4. 端到端：按 flag 结果发预览请求，auto 带 `gl=1`、off 不带 `gl`。
 *
 * ctx = { requested: () => boolean, request: (flag: boolean) => Promise<string>,
 *         record: (message) => void }
 *   · requested() 是真实的 `gpuEffectsRequested()`；
 *   · request(flag) 用给定 flag 发一次预览请求，返回请求 URL（页面里用 fetch 桩截获）。
 * 返回 flags 对象；键名固定，check 脚本按它断言。
 */
async function runFlagChecks(ctx) {
  const flags = {};
  const base = window.location.pathname;
  const realGetContext = HTMLCanvasElement.prototype.getContext;
  const probeWith = (patched) => {
    HTMLCanvasElement.prototype.getContext = patched;
    try {
      return ctx.requested();
    } finally {
      HTMLCanvasElement.prototype.getContext = realGetContext;
    }
  };
  try {
    flags.autoWhenNoWebgl2 = probeWith(function () { return null; }) === false;
    flags.autoWhenProbeThrows = probeWith(function () {
      throw new Error("模拟驱动拒绝");
    }) === false;
  } catch (error) {
    ctx.record("无 WebGL2 模拟抛异常：" + error);
  }
  // 矩阵：存储值 / URL 参数 / 期望；每格都先改环境再问一次真实 flag
  const cases = [
    ["requestedDefault", null, "", true],
    ["requestedStoredOff", "off", "", false],
    ["requestedStoredAuto", "auto", "", true],
    ["requestedStoredUpperCase", "ON", "", true],
    ["requestedUrlOnBeatsStoredOff", "off", "?gpuEffects=on", true],
    ["requestedUrlOffBeatsStoredOn", "on", "?gpuEffects=off", false],
    ["requestedUrlAuto", "off", "?gpuEffects=auto", true],
    ["requestedUrlInvalidFallsBack", "on", "?gpuEffects=bogus", true],
  ];
  for (const [name, stored, query, expected] of cases) {
    window.localStorage.removeItem("gpuEffects");
    if (stored) window.localStorage.setItem("gpuEffects", stored);
    window.history.replaceState(null, "", base + query);
    flags[name] = ctx.requested() === expected;
  }
  // URL 覆盖是临时的：跑完不能把用户存的 off 改成 on
  window.localStorage.setItem("gpuEffects", "off");
  window.history.replaceState(null, "", base + "?gpuEffects=on");
  ctx.requested();
  flags.urlDidNotWriteStorage = window.localStorage.getItem("gpuEffects") === "off";
  // 端到端：显式传参的开关 + 默认 auto 的请求都不能搞反
  window.localStorage.removeItem("gpuEffects");
  window.history.replaceState(null, "", base);
  flags.offUrl = await ctx.request(false);
  flags.onUrl = await ctx.request(true);
  flags.defaultRequestHasGl = String(await ctx.request(ctx.requested())).includes("gl=1");
  window.history.replaceState(null, "", base + "?gpuEffects=off");
  flags.urlOffRequestHasNoGl = !String(await ctx.request(ctx.requested())).includes("gl=");
  window.history.replaceState(null, "", base);
  window.localStorage.removeItem("gpuEffects");
  return flags;
}

window.GlPreviewFlagChecks = { run: runFlagChecks };
