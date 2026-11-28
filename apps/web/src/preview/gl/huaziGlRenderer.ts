/**
 * 动画花字的 WebGL2 预览渲染器（Phase 3）。
 *
 * 每帧 = 同一批字图 × 逐帧变换：字图由服务端栅格好（`chars/*.png`），每帧的「画哪个字、
 * 什么落点/缩放/旋转/透明度」由服务端用生产 `huazi_bake` 同款几何算好（`motions.json`）。
 * 这里只按绘制顺序画四边形：先渲到 **烘焙帧同尺寸** 的 region FBO，再按 2D
 * `drawAnimFrame` 同款位置 blit 到 540×960 视图 —— 清晰度与现有 2D 花字一致。
 *
 * 采样口径（对齐 CPU `_transformed`）和 shader 源码见 `huaziGlShaders.ts`。
 * 一行只走一边：画过的 key 会被 2D 通道剔掉；失败按条/整层回退 2D。
 */

import { createTarget, deleteTarget } from './shader'
import type { RenderTarget } from './shader'
import { frameIndexAt } from '../../lib/animFrameLayer'
import type { PreviewHuazi, PreviewHuaziGl } from '../../api/typesHuazi'
import { BLIT_FS, BLIT_VS, CORNERS, QUAD_FS, QUAD_VS } from './huaziGlShaders'

const VIEW_WIDTH = 540
const VIEW_HEIGHT = 960
/** 透明画布、预乘 alpha（合成时才对）、保留绘制缓冲（暂停时也能截到）。 */
const CONTEXT_ATTRIBUTES: WebGLContextAttributes = {
  alpha: true, premultipliedAlpha: true, antialias: false,
  depth: false, stencil: false, preserveDrawingBuffer: true,
}

export type HuaziQuad = {
  s: number; l: number; x: number; y: number; w: number; h: number
  rotate: number; alpha: number
}
type SpriteLayer = { name: string; w: number; h: number }
type Sprite = { char: string; layers: SpriteLayer[] }
type Motions = {
  revision: string
  sprites: Sprite[]
  frames: { quads: HuaziQuad[] }[]
}
type Item = {
  key: string
  huazi: PreviewHuazi
  gl: PreviewHuaziGl
  motions: Motions | null
  loading: boolean
  failed: boolean
  images: Map<string, HTMLImageElement>
  textures: Map<string, WebGLTexture>
  loaded: number
  total: number
  target: RenderTarget | null
}

export class HuaziGlRenderer {
  private readonly canvas: HTMLCanvasElement
  private readonly gl: WebGL2RenderingContext
  private readonly quadProgram: WebGLProgram
  private readonly blitProgram: WebGLProgram
  private readonly quadVao: WebGLVertexArrayObject
  private readonly blitVao: WebGLVertexArrayObject
  private readonly quadUniforms: Record<string, WebGLUniformLocation>
  private readonly blitUniforms: Record<string, WebGLUniformLocation>
  private readonly items = new Map<string, Item>()
  private readonly onFatal: () => void
  private onReady: () => void = () => undefined
  private dead = false

  private constructor(canvas: HTMLCanvasElement, gl: WebGL2RenderingContext,
                      quadProgram: WebGLProgram, blitProgram: WebGLProgram,
                      onFatal: () => void) {
    this.canvas = canvas
    this.gl = gl
    this.quadProgram = quadProgram
    this.blitProgram = blitProgram
    this.quadVao = createCornerVao(gl)
    this.blitVao = createCornerVao(gl)
    this.quadUniforms = uniformsOf(gl, quadProgram,
                                   ['uCanvas', 'uCenter', 'uSize', 'uRotate',
                                    'uSpriteSize', 'uAlpha', 'uSprite'])
    this.blitUniforms = uniformsOf(gl, blitProgram, ['uRect', 'uView', 'uFrame'])
    this.onFatal = onFatal
    gl.pixelStorei(gl.UNPACK_PREMULTIPLY_ALPHA_WEBGL, false)
    canvas.addEventListener('webglcontextlost', this.handleContextLost)
  }

  static create(canvas: HTMLCanvasElement, onFatal: () => void): HuaziGlRenderer | null {
    try {
      const gl = canvas.getContext('webgl2', CONTEXT_ATTRIBUTES) as WebGL2RenderingContext | null
      if (!gl) return null
      return new HuaziGlRenderer(canvas, gl, createProgram(gl, QUAD_VS, QUAD_FS),
                                 createProgram(gl, BLIT_VS, BLIT_FS), onFatal)
    } catch {
      return null
    }
  }

