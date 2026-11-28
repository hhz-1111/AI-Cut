/**
 * 调试页右侧参数面板 + 左上角 HUD / 右上角 GPU 渲染器名。
 * 只碰 DOM，不碰 WebGL —— 滑块变化通过 `onInput` 回调交给 `debugPreview.ts` 重算标量。
 *
 * `fallback` 场景（没有 WebGL2）也由这里给面板塞提示，保证页面不白屏、不报错堆栈。
 */

export type DebugParamName =
  | "progress"
  | "glowRadius"
  | "glowIntensity"
  | "sweepOffset"
  | "tintHue";

/** 全部滑块当前值；除了 progress，其它都是"在 Phase 1 生产标量上再乘/加"的缩放量。 */
export type DebugState = Record<DebugParamName, number>;

export type DebugPanel = {
  /** 测延迟时要按名字拿到真实滑块元素，派发 input 事件走用户的同一条路径。 */
  slider(name: DebugParamName): HTMLInputElement;
  /** 把状态写回滑块显示（不触发回调），用于测量结束后恢复 URL 指定的状态。 */
  setState(state: DebugState): void;
  setHud(text: string): void;
  setGpu(text: string): void;
};

type SliderSpec = {
  name: DebugParamName;
  label: string;
  min: number;
  max: number;
  step: number;
  digits: number;
};

const SLIDERS: readonly SliderSpec[] = [
  { name: "progress", label: "progress（动画进度）", min: 0, max: 1, step: 0.01, digits: 2 },
  { name: "glowRadius", label: "glow 半径缩放 ×", min: 0.5, max: 2, step: 0.01, digits: 2 },
  { name: "glowIntensity", label: "intensity 缩放 ×", min: 0.5, max: 2, step: 0.01, digits: 2 },
  { name: "sweepOffset", label: "扫光偏移叠加", min: -0.5, max: 0.5, step: 0.01, digits: 2 },
  { name: "tintHue", label: "tint 色相（度）", min: -180, max: 180, step: 1, digits: 0 },
];

/** 建面板；`onInput` 收到的是滑块元素的原始数值，和真人拖动完全同一条路径。 */
export function createDebugPanel(
  root: HTMLElement,
  initial: DebugState,
  onInput: (name: DebugParamName, value: number) => void,
): DebugPanel {
  const inputs = new Map<DebugParamName, HTMLInputElement>();
  const readouts = new Map<DebugParamName, HTMLElement>();
  root.textContent = "";
  root.append(buildHeading());
  for (const spec of SLIDERS) {
    root.append(buildRow(spec, initial[spec.name], onInput, inputs, readouts));
  }
  root.append(buildNote());
  return {
    slider: (name) => requireEntry(inputs, name),
    setState: (state) => writeState(state, inputs, readouts),
    setHud: (text) => {
      requireElement("hud").textContent = text;
    },
    setGpu: (text) => {
      requireElement("gpu").textContent = text;
    },
  };
}

/** 没有 WebGL2 时把面板换成一句人话，不留半截滑块。 */
export function showFallbackPanel(root: HTMLElement, reason: string): void {
  root.textContent = "";
  const title = document.createElement("h1");
  title.textContent = "没有 WebGL2";
  const detail = document.createElement("p");
  detail.className = "fallback-note";
  detail.textContent = `${reason}。页面停在占位画面；产品预览走原来的 2D 方案，不会白屏。`;
  root.append(title, detail);
}

function buildHeading(): HTMLElement {
  const heading = document.createElement("h1");
  heading.textContent = "snow 材质 · 手感验证";
  const lead = document.createElement("p");
  lead.className = "lead";
  lead.textContent = "拖滑块看画面实时变；指标看左上角 HUD。这是调试页，不是产品预览。";
  const wrapper = document.createElement("div");
  wrapper.append(heading, lead);
  return wrapper;
}

function buildRow(
  spec: SliderSpec,
  value: number,
  onInput: (name: DebugParamName, value: number) => void,
  inputs: Map<DebugParamName, HTMLInputElement>,
  readouts: Map<DebugParamName, HTMLElement>,
): HTMLElement {
  const row = document.createElement("div");
  row.className = "row";
  const head = document.createElement("div");
  head.className = "row-head";
  const label = document.createElement("span");
  label.textContent = spec.label;
  const readout = document.createElement("output");
  readout.textContent = formatValue(spec, value);
  head.append(label, readout);
  const input = document.createElement("input");
  input.type = "range";
  input.min = String(spec.min);
  input.max = String(spec.max);
  input.step = String(spec.step);
  input.value = String(value);
  input.dataset.param = spec.name;
  input.addEventListener("input", () => {
    const next = Number(input.value);
    readout.textContent = formatValue(spec, next);
    onInput(spec.name, next);
  });
  inputs.set(spec.name, input);
  readouts.set(spec.name, readout);
  row.append(head, input);
  return row;
}

function writeState(
  state: DebugState,
  inputs: Map<DebugParamName, HTMLInputElement>,
  readouts: Map<DebugParamName, HTMLElement>,
): void {
  for (const spec of SLIDERS) {
    const input = requireEntry(inputs, spec.name);
    input.value = String(state[spec.name]);
    requireEntry(readouts, spec.name).textContent = formatValue(spec, state[spec.name]);
  }
}

function formatValue(spec: SliderSpec, value: number): string {
  return value.toFixed(spec.digits);
}

function buildNote(): HTMLElement {
  const note = document.createElement("div");
  note.className = "note";
  const lines = [
    "文字层是 canvas 2D + 系统 sans-serif 栅格的一行中文，<b>非像素对齐</b>；像素对齐见 Phase 1（docs/WEBGL2_PREVIEW_PLAN.md §6）。",
    "progress / 半径 / intensity / sweep 的每帧标量来自 Phase 1 生产曲线采样的 21 点轨道，不是 Phase 2 的曲线求值。",
    "延迟口径：slider input 事件 → 重算标量 + 重画 → gl.finish + 读 1 像素排空 GPU 队列，取最近 60 次中位/最差。",
    "FPS 是 120 次连续 draw 平均耗时换算（headless 无 vsync）；rAF 是整页刷新帧率，两个口径分开看。",
  ];
  for (const line of lines) {
    const paragraph = document.createElement("p");
    paragraph.innerHTML = line;
    note.append(paragraph);
  }
  return note;
}

function requireElement(id: string): HTMLElement {
  const element = document.getElementById(id);
  if (!element) throw new Error(`调试页缺少 #${id} 元素`);
  return element;
}

function requireEntry<T>(map: Map<DebugParamName, T>, name: DebugParamName): T {
  const value = map.get(name);
  if (value === undefined) throw new Error(`调试页缺少「${name}」滑块`);
  return value;
}
