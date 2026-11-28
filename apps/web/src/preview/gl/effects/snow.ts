/**
 * snow 材质的 WebGL2 实现：pass 编排 + 参数类型。GLSL 在 `snow_shaders.ts`。
 *
 * `params` 是 Python 用 CPU 同一段代码算出的每帧标量（模糊 taps / 辉光 factor / 扫光
 * offset），这里**不重算曲线**——Phase 2 才把曲线求值搬进 TS，spike 阶段不引入第二个
 * 漂移源。纹理是 CPU 生成的文字层，浏览器不重写文字栅格。
 *
 * pass 顺序必须和 CPU `apps/server/infra/render/snow_effect.py` 一致：
 *   1. premultiply + rgb_separation + horizontal_blur   → blurPass（首遍，带分离）
 *   2. glow_pyramid：40% 降采样 → 每级 gamma 域 X/Y 高斯 → downsamplePass + 7×blurPass
 *   3. blend：7 级屏合 → outer/inner → 扫光 → 和文字屏合   → blendPass
 *   4. 放回整画布 + to_straight                           → outputPass
 */

import { beginPass, createFullscreenVao, createProgram, createRgbaTexture, createTarget,
         deleteTarget, drawFullscreen } from "../shader";
import type { RenderTarget } from "../shader";
import { BLEND_FS, BLUR_FS, DOWNSAMPLE_FS, GLOW_LEVELS, MAX_TAPS, OUTPUT_FS }
  from "./snow_shaders";

/** Phase 2 用它判断这套 snow 材质能不能走 GL（开关默认关，失败回退 2D）。 */
export const SNOW_SUPPORTED = true;

export type SnowTextLayer = { width: number; height: number; data: Uint8Array };

/** [位移(像素), 权重]。位移是 CPU `int(round(...))` 的结果，这里直接用、不再取整。 */
export type SnowTap = readonly [shift: number, weight: number];

export type SnowBlur = { center: number; taps: readonly SnowTap[] };

export type SnowGlowLayer = { factor: number; tint: readonly [number, number, number] };

export type SnowParams = {
  canvas: readonly [number, number];
  /** ROI（CPU 为省算力裁出来的区域；辉光/扫光不会超出 GLOW_MARGIN）。 */
  roi: readonly [number, number, number, number];
  /** 文字框，ROI 局部坐标（扫光椭圆按它算）。 */
  box: readonly [number, number, number, number];
  rgbSeparation: { shiftRed: number; shiftBlue: number };
  blur: SnowBlur;
  glow: {
    gamma: number;
    rtScale: number;
    levels: readonly SnowBlur[];
    outer: SnowGlowLayer;
    inner: SnowGlowLayer;
  };
  sweep: { offset: number; scaleStart: number };
};

export type SnowFrame = { width: number; height: number; rgba: Uint8Array };

/** 中间 pass 走 RGBA16F 还是 RGBA8：验收报告要标明走的哪条路，MAE 会差一截。 */
export type SnowRendererOptions = { floatTargets: boolean };

export class SnowMaterialRenderer {
  private readonly gl: WebGL2RenderingContext;
  private readonly floatTargets: boolean;
  private readonly vao: WebGLVertexArrayObject;
  private readonly blurProgram: WebGLProgram;
  private readonly downsampleProgram: WebGLProgram;
  private readonly blendProgram: WebGLProgram;
  private readonly outputProgram: WebGLProgram;
  private readonly locations = new WeakMap<WebGLProgram, Map<string, WebGLUniformLocation>>();
  private textTexture: WebGLTexture | null = null;
  private textLayer: SnowTextLayer | null = null;
  private targets: RenderTargets | null = null;
  private key = "";

  private constructor(gl: WebGL2RenderingContext, options: SnowRendererOptions) {
    this.gl = gl;
    this.floatTargets = options.floatTargets;
    this.vao = createFullscreenVao(gl);
    this.blurProgram = createProgram(gl, BLUR_FS);
    this.downsampleProgram = createProgram(gl, DOWNSAMPLE_FS);
    this.blendProgram = createProgram(gl, BLEND_FS);
    this.outputProgram = createProgram(gl, OUTPUT_FS);
    gl.disable(gl.BLEND);
    gl.pixelStorei(gl.UNPACK_ALIGNMENT, 1);
  }

  /** 没有上下文/编译失败都返回 null —— 调用方据此回退 2D，不抛异常。 */
  static create(gl: WebGL2RenderingContext | null,
                options: SnowRendererOptions): SnowMaterialRenderer | null {
    if (!gl) return null;
    try {
      return new SnowMaterialRenderer(gl, options);
    } catch {
      return null;
    }
  }