  /** 登记/清理：数据每轮预览都换对象，按 `gl.key` 对上就不重建。 */
  setItems(items: PreviewHuazi[], onReady: () => void): void {
    this.onReady = onReady
    if (this.dead) return
    const keep = new Set<string>()
    for (const huazi of items) {
      if (!huazi.anim || !huazi.gl) continue
      keep.add(huazi.gl.key)
      if (!this.items.has(huazi.gl.key)) this.items.set(huazi.gl.key, emptyItem(huazi))
      this.loadMotions(this.items.get(huazi.gl.key)!)
    }
    for (const key of [...this.items.keys()]) {
      if (!keep.has(key)) this.release(this.items.get(key)!)
    }
  }

  preload(timeSec: number, onReady: () => void): void {
    this.onReady = onReady
    if (this.dead) return
    for (const item of this.items.values()) {
      if (timeSec < item.huazi.start_sec - 3 || timeSec > item.huazi.end_sec + 3) continue
      this.loadMotions(item)
      this.loadSprites(item)
    }
  }

  /** 画当前时刻所有可画的动画花字；返回真的走了 GL 的 key（2D 通道据此跳过）。 */
  draw(items: PreviewHuazi[], timeSec: number): ReadonlySet<string> {
    const drawn = new Set<string>()
    if (this.dead) return drawn
    const gl = this.gl
    gl.bindFramebuffer(gl.FRAMEBUFFER, null)
    gl.viewport(0, 0, VIEW_WIDTH, VIEW_HEIGHT)
    gl.disable(gl.BLEND)
    gl.clearColor(0, 0, 0, 0)
    gl.clear(gl.COLOR_BUFFER_BIT)
    for (const huazi of items) {
      const anim = huazi.anim
      const key = huazi.gl?.key
      if (!anim || !key) continue
      const item = this.items.get(key)
      if (!item || item.failed) continue
      if (timeSec < huazi.start_sec || timeSec >= anim.end_sec) continue
      this.loadMotions(item)
      if (this.itemStatus(key) !== 'ok') continue
      // 动画段最后一帧（和定格图）CPU 用的是整行栅格裁切，2D 层负责，GL 不抢
      const index = frameIndexAt(anim, timeSec)
      if (index >= item.motions!.frames.length) continue
      try {
        this.renderFrame(item, index)
        this.blit(item)
        drawn.add(key)
      } catch (error) {
        this.fail(item)
        console.warn('[gpuHuazi] 这一行回退 2D：', error)
      }
    }
    gl.disable(gl.BLEND)
    return drawn
  }

  /** 只给验收脚本：把某帧按 region 原生分辨率读回（行序翻成从上到下，方便和 PNG 比）。 */
  readFrame(key: string, frameIndex: number):
    { width: number; height: number; rgba: Uint8Array } | null {
    const item = this.items.get(key)
    if (!item || this.itemStatus(key) !== 'ok') return null
    this.renderFrame(item, frameIndex)
    const target = item.target!
    const gl = this.gl
    const stride = target.width * 4
    const raw = new Uint8Array(stride * target.height)
    gl.bindFramebuffer(gl.FRAMEBUFFER, target.framebuffer)
    gl.readPixels(0, 0, target.width, target.height, gl.RGBA, gl.UNSIGNED_BYTE, raw)
    gl.bindFramebuffer(gl.FRAMEBUFFER, null)
    const flipped = new Uint8Array(raw.length)
    for (let row = 0; row < target.height; row += 1) {
      flipped.set(raw.subarray(row * stride, (row + 1) * stride),
                  (target.height - 1 - row) * stride)
    }
    return { width: target.width, height: target.height, rgba: flipped }
  }

  itemStatus(key: string): 'missing' | 'failed' | 'loading' | 'ok' {
    const item = this.items.get(key)
    if (!item) return 'missing'
    if (item.failed) return 'failed'
    if (item.motions && item.loaded >= item.total) return 'ok'
    return 'loading'
  }

  dispose(): void {
    this.dead = true
    this.canvas.removeEventListener('webglcontextlost', this.handleContextLost)
    for (const item of this.items.values()) this.release(item)
    this.items.clear()
    this.gl.deleteProgram(this.quadProgram)
    this.gl.deleteProgram(this.blitProgram)
    this.gl.deleteVertexArray(this.quadVao)
    this.gl.deleteVertexArray(this.blitVao)
  }

  private readonly handleContextLost = (event: Event): void => {
    event.preventDefault()
    this.dead = true
    this.onFatal()
  }

