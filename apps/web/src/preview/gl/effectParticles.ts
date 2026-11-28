/**
 * snow 雪花粒子层的 GL 合成（Phase 2.5）。
 *
 * 粒子本身**不搬 GPU**：CPU 子进程已经用出片同一次 `snow_sprites(preset, assets, box,
 * canvas, progress)` 调用把每帧粒子栅格成整画布直通 alpha PNG。这里只做两件事：
 *   1. 预载粒子帧纹理（缺图/尺寸不符 = 该行回退 2D，不能悄悄少一层）；
 *   2. 在材质之后做一次 `to_straight(over(材质, 粒子))` 同代数的复合（预乘空间 over，
 *      再除回直通），顺序和出片 `render_snow` 最后一步完全一致。
 *
 * 为什么单独一个文件：`effectGlRenderer.ts` 已经接近 400 行硬线，粒子加载 + 复合 pass
 * 是一块独立职责，拆出来和 Phase 1 的 `snow_shaders.ts` / Phase 3 的 `huaziGlShaders.ts`
 * 是同一个理由。
 */

import { beginPass, createFullscreenVao, createProgram, createTarget, deleteTarget,
         drawFullscreen } from './shader'
import type { RenderTarget } from './shader'
import type { PreviewEffectGl } from '../../api/typesEffect'

/** 材质（直通）+ 粒子（直通）→ 直通 alpha：和 CPU `to_straight(over(canvas, sprite))` 同代数。 */
const COMPOSITE_FS = `#version 300 es
precision highp float;
uniform sampler2D uMaterial;
uniform sampler2D uParticles;
uniform ivec2 uSize;
out vec4 outColor;
void main() {
  ivec2 p = ivec2(floor(gl_FragCoord.xy));
  if (p.x < 0 || p.y < 0 || p.x >= uSize.x || p.y >= uSize.y) {
    outColor = vec4(0.0);
    return;
  }
  vec4 a = texelFetch(uMaterial, p, 0);   // 材质：直通 alpha
  vec4 b = texelFetch(uParticles, p, 0);  // 粒子：直通 alpha（CPU 已按预乘 over 算好）
  float aA = a.a;
  float bA = b.a;
  vec3 pm = b.rgb * bA + a.rgb * aA * (1.0 - bA);   // 预乘空间 over
  float outA = bA + aA * (1.0 - bA);
  // CPU 的 to_straight：alpha<=1e-4 时直接写预乘值（不再除），这里照做
  outColor = vec4(outA > 1e-4 ? pm / outA : pm, outA);
}`;

export class EffectParticleLayer {
  private readonly gl: WebGL2RenderingContext
  private readonly program: WebGLProgram
  private readonly vao: WebGLVertexArrayObject
  private readonly materialLocation: WebGLUniformLocation
  private readonly particleLocation: WebGLUniformLocation
  private readonly sizeLocation: WebGLUniformLocation
  private readonly url: string
  private readonly count: number
  private readonly width: number
  private readonly height: number
  private readonly onReady: () => void
  private readonly onFail: () => void
  private target: RenderTarget | null = null
  private readonly textures = new Map<number, WebGLTexture>()
  private loaded = 0
  private failed = false

  constructor(gl: WebGL2RenderingContext, block: PreviewEffectGl,
              onReady: () => void, onFail: () => void) {
    if (!block.particle_url) throw new Error('材料没带粒子层')
    this.gl = gl
    this.url = block.particle_url
    this.count = block.frame_count
    this.width = block.canvas[0]
    this.height = block.canvas[1]
    this.onReady = onReady
    this.onFail = onFail
    this.program = createProgram(gl, COMPOSITE_FS)
    this.vao = createFullscreenVao(gl)
    this.materialLocation = uniformOf(gl, this.program, 'uMaterial')
    this.particleLocation = uniformOf(gl, this.program, 'uParticles')
    this.sizeLocation = uniformOf(gl, this.program, 'uSize')
    gl.pixelStorei(gl.UNPACK_PREMULTIPLY_ALPHA_WEBGL, false)
  }