  /** 渲染一帧到内部整画布 RGBA8 目标；不读回（120 帧循环测速用这个）。 */
  render(layer: SnowTextLayer, params: SnowParams): void {
    if (params.glow.levels.length !== GLOW_LEVELS) {
      throw new Error(`snow 辉光层数应为 ${GLOW_LEVELS}，收到 ${params.glow.levels.length}`);
    }
    this.ensureTargets(params);
    this.ensureTextTexture(layer);
    this.blurPass(this.textTexture!, this.targets!.blurred, params.blur, "x", 1, 1,
                  params.rgbSeparation);
    this.downsamplePass();
    for (let index = 0; index < params.glow.levels.length; index += 1) {
      this.glowLevelPass(index, params);
    }
    this.blendPass(params);
    this.outputPass(params);
  }

  /**
   * 给预览/调试页上屏用：拿最终 RGBA8 输出纹理（只读，不转移所有权）。
   * **只在下次 `render()` 之前有效**：`ensureTargets` 换画布/ROI 尺寸时会释放重建，
   * 别跨帧存这个引用。上屏做法是拿它在自己的全屏 pass 里采样，不要回读转 PNG。
   */
  getOutputTexture(): WebGLTexture | null {
    return this.targets?.output.texture ?? null;
  }

  /** readPixels 取回整画布直通 alpha RGBA8（同步；最坏情况耗时里含它）。 */
  readFrame(): SnowFrame {
    const gl = this.gl;
    const target = this.targets!.output;
    gl.bindFramebuffer(gl.FRAMEBUFFER, target.framebuffer);
    const rgba = new Uint8Array(target.width * target.height * 4);
    gl.readPixels(0, 0, target.width, target.height, gl.RGBA, gl.UNSIGNED_BYTE, rgba);
    gl.bindFramebuffer(gl.FRAMEBUFFER, null);
    return { width: target.width, height: target.height, rgba };
  }

  dispose(): void {
    const gl = this.gl;
    if (this.textTexture) gl.deleteTexture(this.textTexture);
    this.releaseTargets();
    for (const program of [this.blurProgram, this.downsampleProgram, this.blendProgram,
                           this.outputProgram]) {
      gl.deleteProgram(program);
    }
    gl.deleteVertexArray(this.vao);
  }

  // ---------- 资源 ----------

  /** 按对象身份缓存纹理：同一层文字反复渲染只上传一次，换帧/换参数时传新对象。 */
  private ensureTextTexture(layer: SnowTextLayer): void {
    if (this.textLayer === layer && this.textTexture) return;
    if (this.textTexture) this.gl.deleteTexture(this.textTexture);
    this.textTexture = createRgbaTexture(this.gl, layer.width, layer.height, layer.data);
    this.textLayer = layer;
  }

  private ensureTargets(params: SnowParams): void {
    const width = params.roi[2] - params.roi[0];
    const height = params.roi[3] - params.roi[1];
    const smallWidth = Math.floor(width * params.glow.rtScale);
    const smallHeight = Math.floor(height * params.glow.rtScale);
    const key = `${width}x${height}@${smallWidth}x${smallHeight}/${params.canvas[0]}x${params.canvas[1]}`;
    if (this.targets && this.key === key) return;
    this.releaseTargets();
    const gl = this.gl;
    this.targets = {
      blurred: createTarget(gl, width, height, this.floatTargets),
      material: createTarget(gl, width, height, this.floatTargets),
      small: createTarget(gl, smallWidth, smallHeight, this.floatTargets),
      levelX: createTarget(gl, smallWidth, smallHeight, this.floatTargets),
      levels: Array.from({ length: params.glow.levels.length }, () =>
        createTarget(gl, smallWidth, smallHeight, this.floatTargets)),
      output: createTarget(gl, params.canvas[0], params.canvas[1], false),
    };
    this.key = key;
  }

  private releaseTargets(): void {
    if (!this.targets) return;
    for (const target of [this.targets.blurred, this.targets.material, this.targets.small,
                          this.targets.levelX, ...this.targets.levels, this.targets.output]) {
      deleteTarget(this.gl, target);
    }
    this.targets = null;
  }

  // ---------- pass ----------

  /** 分离折进 blur 的每个 tap；`separation` 非空表示这一遍要顺带做 RGB 分离。 */
  private blurPass(source: WebGLTexture, target: RenderTarget, blur: SnowBlur,
                   axis: "x" | "y", powIn: number, powOut: number,
                   separation: { shiftRed: number; shiftBlue: number } | null): void {
    const gl = this.gl;
    const program = this.blurProgram;
    const shifts = new Int32Array(MAX_TAPS);
    const weights = new Float32Array(MAX_TAPS);
    blur.taps.slice(0, MAX_TAPS).forEach((tap, index) => {
      shifts[index] = tap[0];
      weights[index] = tap[1];
    });
    beginPass(gl, target, target.width, target.height);
    gl.useProgram(program);
    this.bindTexture(program, "uSource", source, 0);
    gl.uniform2i(this.location(program, "uSize"), target.width, target.height);
    gl.uniform1i(this.location(program, "uAxis"), axis === "x" ? 0 : 1);
    gl.uniform1f(this.location(program, "uPowIn"), powIn);
    gl.uniform1f(this.location(program, "uPowOut"), powOut);
    gl.uniform1i(this.location(program, "uSeparation"), separation ? 1 : 0);
    gl.uniform1i(this.location(program, "uShiftRed"), separation ? separation.shiftRed : 0);
    gl.uniform1i(this.location(program, "uShiftBlue"), separation ? separation.shiftBlue : 0);
    gl.uniform1f(this.location(program, "uCenter"), blur.center);
    gl.uniform1i(this.location(program, "uTapCount"), Math.min(blur.taps.length, MAX_TAPS));
    gl.uniform1iv(this.location(program, "uShift[0]"), shifts);
    gl.uniform1fv(this.location(program, "uWeight[0]"), weights);
    drawFullscreen(gl, this.vao);
  }

