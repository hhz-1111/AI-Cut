/**
 * WebGL2 上下文：创建 + 能力探测。**不可用时一律返回 null，不抛异常** ——
 * 回退路径（Phase 2 走原 2D 预览）靠这个 null 判断，所以这里不能有异常逃出去。
 */

/** 创建 WebGL2 时关掉抗锯齿/保留绘制缓冲：预览层要 readPixels 和合成，不需要窗口系统那套。 */
const CONTEXT_ATTRIBUTES: WebGLContextAttributes = {
  alpha: true,
  antialias: false,
  depth: false,
  stencil: false,
  premultipliedAlpha: false,
  preserveDrawingBuffer: true,
};

export type GlInfo = {
  /** 真实 GPU 名字（ANGLE 会把 D3D11 后端一起报出来），验收报告要记录。 */
  renderer: string;
  /** 能不能渲染到 RGBA16F 中间目标：不能就得退回 RGBA8，精度会差一截。 */
  floatTargets: boolean;
};

export type GlContext = {
  gl: WebGL2RenderingContext;
  info: GlInfo;
};

/**
 * 建上下文；失败返回 null。浏览器不给 WebGL2、或驱动/沙箱把上下文创建直接抛异常，
 * 都算失败——调用方只需要知道"能不能用"。
 */
export function createGlContext(canvas: HTMLCanvasElement): WebGL2RenderingContext | null {
  try {
    return canvas.getContext("webgl2", CONTEXT_ATTRIBUTES) as WebGL2RenderingContext | null;
  } catch {
    return null;
  }
}

/** 探测上下文能力；`EXT_color_buffer_float` 决定中间 pass 走 RGBA16F 还是 RGBA8。 */
export function describeGl(gl: WebGL2RenderingContext): GlInfo {
  const debug = gl.getExtension("WEBGL_debug_renderer_info");
  const renderer = debug
    ? String(gl.getParameter(debug.UNMASKED_RENDERER_WEBGL))
    : String(gl.getParameter(gl.RENDERER));
  return { renderer, floatTargets: Boolean(gl.getExtension("EXT_color_buffer_float")) };
}

/** 一步拿到上下文 + 能力；给拿不准是否支持 WebGL2 的调用方用。 */
export function getGlContext(canvas: HTMLCanvasElement): GlContext | null {
  const gl = createGlContext(canvas);
  if (!gl) return null;
  return { gl, info: describeGl(gl) };
}
