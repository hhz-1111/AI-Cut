/**
 * 整行特效（snow）的 WebGL2 预览渲染器（Phase 2 集成）。
 *
 * 输入是真实预览数据：后端按帧下发的文字层图（ROI 裁剪、直通 alpha）+ 每帧材质标量。
 * 渲染分辨率 = 2D 烘焙的预览小画布（如 203×360），再放大到 540×960，清晰度上限和 2D 一样。
 * 上屏用 `getOutputTexture()` + 全屏 blit（零回读），FBO 底行是文字层顶行所以必须翻 Y。
 * 一行只走一边：画过的行 key 会被 2D 通道剔掉；任何失败只让该行/整层回退 2D。
 */

import { SnowMaterialRenderer } from './effects/snow'
import { EffectParticleLayer } from './effectParticles'
import type { SnowBlur, SnowParams, SnowTextLayer } from './effects/snow'
import { beginPass, createFullscreenVao, createProgram, drawFullscreen } from './shader'
import { frameIndexAt } from '../../lib/animFrameLayer'
import type { PreviewEffect } from '../../api/typesEffect'

// flag 的真源在 `flags.ts`：这里 re-export 只为兼容 Phase 2 已有的 import 路径
export { gpuEffectsRequested, webgl2Available } from './flags'

const VIEW_WIDTH = 540
const VIEW_HEIGHT = 960
/** 产品预览用：透明画布、预乘 alpha（浏览器合成时才对）、保留绘制缓冲（暂停时也能截到）。 */
const CONTEXT_ATTRIBUTES: WebGLContextAttributes = {
  alpha: true, premultipliedAlpha: true, antialias: false,
  depth: false, stencil: false, preserveDrawingBuffer: true,
}
const OVERRIDE_KEYS = ['glowRadius', 'glowIntensity', 'sweepOffset', 'tintHue'] as const

/** 上屏 pass：输出纹理翻 Y + 双线性放大到视图；输出预乘 alpha（canvas 用 premultiplied）。 */
const DISPLAY_FS = `#version 300 es
precision highp float;
uniform sampler2D uFrame;
uniform vec2 uView;
out vec4 outColor;
vec4 bilinear(vec2 pos, ivec2 high) {
  vec2 base = floor(pos - 0.5);
  vec2 fraction = pos - 0.5 - base;
  ivec2 p = ivec2(base);
  vec4 c00 = texelFetch(uFrame, clamp(p, ivec2(0), high), 0);
  vec4 c10 = texelFetch(uFrame, clamp(p + ivec2(1, 0), ivec2(0), high), 0);
  vec4 c01 = texelFetch(uFrame, clamp(p + ivec2(0, 1), ivec2(0), high), 0);
  vec4 c11 = texelFetch(uFrame, clamp(p + ivec2(1, 1), ivec2(0), high), 0);
  return mix(mix(c00, c10, fraction.x), mix(c01, c11, fraction.x), fraction.y);
}
void main() {
  ivec2 size = textureSize(uFrame, 0);
  vec2 source = vec2(gl_FragCoord.x / uView.x, 1.0 - gl_FragCoord.y / uView.y) * vec2(size);
  vec4 color = bilinear(source, size - 1);
  outColor = vec4(clamp(color.rgb, 0.0, 1.0) * color.a, color.a);
}`;

/** 运行时参数覆盖：都是在服务端标量上做缩放/加偏移，不重算曲线。 */
export type GlOverrides = {
  glowRadius?: number
  glowIntensity?: number
  sweepOffset?: number
  tintHue?: number
}

type Row = {
  effect: PreviewEffect
  gl: NonNullable<PreviewEffect['gl']>
  scalars: SnowParams[] | null
  loading: boolean
  failed: boolean
  images: Map<string, HTMLImageElement>
  loaded: number
  frame: number
  layer: SnowTextLayer | null
  //: 雪花粒子层（CPU 栅格、GL 只合成）；null = 还没建
  particles: EffectParticleLayer | null
}

/** 行身份：同一行的 start/end/text 不会变，跨轮询稳定。 */
export function effectKeyOf(effect: PreviewEffect): string {
  return `${effect.start_sec}|${effect.end_sec}|${effect.text}`
}

