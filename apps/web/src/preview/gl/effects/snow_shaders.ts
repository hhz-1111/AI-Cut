/**
 * snow 材质的 GLSL 源码。**只放 shader**，pass 编排在 `snow.ts`。
 *
 * 每段注释都写清对应 CPU `apps/server/infra/render/snow_effect.py` 的哪一步 ——
 * 改公式时两边一起对，别只改一边。
 */

/** 高斯 taps 上限：snow 实际最多 8 个位移（模糊强度 14 时），留一倍余量。 */
export const MAX_TAPS = 16;

/** 辉光层数：CPU `glow_pyramid` 固定 7 级，shader 里采样器个数必须写死。 */
export const GLOW_LEVELS = 7;

/**
 * 单轴位移高斯：CPU `effect_math.gaussian_axis` 的逐 tap 加权和（夹边）。
 *
 * · `uSeparation=1`：采样前先做 CPU `rgb_separation`（红取右移、蓝取左移、绿不动、
 *   alpha 取三者最大）。分离是点运算，和线性滤波可交换，所以折进每个 tap 和先分离再
 *   模糊等价，省掉一张全尺寸中间图。
 * · 辉光在 gamma 域做：CPU `_blur_gamma` 是 pow(gamma) → 模糊 → pow(1/gamma)，
 *   两个 pow 用 uniform 控制；文字水平模糊两遍都是 1.0，走直通且不裁剪。
 */
export const BLUR_FS = `#version 300 es
precision highp float;
uniform sampler2D uSource;
uniform ivec2 uSize;
uniform int uAxis;            // 0 = 沿 x；1 = 沿 y（辉光第二遍）
uniform float uCenter;
uniform int uTapCount;
uniform int uShift[${MAX_TAPS}];
uniform float uWeight[${MAX_TAPS}];
uniform float uPowIn;
uniform float uPowOut;
uniform int uSeparation;
uniform int uShiftRed;
uniform int uShiftBlue;
out vec4 outColor;

vec4 premul(ivec2 p) {
  vec4 c = texelFetch(uSource, clamp(p, ivec2(0), uSize - 1), 0);
  return vec4(c.rgb * c.a, c.a);
}

vec4 tapSample(ivec2 p) {
  vec4 sampled;
  if (uSeparation == 0) {
    sampled = texelFetch(uSource, clamp(p, ivec2(0), uSize - 1), 0);
  } else {
    vec4 center = premul(p);
    vec4 red = premul(p - ivec2(uShiftRed, 0));
    vec4 blue = premul(p - ivec2(uShiftBlue, 0));
    sampled = vec4(red.r, center.g, blue.b, max(center.a, max(red.a, blue.a)));
  }
  return uPowIn == 1.0 ? sampled : pow(clamp(sampled, 1e-6, 1.0), vec4(uPowIn));
}

void main() {
  ivec2 p = ivec2(floor(gl_FragCoord.xy));
  vec4 acc = tapSample(p) * uCenter;
  for (int i = 0; i < uTapCount; i++) {
    ivec2 offset = uAxis == 0 ? ivec2(uShift[i], 0) : ivec2(0, uShift[i]);
    acc += tapSample(p + offset) * uWeight[i];
    acc += tapSample(p - offset) * uWeight[i];
  }
  outColor = uPowOut == 1.0 ? acc : pow(clamp(acc, 0.0, 1.0), vec4(uPowOut));
}`;

/**
 * 40% 降采样：CPU `effect_math.resize` 用 `cv2.INTER_AREA`（面积平均）。线性采样对
 * 不上（实测 4.6/255），所以逐源像素算覆盖面积——和 `gpu_snow._area_block` 同法。
 */
export const DOWNSAMPLE_FS = `#version 300 es
precision highp float;
uniform sampler2D uSource;
uniform ivec2 uSourceSize;
uniform vec2 uScale;          // 输出尺寸 / 输入尺寸
out vec4 outColor;

void main() {
  vec2 center = (floor(gl_FragCoord.xy) + 0.5) / uScale;
  vec2 lo = center - 0.5 / uScale;
  vec2 hi = center + 0.5 / uScale;
  vec4 acc = vec4(0.0);
  float area = 0.0;
  for (int y = int(floor(lo.y)); y < int(ceil(hi.y)); y++) {
    float wy = min(hi.y, float(y + 1)) - max(lo.y, float(y));
    for (int x = int(floor(lo.x)); x < int(ceil(hi.x)); x++) {
      float wx = min(hi.x, float(x + 1)) - max(lo.x, float(x));
      float weight = wx * wy;
      acc += texelFetch(uSource, clamp(ivec2(x, y), ivec2(0), uSourceSize - 1), 0) * weight;
      area += weight;
    }
  }
  outColor = acc / max(area, 1e-6);
}`;

/**
 * 合成：CPU `blend` —— 7 级辉光各乘 factor 后屏合，outer/inner 两层，inner 再乘扫光
 * 椭圆遮罩，最后和模糊文字屏合（1-(1-glow)*(1-text)）。
 *
 * 辉光层是 40% RT，放回 ROI 的采样**必须按面积加权**：CPU 用
 * cv2.resize(..., INTER_AREA) 放大，实测每个输出像素取源区间
 * [p*in/out, (p+1)*in/out) 的覆盖加权（不是最近邻！）。
 * 别被 144→360 / 216→542 那两对尺寸骗了：它们下面积插值和最近邻碰巧近似；
 * 换成 80→202 这类非整数倍就暴露了——最近邻会让辉光尾部系统性低 ~1/255，
 * alpha>8 门限上 IoU 掉 0.02（Phase 2 实测）。
 */
