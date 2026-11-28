/**
 * 调试页的「滑块状态 → snow 每帧标量（`SnowParams`）」。
 *
 * progress 的标量**不在 TS 里从曲线算**：`PROGRESS_TRACK` 是生产代码采的 21 点表，
 * 这里只做线性插值。曲线求值搬 TS 是 Phase 2 的事（§6.4：搬之前要有 golden）。
 * 其余滑块是在这些生产标量上做缩放：半径缩 taps 位移、intensity 缩辉光强度、
 * sweep 加偏移、tint 转色相。
 *
 * 采样表生成命令（一次性，跑在仓库根目录；改曲线采样就重跑它再贴回来）：
 *   .venv/Scripts/python.exe -c "import sys;sys.path.insert(0,'apps');from server.api import create_app;from server.infra.render import snow_effect as se;app=create_app();p=app.state.effect_catalog.get('snow');print([[se._strength(p,x/20),se._glow_intensity(p,'outer',x/20),se._glow_intensity(p,'inner',x/20),se.curve(p,p.params['text']['sweep']['curve'],x/20)] for x in range(21)])"
 */

import type { SnowBlur, SnowParams, SnowTap } from "./effects/snow";
import type { DebugState } from "./debugPreviewPanel";

export const CANVAS_WIDTH = 540;
export const CANVAS_HEIGHT = 960;
export const TEXT = "冰雪测试";
export const FONT_PX = 68;
export const TEXT_CENTER_Y = 0.66;

/** snow 预设里不随 progress 变的常量（config/text_effects.json 的 snow.text）。 */
const BLUR_STEPS = 2;
const BLUR_REF_WIDTH = 1280;
const GLOW_GAMMA = 2.4;
const GLOW_RT_SCALE = 0.4;
const SWEEP_SCALE_START = 1.6;
const NORM_SIGMA = 4;
const BASE_INNER_TINT: readonly [number, number, number] = [0.768627, 0.894118, 1];
const GLOW_LEVEL_SPECS = [[2, 2], [2, 4], [4, 4], [8, 4], [16, 4], [32, 4], [64, 4]] as const;

/**
 * progress → 每帧标量，21 个点（progress = 下标 / 20），每条是
 * [模糊 strength, outer 辉光 intensity, inner 辉光 intensity, 扫光 offset]。
 * 生成命令见文件头注释。
 */
const PROGRESS_TRACK: readonly (readonly [number, number, number, number])[] = [
  [14, 0.07, 0.14, 0.05],
  [14, 0.07, 0.14, 0.062541],
  [14, 0.07, 0.14, 0.09515],
  [14, 0.07, 0.14, 0.141616],
  [14, 0.07, 0.167916, 0.199035],
  [14, 0.066541, 0.227503, 0.265592],
  [14, 0.059021, 0.287019, 0.337432],
  [14, 0.051201, 0.346478, 0.414838],
  [11.196896, 0.043424, 0.326737, 0.495816],
  [8.028143, 0.035876, 0.301872, 0.578741],
  [5.077049, 0.028613, 0.277081, 0.658643],
  [2.557594, 0.021886, 0.25237, 0.71673],
  [0.724627, 0.015729, 0.227484, 0.763437],
  [0, 0.010207, 0.202729, 0.810353],
  [0, 0.005648, 0.177935, 0.854429],
  [0, 0.002216, 0.136424, 0.893254],
  [0, 0.000254, 0.092731, 0.924764],
  [0, 0, 0.048913, 0.945377],
  [0, 0, 0.005152, 0.951219],
  [0, 0, 0, 0.963309],
  [0, 0, 0, 1.01],
];

/** 默认态 / 截图用的「改过参数」态（`?state=changed`）。 */
export const DEFAULT_STATE: DebugState = {
  progress: 0.2, glowRadius: 1, glowIntensity: 1, sweepOffset: 0, tintHue: 0,
};
export const CHANGED_STATE: DebugState = {
  progress: 0.55, glowRadius: 1.6, glowIntensity: 1.7, sweepOffset: 0.3, tintHue: 60,
};

export function buildParams(
  state: DebugState,
  box: readonly [number, number, number, number],
): SnowParams {
  const track = sampleTrack(state.progress);
  return {
    canvas: [CANVAS_WIDTH, CANVAS_HEIGHT],
    roi: [0, 0, CANVAS_WIDTH, CANVAS_HEIGHT],
    box,
    rgbSeparation: { shiftRed: 0, shiftBlue: 0 },
    blur: blurFromStrength(track[0]),
    glow: {
      gamma: GLOW_GAMMA,
      rtScale: GLOW_RT_SCALE,
      levels: glowLevels(state.glowRadius),
      outer: { factor: glowFactor(track[1] * state.glowIntensity), tint: [1, 1, 1] },
      inner: {
        factor: glowFactor(track[2] * state.glowIntensity),
        tint: hueRotate(BASE_INNER_TINT, state.tintHue),
      },
    },
    sweep: { offset: track[3] + state.sweepOffset, scaleStart: SWEEP_SCALE_START },
  };
}