  private renderFrame(item: Item, frameIndex: number): void {
    const target = this.ensureTarget(item)
    const gl = this.gl
    const frames = item.motions!.frames
    const frame = frames[Math.min(Math.max(frameIndex, 0), frames.length - 1)]
    gl.bindFramebuffer(gl.FRAMEBUFFER, target.framebuffer)
    gl.viewport(0, 0, target.width, target.height)
    gl.disable(gl.BLEND)
    gl.clearColor(0, 0, 0, 0)
    gl.clear(gl.COLOR_BUFFER_BIT)
    gl.enable(gl.BLEND)
    gl.blendFuncSeparate(gl.SRC_ALPHA, gl.ONE_MINUS_SRC_ALPHA, gl.ONE,
                         gl.ONE_MINUS_SRC_ALPHA)
    gl.useProgram(this.quadProgram)
    gl.bindVertexArray(this.quadVao)
    gl.uniform2f(this.quadUniforms.uCanvas, target.width, target.height)
    for (const quad of frame.quads) this.drawQuad(item, quad)
  }

  private drawQuad(item: Item, quad: HuaziQuad): void {
    const sprite = item.motions!.sprites[quad.s]
    const layer = sprite?.layers[quad.l] ?? sprite?.layers[0]
    const texture = layer ? item.textures.get(layer.name) : undefined
    if (!layer || !texture) throw new Error(`字图没准备好：${sprite?.char ?? '?'}`)
    const gl = this.gl
    gl.uniform2f(this.quadUniforms.uCenter, quad.x + quad.w / 2,
                 quad.y + quad.h / 2)
    gl.uniform2f(this.quadUniforms.uSize, quad.w, quad.h)
    gl.uniform2f(this.quadUniforms.uSpriteSize, layer.w, layer.h)
    gl.uniform1f(this.quadUniforms.uRotate, (quad.rotate * Math.PI) / 180)
    gl.uniform1f(this.quadUniforms.uAlpha, quad.alpha)
    gl.activeTexture(gl.TEXTURE0)
    gl.bindTexture(gl.TEXTURE_2D, texture)
    gl.uniform1i(this.quadUniforms.uSprite, 0)
    gl.drawArrays(gl.TRIANGLES, 0, 6)
  }

  private blit(item: Item): void {
    const gl = this.gl
    const target = item.target!
    const sx = VIEW_WIDTH / Math.max(item.huazi.w, 1)
    const sy = VIEW_HEIGHT / Math.max(item.huazi.h, 1)
    gl.bindFramebuffer(gl.FRAMEBUFFER, null)
    gl.viewport(0, 0, VIEW_WIDTH, VIEW_HEIGHT)
    gl.enable(gl.BLEND)
    gl.blendFunc(gl.ONE, gl.ONE_MINUS_SRC_ALPHA)
    gl.useProgram(this.blitProgram)
    gl.bindVertexArray(this.blitVao)
    gl.activeTexture(gl.TEXTURE0)
    gl.bindTexture(gl.TEXTURE_2D, target.texture)
    gl.uniform1i(this.blitUniforms.uFrame, 0)
    gl.uniform2f(this.blitUniforms.uView, VIEW_WIDTH, VIEW_HEIGHT)
    const x0 = item.gl.left * sx
    const y0 = item.gl.top * sy
    gl.uniform4f(this.blitUniforms.uRect, x0, y0,
                 x0 + target.width * sx, y0 + target.height * sy)
    gl.drawArrays(gl.TRIANGLES, 0, 6)
  }

  private ensureTarget(item: Item): RenderTarget {
    const target = item.target
    if (target && target.width === item.gl.canvas[0]
        && target.height === item.gl.canvas[1]) return target
    if (target) deleteTarget(this.gl, target)
    const created = createTarget(this.gl, item.gl.canvas[0], item.gl.canvas[1], false)
    this.gl.bindTexture(this.gl.TEXTURE_2D, created.texture)
    this.gl.texParameteri(this.gl.TEXTURE_2D, this.gl.TEXTURE_MIN_FILTER, this.gl.LINEAR)
    this.gl.texParameteri(this.gl.TEXTURE_2D, this.gl.TEXTURE_MAG_FILTER, this.gl.LINEAR)
    item.target = created
    return created
  }

  private loadMotions(item: Item): void {
    if (item.motions || item.loading || item.failed) return
    item.loading = true
    fetch(item.gl.motions_url)
      .then((response) => {
        if (!response.ok) throw new Error(`HTTP ${response.status}`)
        return response.json() as Promise<Motions>
      })
      .then((motions) => {
        const count = Array.isArray(motions.frames) ? motions.frames.length : -1
        if (count !== item.gl.frame_count) throw new Error('motions 帧数对不上')
        item.motions = motions
        item.total = motions.sprites.reduce((sum, sprite) => sum + sprite.layers.length, 0)
        this.loadSprites(item)
        this.onReady()
      })
      .catch(() => this.fail(item))
  }

