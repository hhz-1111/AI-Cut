/**
 * 动画花字 GL 渲染器的 shader 源码（从 `huaziGlRenderer.ts` 拆出来：合在一起会超 400 行硬线，
 * 和 Phase 1 把 GLSL 拆进 `snow_shaders.ts` 是同一个理由）。
 *
 * 采样口径对齐 CPU `huazi_bake._transformed`：
 *   · `cv2.resize(INTER_AREA)` → 面积加权（Phase 2 已踩实的口径）；
 *   · `warpAffine` 双线性旋转 → 片元里逆仿射 + 双线性近似，像素中心按 cv2 整数坐标口径换算；
 *   · 合成用直通 alpha 的 over，和 CPU `_blend` 同公式。
 */

/** 两个三角形拼成的 quad 角点（aCorner = 0/1）。 */
export const CORNERS = new Float32Array([0, 0, 1, 0, 0, 1, 1, 0, 1, 1, 0, 1])

/** 画一个旋转/缩放后的字图四边形。 */
export const QUAD_VS = `#version 300 es
layout(location = 0) in vec2 aCorner;
uniform vec2 uCanvas;   // region 尺寸
uniform vec2 uCenter;   // 四边形中心（region 像素）
uniform vec2 uSize;     // 四边形尺寸（resize 后）
uniform float uRotate;  // 弧度
void main() {
  vec2 local = (aCorner - 0.5) * uSize;
  float c = cos(uRotate);
  float s = sin(uRotate);
  vec2 rotated = vec2(c * local.x + s * local.y, -s * local.x + c * local.y);
  vec2 pos = uCenter + rotated;
  gl_Position = vec4(pos.x / uCanvas.x * 2.0 - 1.0,
                     1.0 - pos.y / uCanvas.y * 2.0, 0.0, 1.0);
}`;

export const QUAD_FS = `#version 300 es
precision highp float;
uniform sampler2D uSprite;
uniform vec2 uCanvas;
uniform vec2 uCenter;
uniform vec2 uSize;
uniform vec2 uSpriteSize;
uniform float uRotate;
uniform float uAlpha;
out vec4 outColor;

/** resize 后第 k 个像素 = 源图 [k*scale, (k+1)*scale) 区间的覆盖面积平均（INTER_AREA）。 */
vec4 resizedPixel(ivec2 k) {
  if (k.x < 0 || k.y < 0 || k.x >= int(uSize.x) || k.y >= int(uSize.y)) {
    return vec4(0.0);   // cv2 warpAffine 的 BORDER_CONSTANT（透明）
  }
  vec2 scale = uSpriteSize / uSize;
  vec2 lo = vec2(k) * scale;
  vec2 hi = lo + scale;
  ivec2 high = ivec2(uSpriteSize) - 1;
  vec4 acc = vec4(0.0);
  float area = 0.0;
  for (int y = int(floor(lo.y)); y < int(ceil(hi.y)); y++) {
    float wy = min(hi.y, float(y + 1)) - max(lo.y, float(y));
    for (int x = int(floor(lo.x)); x < int(ceil(hi.x)); x++) {
      float wx = min(hi.x, float(x + 1)) - max(lo.x, float(x));
      acc += texelFetch(uSprite, clamp(ivec2(x, y), ivec2(0), high), 0) * (wx * wy);
      area += wx * wy;
    }
  }
  return area > 0.000001 ? acc / area : vec4(0.0);
}

void main() {
  float c = cos(uRotate);
  float s = sin(uRotate);
  // 片段中心换回 cv2 的像素坐标口径：region 像素中心 = 下标 + 0.5，cv2 下标 = 整数
  vec2 region = vec2(gl_FragCoord.x, uCanvas.y - gl_FragCoord.y);
  vec2 rel = region - uCenter - 0.5;
  vec2 source = vec2(c * rel.x - s * rel.y, s * rel.x + c * rel.y);
  vec2 uv = uSize * 0.5 + source;
  ivec2 base = ivec2(floor(uv));
  vec2 fraction = uv - vec2(base);
  vec4 color = mix(
    mix(resizedPixel(base), resizedPixel(base + ivec2(1, 0)), fraction.x),
    mix(resizedPixel(base + ivec2(0, 1)), resizedPixel(base + ivec2(1, 1)), fraction.x),
    fraction.y);
  outColor = vec4(color.rgb, color.a * uAlpha);
}`;

/** 把 region FBO 按 2D `drawAnimFrame` 的位置贴回视图（翻 Y、线性放大、预乘输出）。 */
export const BLIT_VS = `#version 300 es
layout(location = 0) in vec2 aCorner;
uniform vec4 uRect;
uniform vec2 uView;
out vec2 vUv;
void main() {
  vUv = aCorner;
  vec2 pos = vec2(mix(uRect.x, uRect.z, aCorner.x), mix(uRect.y, uRect.w, aCorner.y));
  gl_Position = vec4(pos.x / uView.x * 2.0 - 1.0, 1.0 - pos.y / uView.y * 2.0, 0.0, 1.0);
}`;

export const BLIT_FS = `#version 300 es
precision highp float;
uniform sampler2D uFrame;
in vec2 vUv;
out vec4 outColor;
void main() {
  vec4 color = texture(uFrame, vec2(vUv.x, 1.0 - vUv.y));   // FBO 底行=帧顶行
  outColor = vec4(color.rgb * color.a, color.a);
}`;