export class EffectGlRenderer {
  private readonly canvas: HTMLCanvasElement
  private readonly gl: WebGL2RenderingContext
  private readonly renderer: SnowMaterialRenderer
  private readonly displayProgram: WebGLProgram
  private readonly displayVao: WebGLVertexArrayObject
  private readonly frameLocation: WebGLUniformLocation
  private readonly viewLocation: WebGLUniformLocation
  private readonly rows = new Map<string, Row>()
  private readonly onFatal: () => void
  private onReady: () => void = () => undefined
  private overrides: GlOverrides = {}
  private dead = false
  private constructor(canvas: HTMLCanvasElement, gl: WebGL2RenderingContext,
                      renderer: SnowMaterialRenderer, onFatal: () => void) {
    this.canvas = canvas
    this.gl = gl
    this.renderer = renderer
    this.onFatal = onFatal
    const program = createProgram(gl, DISPLAY_FS)
    const frameLocation = gl.getUniformLocation(program, 'uFrame')
    const viewLocation = gl.getUniformLocation(program, 'uView')
    if (!frameLocation || !viewLocation) throw new Error('上屏 shader 缺少 uniform')
    this.displayProgram = program
    this.displayVao = createFullscreenVao(gl)
    this.frameLocation = frameLocation
    this.viewLocation = viewLocation
    gl.blendFuncSeparate(gl.ONE, gl.ONE_MINUS_SRC_ALPHA, gl.ONE, gl.ONE_MINUS_SRC_ALPHA)
    canvas.addEventListener('webglcontextlost', this.handleContextLost)
  }

  static create(canvas: HTMLCanvasElement, onFatal: () => void): EffectGlRenderer | null {
    try {
      const gl = canvas.getContext('webgl2', CONTEXT_ATTRIBUTES) as WebGL2RenderingContext | null
      if (!gl) return null
      const floatTargets = Boolean(gl.getExtension('EXT_color_buffer_float'))
      const renderer = SnowMaterialRenderer.create(gl, { floatTargets })
      if (!renderer) return null
      return new EffectGlRenderer(canvas, gl, renderer, onFatal)
    } catch {
      return null
    }
  }

  /** 登记/清理 GL 行：数据每轮预览都换对象，按行身份对上就不重建。 */
  setEffects(items: PreviewEffect[], onReady: () => void): void {
    this.onReady = onReady
    if (this.dead) return
    const keep = new Set<string>()
    for (const effect of items) {
      const gl = effect.gl
      if (!gl || gl.key.length === 0) continue
      const key = effectKeyOf(effect)
      keep.add(key)
      if (!this.rows.has(key)) {
        this.rows.set(key, { effect, gl, scalars: null, loading: false, failed: false,
                             images: new Map(), loaded: 0, frame: -1, layer: null,
                             particles: null })
      }
      this.loadScalars(this.rows.get(key)!)
    }
    for (const key of [...this.rows.keys()]) {
      if (!keep.has(key)) this.rows.delete(key)
    }
  }

  /** 预载播放头附近行的文字层图；加载完调 onReady（暂停时也能补画）。 */
  preload(timeSec: number, onReady: () => void): void {
    this.onReady = onReady
    if (this.dead) return
    for (const row of this.rows.values()) {
      if (timeSec < row.effect.start_sec - 3 || timeSec > row.effect.end_sec + 3) continue
      this.loadScalars(row)
      this.loadFrames(row)
      this.loadParticles(row)
    }
  }

  /** 画当前时刻所有可画的 GL 行；返回真的走了 GL 的行 key（2D 通道据此跳过）。 */
  draw(timeSec: number): ReadonlySet<string> {
    const drawn = new Set<string>()
    if (this.dead) return drawn
    const gl = this.gl
    gl.disable(gl.BLEND)
    gl.bindFramebuffer(gl.FRAMEBUFFER, null)
    gl.viewport(0, 0, VIEW_WIDTH, VIEW_HEIGHT)
    gl.clearColor(0, 0, 0, 0)
    gl.clear(gl.COLOR_BUFFER_BIT)
    for (const [key, row] of this.rows) {
      if (row.failed || timeSec < row.effect.start_sec || timeSec >= row.effect.end_sec) continue
      this.loadScalars(row)
      if (!row.scalars) continue
      this.loadFrames(row)
      this.loadParticles(row)
      try {
        if (this.drawRow(row, timeSec)) drawn.add(key)
      } catch (error) {
        this.failRow(row)
        console.warn(`[gpuEffects] 「${row.effect.text}」这一行回退 2D：`, error)
      }
    }
    gl.disable(gl.BLEND)
    return drawn
  }

  setOverrides(overrides: GlOverrides): void {
    this.overrides = overrides
  }