  private downsamplePass(): void {
    const gl = this.gl;
    const source = this.targets!.blurred;
    const target = this.targets!.small;
    beginPass(gl, target, target.width, target.height);
    gl.useProgram(this.downsampleProgram);
    this.bindTexture(this.downsampleProgram, "uSource", source.texture, 0);
    gl.uniform2i(this.location(this.downsampleProgram, "uSourceSize"),
                 source.width, source.height);
    gl.uniform2f(this.location(this.downsampleProgram, "uScale"),
                 target.width / source.width, target.height / source.height);
    drawFullscreen(gl, this.vao);
  }

  private glowLevelPass(index: number, params: SnowParams): void {
    const level = params.glow.levels[index];
    const source = index === 0 ? this.targets!.small.texture
      : this.targets!.levels[index - 1].texture;
    const inverse = 1.0 / params.glow.gamma;
    this.blurPass(source, this.targets!.levelX, level, "x", params.glow.gamma, inverse, null);
    this.blurPass(this.targets!.levelX.texture, this.targets!.levels[index], level, "y",
                  params.glow.gamma, inverse, null);
  }

  private blendPass(params: SnowParams): void {
    const gl = this.gl;
    const material = this.targets!.material;
    const program = this.blendProgram;
    beginPass(gl, material, material.width, material.height);
    gl.useProgram(program);
    this.bindTexture(program, "uText", this.targets!.blurred.texture, GLOW_LEVELS);
    this.targets!.levels.forEach((level, index) => {
      this.bindTexture(program, `uLevels[${index}]`, level.texture, index);
    });
    gl.uniform2i(this.location(program, "uLevelSize"), this.targets!.small.width,
                 this.targets!.small.height);
    gl.uniform2i(this.location(program, "uRoiSize"), material.width, material.height);
    const box = params.box;
    gl.uniform4f(this.location(program, "uBox"), box[0], box[1],
                 Math.max(box[2] - box[0], 1), Math.max(box[3] - box[1], 1));
    gl.uniform1f(this.location(program, "uSweepOffset"), params.sweep.offset);
    gl.uniform1f(this.location(program, "uSweepScale"), params.sweep.scaleStart);
    gl.uniform1f(this.location(program, "uOuterFactor"), params.glow.outer.factor);
    gl.uniform3f(this.location(program, "uOuterTint"), ...params.glow.outer.tint);
    gl.uniform1f(this.location(program, "uInnerFactor"), params.glow.inner.factor);
    gl.uniform3f(this.location(program, "uInnerTint"), ...params.glow.inner.tint);
    drawFullscreen(gl, this.vao);
  }

  private outputPass(params: SnowParams): void {
    const gl = this.gl;
    const material = this.targets!.material;
    const target = this.targets!.output;
    beginPass(gl, target, target.width, target.height);
    gl.useProgram(this.outputProgram);
    this.bindTexture(this.outputProgram, "uMaterial", material.texture, 0);
    gl.uniform2i(this.location(this.outputProgram, "uRoiSize"), material.width, material.height);
    gl.uniform2i(this.location(this.outputProgram, "uRoiOffset"), params.roi[0], params.roi[1]);
    drawFullscreen(gl, this.vao);
  }

  // ---------- uniform 小工具 ----------

  private bindTexture(program: WebGLProgram, name: string, texture: WebGLTexture,
                      unit: number): void {
    const gl = this.gl;
    gl.activeTexture(gl.TEXTURE0 + unit);
    gl.bindTexture(gl.TEXTURE_2D, texture);
    gl.uniform1i(this.location(program, name), unit);
  }

  private location(program: WebGLProgram, name: string): WebGLUniformLocation {
    let cache = this.locations.get(program);
    if (!cache) {
      cache = new Map();
      this.locations.set(program, cache);
    }
    const cached = cache.get(name);
    if (cached) return cached;
    const location = this.gl.getUniformLocation(program, name);
    if (!location) throw new Error(`WebGL2 找不到 uniform「${name}」`);
    cache.set(name, location);
    return location;
  }
}

type RenderTargets = {
  blurred: RenderTarget;
  material: RenderTarget;
  small: RenderTarget;
  levelX: RenderTarget;
  levels: RenderTarget[];
  output: RenderTarget;
};