function sampleTrack(progress: number): readonly [number, number, number, number] {
  const clamped = Math.min(Math.max(progress, 0), 1);
  const scaled = clamped * (PROGRESS_TRACK.length - 1);
  const low = Math.floor(scaled);
  const high = Math.min(low + 1, PROGRESS_TRACK.length - 1);
  const fraction = scaled - low;
  const left = PROGRESS_TRACK[low];
  const right = PROGRESS_TRACK[high];
  return [mix(left[0], right[0], fraction), mix(left[1], right[1], fraction),
          mix(left[2], right[2], fraction), mix(left[3], right[3], fraction)];
}

function blurFromStrength(strength: number): SnowBlur {
  const count = Math.floor(Math.max(strength, 0));
  const weights: number[] = [];
  for (let index = 1; index <= count; index += 1) {
    weights.push(normPdf(index / strength * 13));
  }
  return gaussianTaps(weights, BLUR_STEPS * CANVAS_WIDTH / BLUR_REF_WIDTH);
}

function glowLevels(radiusScale: number): readonly SnowBlur[] {
  return GLOW_LEVEL_SPECS.map(([downSample, samples]) => {
    const weights: number[] = [];
    for (let position = 1; position <= samples; position += 1) {
      weights.push(normPdf(position / samples * 16));
    }
    return gaussianTaps(weights, downSample * GLOW_RT_SCALE * radiusScale);
  });
}

/** 折成 (center, taps)：和 `scripts/bench/gl_fixtures.py::_taps` 同一公式（权重按总和归一）。 */
function gaussianTaps(weights: readonly number[], stepPx: number): SnowBlur {
  const total = normPdf(0) + 2 * weights.reduce((sum, weight) => sum + weight, 0);
  const merged = new Map<number, number>();
  weights.forEach((weight, index) => {
    const shift = roundShift((index + 1) * stepPx);
    if (shift > 0) merged.set(shift, (merged.get(shift) ?? 0) + weight / total);
  });
  const taps = [...merged.entries()].sort((left, right) => left[0] - right[0]) as SnowTap[];
  return { center: normPdf(0) / total, taps };
}

function normPdf(value: number): number {
  return Math.exp(-0.5 * (value / NORM_SIGMA) ** 2);
}

/** Python `round` 是 half-to-even；§6.4 提醒过和 Math.round 在 .5 上差 1。 */
function roundShift(value: number): number {
  const floor = Math.floor(value);
  return Math.abs(value - floor - 0.5) < 1e-9
    ? (floor % 2 === 0 ? floor : floor + 1)
    : Math.round(value);
}

function glowFactor(intensity: number): number {
  return Math.max(intensity * 0.5, 0) ** (1 / GLOW_GAMMA);
}

/** SVG hue-rotate 的线性矩阵（只转 RGB，alpha 不动），用于 inner tint 色相滑块。 */
function hueRotate(tint: readonly [number, number, number], degrees: number):
  readonly [number, number, number] {
  const angle = (degrees * Math.PI) / 180;
  const cos = Math.cos(angle);
  const sin = Math.sin(angle);
  const first = [0.213 + 0.787 * cos - 0.213 * sin, 0.715 - 0.715 * cos - 0.715 * sin,
                 0.072 - 0.072 * cos + 0.928 * sin];
  const second = [0.213 - 0.213 * cos + 0.143 * sin, 0.715 + 0.285 * cos + 0.14 * sin,
                  0.072 - 0.072 * cos - 0.283 * sin];
  const third = [0.213 - 0.213 * cos - 0.787 * sin, 0.715 - 0.715 * cos + 0.715 * sin,
                 0.072 + 0.928 * cos + 0.072 * sin];
  return [
    clamp01(first[0] * tint[0] + first[1] * tint[1] + first[2] * tint[2]),
    clamp01(second[0] * tint[0] + second[1] * tint[1] + second[2] * tint[2]),
    clamp01(third[0] * tint[0] + third[1] * tint[1] + third[2] * tint[2]),
  ];
}

function mix(from: number, to: number, fraction: number): number {
  return from + (to - from) * fraction;
}

function clamp01(value: number): number {
  return Math.min(Math.max(value, 0), 1);
}