  /** 只给验收脚本：按**渲染分辨率**读回直通 alpha（产品路径不用，上屏靠 blit 零回读）。 */
  readFrame(key: string, timeSec: number, materialOnly = false):
    { width: number; height: number; rgba: Uint8Array } | null {
    const row = this.rows.get(key)
    if (!row?.scalars || !row.effect.anim) return null
    const during = timeSec < row.effect.anim.end_sec
    const index = during ? frameIndexAt(row.effect.anim, timeSec)
      : row.effect.anim.frame_count - 1
    const layer = this.textLayerOf(row, index)
    if (!layer) return null
    this.renderer.render(layer, this.paramsOf(row, index))
    if (materialOnly || !row.particles) return this.renderer.readFrame()
    const material = this.renderer.getOutputTexture()
    if (!material) return null
    row.particles.composite(material, index)
    return row.particles.read()
  }

  /** 'ok' = scalars 和全部帧图都好了；'loading' 时 layer 先画 2D 兜着。 */
  rowStatus(key: string): 'missing' | 'failed' | 'loading' | 'ok' {
    const row = this.rows.get(key)
    if (!row) return 'missing'
    if (row.failed) return 'failed'
    const particles = row.particles?.status() === 'ok'
    if (row.scalars && row.loaded >= row.gl.frame_count && particles) return 'ok'
    return 'loading'
  }

  dispose(): void {
    this.dead = true
    this.canvas.removeEventListener('webglcontextlost', this.handleContextLost)
    for (const row of this.rows.values()) row.particles?.dispose()
    this.rows.clear()
    this.renderer.dispose()
    this.gl.deleteProgram(this.displayProgram)
    this.gl.deleteVertexArray(this.displayVao)
  }
  private readonly handleContextLost = (event: Event): void => {
    event.preventDefault()
    this.dead = true
    this.onFatal()
  }
  private drawRow(row: Row, timeSec: number): boolean {
    const anim = row.effect.anim
    if (!anim) return false
    const during = timeSec < anim.end_sec
    const index = during ? frameIndexAt(anim, timeSec) : anim.frame_count - 1
    const layer = this.textLayerOf(row, index)
    if (!layer) return false
    const gl = this.gl
    gl.disable(gl.BLEND)
    this.renderer.render(layer, this.paramsOf(row, index))
    const material = this.renderer.getOutputTexture()
    if (!material) throw new Error('渲染器输出纹理不可用')
    // 顺序必须和出片一致：材质 → 粒子（粒子缺图时 row 已经 failed，回退 2D）
    const texture = row.particles ? row.particles.composite(material, index) : material
    gl.enable(gl.BLEND)
    beginPass(gl, null, VIEW_WIDTH, VIEW_HEIGHT)
    gl.useProgram(this.displayProgram)
    gl.activeTexture(gl.TEXTURE0)
    gl.bindTexture(gl.TEXTURE_2D, texture)
    gl.uniform1i(this.frameLocation, 0)
    gl.uniform2f(this.viewLocation, VIEW_WIDTH, VIEW_HEIGHT)
    drawFullscreen(gl, this.displayVao)
    return true
  }
  private textLayerOf(row: Row, index: number): SnowTextLayer | null {
    if (row.layer && row.frame === index) return row.layer
    const image = row.images.get(frameUrl(row.gl.frame_url, index))
    if (!image?.complete || image.naturalWidth <= 0) return null
    row.layer = decodeLayer(image, row.gl)
    row.frame = index
    return row.layer
  }
  private paramsOf(row: Row, index: number): SnowParams {
    const scalars = row.scalars!
    const base = scalars[Math.min(index, scalars.length - 1)]
    const overrides = this.overrides
    if (OVERRIDE_KEYS.every((name) => overrides[name] === undefined)) return base
    const glow = {
      ...base.glow,
      outer: { ...base.glow.outer },
      inner: { ...base.glow.inner },
      levels: overrideLevels(base.glow.levels, overrides.glowRadius),
    }
    if (overrides.glowIntensity !== undefined) {
      glow.outer.factor = scaledFactor(glow.outer.factor, overrides.glowIntensity)
      glow.inner.factor = scaledFactor(glow.inner.factor, overrides.glowIntensity)
    }
    if (overrides.tintHue !== undefined) {
      glow.inner.tint = rotateTint(glow.inner.tint, overrides.tintHue)
    }
    return {
      ...base,
      glow,
      sweep: { ...base.sweep, offset: base.sweep.offset + (overrides.sweepOffset ?? 0) },
    }
  }
  private loadScalars(row: Row): void {
    if (row.scalars || row.loading || row.failed) return
    row.loading = true
    fetch(row.gl.scalars_url)
      .then((response) => {
        if (!response.ok) throw new Error(`HTTP ${response.status}`)
        return response.json() as Promise<SnowParams[]>
      })
      .then((scalars) => {
        if (!Array.isArray(scalars) || scalars.length !== row.gl.frame_count) {
          throw new Error(`标量帧数不对：${Array.isArray(scalars) ? scalars.length : '不是数组'}`)
        }
        row.scalars = scalars
        this.loadFrames(row)
        this.onReady()
      })
      .catch(() => this.failRow(row))
  }
  private loadFrames(row: Row): void {
    if (row.failed || row.scalars === null) return
    const roiWidth = row.gl.roi[2] - row.gl.roi[0]
    const roiHeight = row.gl.roi[3] - row.gl.roi[1]
    for (let index = 0; index < row.gl.frame_count; index += 1) {
      const url = frameUrl(row.gl.frame_url, index)
      if (row.images.has(url)) continue
      const image = new Image()
      image.decoding = 'async'
      image.addEventListener('load', () => {
        if (row.failed) return
        if (image.naturalWidth !== roiWidth || image.naturalHeight !== roiHeight) {
          this.failRow(row)   // 尺寸对不上 = 后端换了分辨率，回退 2D
          return
        }
        row.loaded += 1
        this.onReady()
      }, { once: true })
      image.addEventListener('error', () => this.failRow(row), { once: true })
      image.src = url
      row.images.set(url, image)
    }
  }
  private loadParticles(row: Row): void {
    if (row.failed || row.particles) return
    try {
      row.particles = new EffectParticleLayer(this.gl, row.gl,
        () => this.onReady(), () => this.failRow(row))
      row.particles.prepare()
    } catch {
      this.failRow(row)   // 材料没带粒子层 = 后端/前端版本对不上，宁可回退 2D
    }
  }
  private failRow(row: Row): void {
    row.failed = true
    row.images.clear()
    row.layer = null
    row.particles?.dispose()
    row.particles = null
  }
}