  /** 预载全部粒子帧；尺寸必须等于材料画布，否则这一行回退 2D。 */
  prepare(): void {
    if (this.failed) return
    for (let index = 0; index < this.count; index += 1) {
      if (this.textures.has(index)) continue
      const url = this.url.replace('{index}', String(index))
      const image = new Image()
      image.decoding = 'async'
      image.addEventListener('load', () => this.addTexture(index, image), { once: true })
      image.addEventListener('error', () => this.fail(), { once: true })
      image.src = url
    }
  }

  status(): 'loading' | 'ok' | 'failed' {
    if (this.failed) return 'failed'
    return this.loaded >= this.count ? 'ok' : 'loading'
  }

  /** 材质之后合成第 index 帧的粒子；返回最终直通 alpha 纹理（上屏/读回用）。 */
  composite(material: WebGLTexture, index: number): WebGLTexture {
    const gl = this.gl
    const target = this.ensureTarget()
    gl.disable(gl.BLEND)   // 覆盖写：不能让上一帧的残留参与混合
    beginPass(gl, target, target.width, target.height)
    gl.useProgram(this.program)
    gl.activeTexture(gl.TEXTURE0)
    gl.bindTexture(gl.TEXTURE_2D, material)
    gl.uniform1i(this.materialLocation, 0)
    gl.activeTexture(gl.TEXTURE1)
    gl.bindTexture(gl.TEXTURE_2D, this.textures.get(index) ?? null)
    gl.uniform1i(this.particleLocation, 1)
    gl.uniform2i(this.sizeLocation, target.width, target.height)
    drawFullscreen(gl, this.vao)
    return target.texture
  }

  /** 验收脚本：读回合成帧（行序和材质 readFrame 一致，都是画布顶行在 row0）。 */
  read(): { width: number; height: number; rgba: Uint8Array } | null {
    const target = this.target
    if (!target) return null
    const gl = this.gl
    const rgba = new Uint8Array(target.width * target.height * 4)
    gl.bindFramebuffer(gl.FRAMEBUFFER, target.framebuffer)
    gl.readPixels(0, 0, target.width, target.height, gl.RGBA, gl.UNSIGNED_BYTE, rgba)
    gl.bindFramebuffer(gl.FRAMEBUFFER, null)
    return { width: target.width, height: target.height, rgba }
  }

  dispose(): void {
    for (const texture of this.textures.values()) this.gl.deleteTexture(texture)
    this.textures.clear()
    if (this.target) deleteTarget(this.gl, this.target)
    this.target = null
    this.gl.deleteProgram(this.program)
    this.gl.deleteVertexArray(this.vao)
  }

  private addTexture(index: number, image: HTMLImageElement): void {
    if (this.failed) return
    if (image.naturalWidth !== this.width || image.naturalHeight !== this.height) {
      this.fail()   // 尺寸对不上 = 后端换了分辨率/材料坏了，回退 2D
      return
    }
    const gl = this.gl
    const texture = gl.createTexture()
    if (!texture) {
      this.fail()
      return
    }
    gl.bindTexture(gl.TEXTURE_2D, texture)
    gl.texParameteri(gl.TEXTURE_2D, gl.TEXTURE_MIN_FILTER, gl.NEAREST)
    gl.texParameteri(gl.TEXTURE_2D, gl.TEXTURE_MAG_FILTER, gl.NEAREST)
    gl.texParameteri(gl.TEXTURE_2D, gl.TEXTURE_WRAP_S, gl.CLAMP_TO_EDGE)
    gl.texParameteri(gl.TEXTURE_2D, gl.TEXTURE_WRAP_T, gl.CLAMP_TO_EDGE)
    gl.texImage2D(gl.TEXTURE_2D, 0, gl.RGBA, gl.RGBA, gl.UNSIGNED_BYTE, image)
    this.textures.set(index, texture)
    this.loaded += 1
    this.onReady()
  }

  private fail(): void {
    this.failed = true
    this.onFail()
  }

  private ensureTarget(): RenderTarget {
    const target = this.target
    if (target && target.width === this.width && target.height === this.height) return target
    if (target) deleteTarget(this.gl, target)
    this.target = createTarget(this.gl, this.width, this.height, false)
    return this.target
  }
}

function uniformOf(gl: WebGL2RenderingContext, program: WebGLProgram,
                   name: string): WebGLUniformLocation {
  const location = gl.getUniformLocation(program, name)
  if (!location) throw new Error(`粒子复合 shader 缺少 uniform「${name}」`)
  return location
}