export const BLEND_FS = `#version 300 es
precision highp float;
uniform sampler2D uText;
uniform sampler2D uLevels[${GLOW_LEVELS}];
uniform ivec2 uLevelSize;
uniform ivec2 uRoiSize;
uniform vec4 uBox;            // x0, y0, 框宽, 框高（ROI 局部）
uniform float uSweepOffset;
uniform float uSweepScale;
uniform float uOuterFactor;
uniform vec3 uOuterTint;
uniform float uInnerFactor;
uniform vec3 uInnerTint;
out vec4 outColor;

vec4 levelTexel(int index, ivec2 q) {
  if (index == 0) return texelFetch(uLevels[0], q, 0);
  if (index == 1) return texelFetch(uLevels[1], q, 0);
  if (index == 2) return texelFetch(uLevels[2], q, 0);
  if (index == 3) return texelFetch(uLevels[3], q, 0);
  if (index == 4) return texelFetch(uLevels[4], q, 0);
  if (index == 5) return texelFetch(uLevels[5], q, 0);
  return texelFetch(uLevels[6], q, 0);
}

/** 对应 CPU cv2.INTER_AREA 放大：逐输出像素算源区间覆盖面积加权（逐字节等价）。 */
vec4 fetchLevel(int index, ivec2 p) {
  vec2 scale = vec2(uLevelSize) / vec2(uRoiSize);
  vec2 lo = vec2(p) * scale;
  vec2 hi = vec2(p + 1) * scale;
  vec4 acc = vec4(0.0);
  float area = 0.0;
  for (int y = int(floor(lo.y)); y < int(ceil(hi.y)); y++) {
    float wy = min(hi.y, float(y + 1)) - max(lo.y, float(y));
    for (int x = int(floor(lo.x)); x < int(ceil(hi.x)); x++) {
      float wx = min(hi.x, float(x + 1)) - max(lo.x, float(x));
      ivec2 q = clamp(ivec2(x, y), ivec2(0), uLevelSize - 1);
      acc += levelTexel(index, q) * (wx * wy);
      area += wx * wy;
    }
  }
  return acc / max(area, 1e-6);
}

vec4 screenStack(vec4 c0, vec4 c1, vec4 c2, vec4 c3, vec4 c4, vec4 c5, vec4 c6,
                 float factor) {
  vec4 product = vec4(1.0);
  product *= vec4(1.0) - clamp(c0 * factor, 0.0, 1.0);
  product *= vec4(1.0) - clamp(c1 * factor, 0.0, 1.0);
  product *= vec4(1.0) - clamp(c2 * factor, 0.0, 1.0);
  product *= vec4(1.0) - clamp(c3 * factor, 0.0, 1.0);
  product *= vec4(1.0) - clamp(c4 * factor, 0.0, 1.0);
  product *= vec4(1.0) - clamp(c5 * factor, 0.0, 1.0);
  product *= vec4(1.0) - clamp(c6 * factor, 0.0, 1.0);
  return vec4(1.0) - product;
}

void main() {
  ivec2 p = ivec2(floor(gl_FragCoord.xy));
  vec4 c0 = fetchLevel(0, p);
  vec4 c1 = fetchLevel(1, p);
  vec4 c2 = fetchLevel(2, p);
  vec4 c3 = fetchLevel(3, p);
  vec4 c4 = fetchLevel(4, p);
  vec4 c5 = fetchLevel(5, p);
  vec4 c6 = fetchLevel(6, p);
  // CPU _glow_color：整张 stack 乘 max(factor,1) 后裁剪，再只给 RGB 乘 tint。
  vec4 outer = clamp(screenStack(c0, c1, c2, c3, c4, c5, c6, uOuterFactor)
                     * max(uOuterFactor, 1.0), 0.0, 1.0);
  outer.rgb *= uOuterTint;
  vec4 inner = clamp(screenStack(c0, c1, c2, c3, c4, c5, c6, uInnerFactor)
                     * max(uInnerFactor, 1.0), 0.0, 1.0);
  inner.rgb *= uInnerTint;
  // CPU sweep_mask：用整像素索引算 u/v，椭圆距离再 smoothstep(1, 0)。
  float u = (float(p.x) - uBox.x) / uBox.z;
  float v = (float(p.y) - uBox.y) / uBox.w;
  vec2 delta = vec2((u - uSweepOffset) * (uBox.z / uBox.w), v - 0.5);
  float mask = smoothstep(1.0, 0.0, length(delta) * uSweepScale);
  vec4 glow = clamp(outer + inner * mask, 0.0, 1.0);
  vec4 text = texelFetch(uText, p, 0);
  outColor = vec4(1.0) - (vec4(1.0) - glow) * (vec4(1.0) - text);
}`;

/**
 * 输出：把 ROI 材质放回整画布（ROI 外是 0，和 CPU `canvas[roi] = material` 一致），
 * 并做 `to_straight` 预乘 → 直通 alpha。目标写成 RGBA8，读回来就是出片口径。
 */
export const OUTPUT_FS = `#version 300 es
precision highp float;
uniform sampler2D uMaterial;
uniform ivec2 uRoiSize;
uniform ivec2 uRoiOffset;
out vec4 outColor;

void main() {
  ivec2 p = ivec2(floor(gl_FragCoord.xy)) - uRoiOffset;
  if (p.x < 0 || p.y < 0 || p.x >= uRoiSize.x || p.y >= uRoiSize.y) {
    outColor = vec4(0.0);
    return;
  }
  vec4 material = texelFetch(uMaterial, p, 0);   // 预乘
  vec3 rgb = material.a > 1e-4 ? material.rgb / material.a : material.rgb;
  outColor = vec4(clamp(rgb, 0.0, 1.0), material.a);
}`;