function frameUrl(template: string, index: number): string {
  return template.replace('{index}', String(index))
}

function decodeLayer(image: HTMLImageElement,
                     gl: NonNullable<PreviewEffect['gl']>): SnowTextLayer {
  const width = gl.roi[2] - gl.roi[0]
  const height = gl.roi[3] - gl.roi[1]
  const canvas = document.createElement('canvas')
  canvas.width = width
  canvas.height = height
  const context = canvas.getContext('2d', { willReadFrequently: true })
  if (!context) throw new Error('2D 上下文创建失败')
  context.drawImage(image, 0, 0)
  const pixels = context.getImageData(0, 0, width, height)
  return { width, height, data: new Uint8Array(pixels.data.buffer as ArrayBuffer) }
}

/** 半径缩放：只缩每个 tap 的位移，中心权重不变（视觉上就是辉光半径变大变小）。 */
function overrideLevels(levels: readonly SnowBlur[], radius: number | undefined):
  readonly SnowBlur[] {
  if (radius === undefined || radius === 1) return levels
  return levels.map((level) => ({
    center: level.center,
    taps: level.taps.map(([shift, weight]) =>
      [Math.max(1, Math.round(shift * radius)), weight] as const),
  }))
}

/** 后端给的是 factor，强度缩放要换回 intensity 再算回 factor（factor=(i*0.5)^(1/2.4)）。 */
function scaledFactor(factor: number, scale: number): number {
  return scale === 1 ? factor : factor * scale ** (1 / 2.4)
}

/** 内层 tint 色相旋转（和调试页同一套 SVG hue-rotate 矩阵）。 */
function rotateTint(tint: readonly [number, number, number], degrees: number):
  readonly [number, number, number] {
  const angle = (degrees * Math.PI) / 180
  const cos = Math.cos(angle)
  const sin = Math.sin(angle)
  const row1 = [0.213 + 0.787 * cos - 0.213 * sin, 0.715 - 0.715 * cos - 0.715 * sin,
                0.072 - 0.072 * cos + 0.928 * sin]
  const row2 = [0.213 - 0.213 * cos + 0.143 * sin, 0.715 + 0.285 * cos + 0.14 * sin,
                0.072 - 0.072 * cos - 0.283 * sin]
  const row3 = [0.213 - 0.213 * cos - 0.787 * sin, 0.715 - 0.715 * cos + 0.715 * sin,
                0.072 + 0.928 * cos + 0.072 * sin]
  const dot = (row: number[]): number =>
    clamp01(row[0] * tint[0] + row[1] * tint[1] + row[2] * tint[2])
  return [dot(row1), dot(row2), dot(row3)]
}

function clamp01(value: number): number {
  return Math.min(Math.max(value, 0), 1)
}