  private loadSprites(item: Item): void {
    if (item.failed || !item.motions) return
    for (const sprite of item.motions.sprites) {
      for (const layer of sprite.layers) {
        if (item.images.has(layer.name)) continue
        const image = new Image()
        image.decoding = 'async'
        image.addEventListener('load', () => this.addSprite(item, layer, image),
                              { once: true })
        image.addEventListener('error', () => this.fail(item), { once: true })
        image.src = `/api/subtitles/huazi/char/${encodeURIComponent(layer.name)}`
        item.images.set(layer.name, image)
      }
    }
  }

  private addSprite(item: Item, layer: SpriteLayer, image: HTMLImageElement): void {
    if (item.failed) return
    if (image.naturalWidth !== layer.w || image.naturalHeight !== layer.h) {
      this.fail(item)   // 文件尺寸和 motions 对不上 = 缓存漂了，回退 2D
      return
    }
    try {
      item.textures.set(layer.name, this.uploadTexture(image))
      item.loaded += 1
      this.onReady()
    } catch (error) {
      this.fail(item)
      console.warn('[gpuHuazi] 字图上传失败：', error)
    }
  }

  private uploadTexture(image: HTMLImageElement): WebGLTexture {
    const gl = this.gl
    const texture = gl.createTexture()
    if (!texture) throw new Error('创建字图纹理失败')
    gl.bindTexture(gl.TEXTURE_2D, texture)
    gl.texParameteri(gl.TEXTURE_2D, gl.TEXTURE_MIN_FILTER, gl.NEAREST)
    gl.texParameteri(gl.TEXTURE_2D, gl.TEXTURE_MAG_FILTER, gl.NEAREST)
    gl.texParameteri(gl.TEXTURE_2D, gl.TEXTURE_WRAP_S, gl.CLAMP_TO_EDGE)
    gl.texParameteri(gl.TEXTURE_2D, gl.TEXTURE_WRAP_T, gl.CLAMP_TO_EDGE)
    gl.texImage2D(gl.TEXTURE_2D, 0, gl.RGBA, gl.RGBA, gl.UNSIGNED_BYTE, image)
    return texture
  }

  private fail(item: Item): void {
    item.failed = true
    item.motions = null
    for (const texture of item.textures.values()) this.gl.deleteTexture(texture)
    item.textures.clear()
    item.images.clear()
  }

  private release(item: Item): void {
    if (item.target) deleteTarget(this.gl, item.target)
    for (const texture of item.textures.values()) this.gl.deleteTexture(texture)
    this.items.delete(item.key)
  }
}

function emptyItem(huazi: PreviewHuazi): Item {
  return { key: huazi.gl!.key, huazi, gl: huazi.gl!, motions: null, loading: false,
           failed: false, images: new Map(), textures: new Map(), loaded: 0,
           total: 0, target: null }
}

function createProgram(gl: WebGL2RenderingContext, vertex: string,
                       fragment: string): WebGLProgram {
  const program = gl.createProgram()
  if (!program) throw new Error('创建 program 失败')
  const compile = (kind: number, source: string): void => {
    const shader = gl.createShader(kind)
    if (!shader) throw new Error('创建 shader 失败')
    gl.shaderSource(shader, source)
    gl.compileShader(shader)
    if (!gl.getShaderParameter(shader, gl.COMPILE_STATUS)) {
      throw new Error(`shader 编译失败：${gl.getShaderInfoLog(shader) ?? ''}`)
    }
    gl.attachShader(program, shader)
  }
  compile(gl.VERTEX_SHADER, vertex)
  compile(gl.FRAGMENT_SHADER, fragment)
  gl.linkProgram(program)
  if (!gl.getProgramParameter(program, gl.LINK_STATUS)) {
    throw new Error(`program 链接失败：${gl.getProgramInfoLog(program) ?? ''}`)
  }
  return program
}

function createCornerVao(gl: WebGL2RenderingContext): WebGLVertexArrayObject {
  const vao = gl.createVertexArray()
  if (!vao) throw new Error('创建 VAO 失败')
  gl.bindVertexArray(vao)
  const buffer = gl.createBuffer()
  gl.bindBuffer(gl.ARRAY_BUFFER, buffer)
  gl.bufferData(gl.ARRAY_BUFFER, CORNERS, gl.STATIC_DRAW)
  gl.enableVertexAttribArray(0)
  gl.vertexAttribPointer(0, 2, gl.FLOAT, false, 0, 0)
  gl.bindVertexArray(null)
  return vao
}

function uniformsOf(gl: WebGL2RenderingContext, program: WebGLProgram,
                    names: string[]): Record<string, WebGLUniformLocation> {
  const result: Record<string, WebGLUniformLocation> = {}
  for (const name of names) {
    const location = gl.getUniformLocation(program, name)
    if (!location) throw new Error(`program 缺少 uniform：${name}`)
    result[name] = location
  }
  return result
}
