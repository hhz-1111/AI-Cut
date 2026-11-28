/**
 * WebGL2 小工具：编译 program、全屏三角形、纹理/渲染目标。这里不放任何 snow 业务，
 * 业务在 `effects/snow.ts` —— 这个文件的唯一理由是"把 GL 样板收在一处"。
 */

/** 全屏三角形：三个顶点盖满 viewport，比两个三角形的 quad 少一个顶点、没有对角线接缝。 */
const FULLSCREEN_TRIANGLE = new Float32Array([-1, -1, 3, -1, -1, 3]);

const VERTEX_SHADER = `#version 300 es
layout(location = 0) in vec2 aPos;
void main() {
  gl_Position = vec4(aPos, 0.0, 1.0);
}`;

export type RenderTarget = {
  texture: WebGLTexture;
  framebuffer: WebGLFramebuffer;
  width: number;
  height: number;
};

/** 编译并链接一个 program；编译/链接失败直接抛错（由调用方决定是否回退）。 */
export function createProgram(
  gl: WebGL2RenderingContext,
  fragmentSource: string,
): WebGLProgram {
  const program = gl.createProgram();
  if (!program) throw new Error("WebGL2 创建 program 失败");
  gl.attachShader(program, compileShader(gl, gl.VERTEX_SHADER, VERTEX_SHADER));
  gl.attachShader(program, compileShader(gl, gl.FRAGMENT_SHADER, fragmentSource));
  gl.linkProgram(program);
  if (!gl.getProgramParameter(program, gl.LINK_STATUS)) {
    throw new Error(`WebGL2 program 链接失败：${gl.getProgramInfoLog(program) ?? ""}`);
  }
  return program;
}

function compileShader(gl: WebGL2RenderingContext, kind: number, source: string): WebGLShader {
  const shader = gl.createShader(kind);
  if (!shader) throw new Error("WebGL2 创建 shader 失败");
  gl.shaderSource(shader, source);
  gl.compileShader(shader);
  if (!gl.getShaderParameter(shader, gl.COMPILE_STATUS)) {
    throw new Error(`WebGL2 shader 编译失败：${gl.getShaderInfoLog(shader) ?? ""}`);
  }
  return shader;
}

/** 全屏三角形 VAO；program 里固定用 `layout(location = 0) in vec2 aPos`。 */
export function createFullscreenVao(gl: WebGL2RenderingContext): WebGLVertexArrayObject {
  const vao = gl.createVertexArray();
  if (!vao) throw new Error("WebGL2 创建 VAO 失败");
  gl.bindVertexArray(vao);
  const buffer = gl.createBuffer();
  gl.bindBuffer(gl.ARRAY_BUFFER, buffer);
  gl.bufferData(gl.ARRAY_BUFFER, FULLSCREEN_TRIANGLE, gl.STATIC_DRAW);
  gl.enableVertexAttribArray(0);
  gl.vertexAttribPointer(0, 2, gl.FLOAT, false, 0, 0);
  gl.bindVertexArray(null);
  return vao;
}

/**
 * 上传一张 RGBA8 纹理（采样用 NEAREST）。
 * 为什么 NEAREST：CPU 的高斯/重采样都是按整像素位移算的，线性采样会和它差半个纹素。
 */
export function createRgbaTexture(
  gl: WebGL2RenderingContext,
  width: number,
  height: number,
  data: Uint8Array | null,
): WebGLTexture {
  const texture = gl.createTexture();
  if (!texture) throw new Error("WebGL2 创建纹理失败");
  gl.bindTexture(gl.TEXTURE_2D, texture);
  gl.texParameteri(gl.TEXTURE_2D, gl.TEXTURE_MIN_FILTER, gl.NEAREST);
  gl.texParameteri(gl.TEXTURE_2D, gl.TEXTURE_MAG_FILTER, gl.NEAREST);
  gl.texParameteri(gl.TEXTURE_2D, gl.TEXTURE_WRAP_S, gl.CLAMP_TO_EDGE);
  gl.texParameteri(gl.TEXTURE_2D, gl.TEXTURE_WRAP_T, gl.CLAMP_TO_EDGE);
  gl.texImage2D(gl.TEXTURE_2D, 0, gl.RGBA8, width, height, 0, gl.RGBA, gl.UNSIGNED_BYTE, data);
  return texture;
}

/** 覆盖一张已存在纹理（改参数/换帧时不重建纹理对象，Phase 2 要反复用）。 */
export function uploadRgba(
  gl: WebGL2RenderingContext,
  texture: WebGLTexture,
  width: number,
  height: number,
  data: Uint8Array,
): void {
  gl.bindTexture(gl.TEXTURE_2D, texture);
  gl.texSubImage2D(gl.TEXTURE_2D, 0, 0, 0, width, height, gl.RGBA, gl.UNSIGNED_BYTE, data);
}

/**
 * 建一个可渲染目标。`float` 用 RGBA16F 保住中间 pass 精度（8bit 逐 pass 量化会吃掉 3/255
 * 的验收预算）；没有 `EXT_color_buffer_float` 时调用方传 false 退回 RGBA8。
 */
export function createTarget(
  gl: WebGL2RenderingContext,
  width: number,
  height: number,
  float: boolean,
): RenderTarget {
  const texture = createRgbaTexture(gl, width, height, null);
  const framebuffer = gl.createFramebuffer();
  if (!framebuffer) throw new Error("WebGL2 创建 FBO 失败");
  gl.bindFramebuffer(gl.FRAMEBUFFER, framebuffer);
  if (float) {
    gl.bindTexture(gl.TEXTURE_2D, texture);
    gl.texImage2D(gl.TEXTURE_2D, 0, gl.RGBA16F, width, height, 0, gl.RGBA, gl.HALF_FLOAT, null);
  }
  gl.framebufferTexture2D(gl.FRAMEBUFFER, gl.COLOR_ATTACHMENT0, gl.TEXTURE_2D, texture, 0);
  const status = gl.checkFramebufferStatus(gl.FRAMEBUFFER);
  if (status !== gl.FRAMEBUFFER_COMPLETE) {
    throw new Error(`WebGL2 FBO 不完整（0x${status.toString(16)}）：${width}x${height} float=${float}`);
  }
  gl.bindFramebuffer(gl.FRAMEBUFFER, null);
  return { texture, framebuffer, width, height };
}

export function deleteTarget(gl: WebGL2RenderingContext, target: RenderTarget): void {
  gl.deleteFramebuffer(target.framebuffer);
  gl.deleteTexture(target.texture);
}

/** 绑定渲染目标并设 viewport（GL 的 viewport 不会跟着 FBO 走，必须每次设）。 */
export function beginPass(gl: WebGL2RenderingContext, target: RenderTarget | null,
                          width: number, height: number): void {
  gl.bindFramebuffer(gl.FRAMEBUFFER, target ? target.framebuffer : null);
  gl.viewport(0, 0, width, height);
}

/** 画全屏三角形。调用方负责先 useProgram / 绑纹理 / 设 uniform。 */
export function drawFullscreen(gl: WebGL2RenderingContext,
                               vao: WebGLVertexArrayObject): void {
  gl.bindVertexArray(vao);
  gl.drawArrays(gl.TRIANGLES, 0, 3);
}
