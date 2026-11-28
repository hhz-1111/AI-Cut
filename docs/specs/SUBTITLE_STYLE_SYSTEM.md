# 字幕样式系统（当前实现）

> 2026-10-20 第一版。
> 设计原则：**一份归一化 spec，预览和 ASS 渲染都从它来**；不再让 UI 和渲染各自写一套像素值。

---

## 1. 数据存在哪

工程时间轴：

```jsonc
"subtitles": {
  "enabled": true,
  "lines": [...],
  "style": {
    "font": "特黑体",
    "size_pct": 4.375,
    "bold": true,
    "color": "#FFFFFF",
    "outline_color": "#000000",
    "outline_pct": 0.4297,
    "shadow_pct": 0.0,
    "position_x": 0.5083,
    "position_y": 0.66,
    "width_scale": 1.03,
    "letter_spacing_pct": 0.0,
    "box_enabled": false,
    "box_color": "#000000",
    "box_alpha": 128,
    "box_radius_pct": 18
  }
}
```

- 保存走现有 `PATCH /projects/{id}/timeline`，不新增样式写接口。
- 老工程没有 `style` 时，渲染继续用全局 `config/style.json`（`StyleTemplate`），默认画面不变。
- `style` 写坏时出片不失败：用默认 spec，并在 render warnings 里说清楚。

## 2. 字段口径

| 字段 | 含义 |
| --- | --- |
| `font` | `GET /api/fonts` 的 `label`，后端 `resolve_font()` 转 libass 内部名 |
| `size_pct` | 字号墨迹高度占画面高度百分比（4.375% × 1920 = 84px） |
| `outline_pct` | 描边宽度占画面高度百分比（0.4297% × 1920 ≈ 8.25px） |
| `shadow_pct` | 阴影深度占画面高度百分比，0 = 无 |
| `position_x/y` | 文字中心相对坐标，0=左/上，1=右/下 |
| `width_scale` | 横向加宽倍数（默认 1.03；2026-10-23 用 sample_v09 原片复核：原片整行宽/墨迹高 = 7.56，1.08 会宽到 7.97，1.03 是 7.60，见 `domain/subtitle/metrics.py` 的注释） |
| `letter_spacing_pct` | 字距占画面高度百分比 |
| `box_enabled/color/alpha` | 底框开关、颜色、透明度（0=不透明，255=全透明，跟 ASS 一致） |
| `box_radius_pct` | 底框圆角半径占**字墨迹高度**的百分比，范围 0–50（0=直角，18=默认，50≈半圆） |

所有尺寸都用**百分比/相对值**，所以 720p 预览和 1080p 出片是同一套数字。
圆角只跟字墨迹高挂钩，不跟画面高度挂钩：同一个圆角值换字号时观感比例不变。

## 3. 预览和渲染怎么共用

- 前端 `lib/subtitleStyle.ts` 三个函数 + 组件 `SubtitlePreviewText`：
  - `previewMetrics(style, frameHeightPx)`：先把两个口径分开——`inkPx = size_pct/100 × 框高`
    （字墨迹高，和出片同一口径），`fontPx = inkPx × 1.136`（CSS 字号）。
    1.136 来自两步实测：后端 `metrics.py` 的 `Fontsize 94 → 墨迹高 56`，以及同字体在 libass
    里「国」的 advance 是 63.6px（Fontsize 的 0.677 倍），而浏览器 CSS `font-size` 就是 1em；
    两个渲染器 em 口径不同，只对齐墨迹高，预览才和出片一样大。
  - `subtitleFrameCss(...)`：定位、字号、字重、字宽、字距、底框；底框圆角
    `borderRadius = inkPx × box_radius_pct/100`，0 就是直角。
  - `subtitleTextPaint(...)`：单层 SVG 文字用 `paint-order: stroke` 先画描边再画填充
    （`stroke-width = 2 × outlinePx`，居中描边被填充盖住内半圈，只露外侧一圈），
    `stroke-linejoin/linecap: round`，所以描边粗细均匀、不像 `-webkit-text-stroke`
    那样在尖角处更厚；字幕色也永远不会被描边吃掉。
  - 面板样例是色板：只看字形/颜色/描边/字宽/字距，字号按 600 的虚拟帧算（默认约 30px）、
    文字居中；真实位置看右上角合成预览。
- 后端 `domain/subtitle/style_spec.py::SubtitleStyleSpec.to_style()`：
  - 先换算到 1080×1920 基准的 `SubtitleStyle`
  - 再由 `SubtitleStyle.scaled_values(canvas)` 换到实际画布
- ASS 生成 `domain/subtitle/ass_writer.py` 继续用现有 libass 能力（描边、阴影、定位、颜色）。
  底框不再用 libass 的 `BorderStyle=3`（那个只能画直角），改成单独一条
  **Layer 0 的矢量圆角矩形**（`\p1` + `m/l/b` 贝塞尔，`\1c` 填色、`\1a` 透明度），
  文字用 Layer 1 压在它上面；`BorderStyle` 固定 1，文字描边不受影响。
  圆角半径、框宽都在当前画布上算：半径 = `box_radius_pct/100 × 墨迹高`，
  框高 = 1.5 × 墨迹高，左右各留 0.3 × 墨迹高的内边距。
  libass 没有文本宽度接口，框宽是估算的（`domain/subtitle/text_width.py`：中文/全角 1.15、
  ASCII 0.72、空格 0.25、半角标点 0.40 × 墨迹高，再乘 ScaleX/字距，最后留 5% 余量），
  所以出片底框会比预览宽一点点（有意的保守留白，避免字贴边）。

## 4. 接口

`GET /api/fonts`

```json
[
  {"label": "特黑体", "internal": "Source Han Sans CN Heavy", "note": "默认，和剪映一致"},
  {"label": "OPPO Sans B", "internal": "OPPOSans B", "note": "偏圆润，笔画较细"}
]
```

- `label` 给用户看，也存进 `style.font`；
- `internal` 只用于后端 `resolve_font`；
- 字体文件由 `LocalFontProvider` 在渲染时拷进工作目录，ASS 只写相对字体目录名。
- 浏览器预览走 `GET /api/fonts/file?label=...` 拿字体文件，用 `FontFace` 注册到
  `document.fonts`；下拉里选什么字体，预览和样式样例就用什么字体。文件较大（特黑体约 8MB），
  按需加载当前字体，第一次切换会等下载。

## 5. 前端面板

字幕 tab 顶部「字幕样式」卡片：

- 字体下拉 + 粗体；
- 字号 / 描边 / 阴影滑杆；
- 横向 / 纵向位置、字宽、字距；
- 主色 / 描边色；
- 底框开关 / 底框色 / 底框透明度 / 底框圆角（0–50%，0=直角）；
- 「恢复默认」。

改动先进入本地草稿，顶部和底栏显示未保存；点「保存字幕」时和文本一起 PATCH。
顶部合成预览会立即按新样式重画（预览是 DOM 近似，最终以 ASS 渲染为准）。
样式面板默认折叠，标题栏保留「字体 · 字号」摘要；展开后顶部样例是色板，
字幕色/描边色/底框在那里看最直观，位置和大小看右上角合成预览。

## 6. 已知限制

- 浏览器预览现在加载真实字体文件；字体缺失或加载失败才退回系统字体并 toast 提示。
  预览用「两层模拟外描边」（底层描边色画 2 倍宽描边、上层填充色盖住内半圈），
  比例和 spec 一致，但仍是 DOM 近似，和 libass 的实际描边有轻微视觉差异，最终以 ASS 渲染为准。
- `PATCH timeline` 保存时不校验 style，非法值到渲染时才降级并在 warnings 说明；后续可在 schema 加保存即校验。
- 底框宽度是**估**出来的：libass 没有"这段文字多宽"的接口，`domain/subtitle/text_width.py`
  按字符类别（汉字/全角、ASCII 字母数字、空格、半角标点）乘字墨迹高来算，再乘 ScaleX、
  加字距和内边距，并留 5% 余量 —— 宁可宽 5%，也不让字贴边。口径是按真渲染实测标定的
  （720p / 思源黑体 Heavy）。字幕目前都是单行，真出现 `\N` 只按最长一行估，不做多行排版。
  > **更正（2026-11-11）**：现在有多行排版（`apps/server/domain/subtitle/ass_writer.py:176-178`）。
- 已做：字幕行点击定位、当前行高亮、拆分/合并/删除/新增；「断句重排」调后端
  `POST /projects/{id}/subtitles/reflow`，按中文上屏宽度（约 16 格/行、优先标点/词边界、
  时间按文字比例分配、每段至少 6 帧）把长行拆成 cue；生成替换段字幕走同一个引擎。
  浏览器 `Intl.Segmenter` 会把词边界作为 `word_cuts` 提示传给后端，避免把「僵硬」切成「僵/硬」；
  所有 cue 修改仍是本地草稿 → 保存字幕。
- 已做：SRT 导入/导出。`POST /projects/{id}/subtitles/import` 整体替换字幕行（保留样式/开关、
  乐观锁 409），`GET /projects/{id}/subtitles/export.srt` 导出当前字幕；支持 BOM/CRLF/
  多行/序号可缺，毫秒→帧走唯一换算；超时长/重叠会裁剪并给 warnings。导入是破坏性的，
  前端有确认行。
- 已做：字幕草稿撤销/重做。字幕 tab 下改字/样式/±0.1s/拆分/合并/删除/新增/断句重排/SRT 导入
  各算一步；Ctrl+Z/Y 或顶部「撤销字幕/重做字幕」只恢复本地草稿并标脏，点保存才写时间轴。
  保存后历史保留；区间编辑有独立的撤销栈，两边不抢快捷键。
- 已做：MiMo ASR 校对。用现有字幕行的时间当锚点，逐行切音频送小米
  `mimo-v2.5-asr`，只替换文字、保留 start/end 和样式；单行失败保留原文并给 warnings；
  一次最多 60 行，每行间隔 0.3 秒。没有字幕行会 422，提示先分析生成或导入 SRT。
  **MiMo 只返回文字，不返回时间戳**，所以它不是“从零生成字幕”，要做时间戳生成得换
  FunASR/whisper 这类带时间戳的 provider。
- 还没做：逐字/卡拉OK、双语、从零 ASR 生成、服务端字幕版本快照。
- OpenFilm 的可借鉴点和下一步见 `docs/OPENFILM_SUBTITLE_BORROW.md`。

## 7. 自动量测原片样式（2026-10-25）

**给自动出片补的**：以前自动出片只写字幕行、不写样式，渲染永远回退全局
`config/style.json`；现在采纳方案时如果工程里没有 `subtitles.style`，会自动从源片量一份。

| 项 | 规则 |
| --- | --- |
| 什么时候量 | `apply-plan` / `broll-intervals` 重建字幕，且工程**没有** `subtitles.style` |
| 已有样式 | 一个字不动，绝不覆盖手动改过的样式 |
| 量哪几项 | 字号（墨迹高）、位置、横向加宽、字距、填充色、描边色 —— 就是用户要的「高度/字宽/字距/颜色」 |
| 粒度 | **全片一份主样式 + 逐行颜色覆盖**（个别重点字换黄/换红的行）；按段不同样式留二期 |
| 纯色 vs 花字 | 只对齐纯色（白底黑边 / 黄底黑边这类）。填充密度、颜色种类数判为花字/量不准时**整份不写**，退回全局配置并给中文 warning |
| 结果存哪 | `timeline.subtitles.style` + `style_source`（`{kind: measured, sample, confidence}`）+ 逐行 `color`/`outline_color` |
| 阈值配置 | `config/app.json` 的 `style_probe`（可选）：`min_confidence`、`min_pure_samples`、`color_merge_distance`、`band_top`/`band_bottom`、`sample_limit`、`outline_pct`、`font`；不写就用代码默认值 |

**代码位置**：

- `apps/server/infra/subtitle/`：抽帧、颜色统计、字形掩码、参考渲染、量测编排（纯 numpy + ffmpeg）
- `apps/server/domain/subtitle/style_probe.py`：样本 → 主样式 + 逐行颜色 + 纯色/花字判断（纯逻辑）
- `apps/server/api/apply_subtitles.py`：两条采纳入口共用的接线（没有 style 才量）

**实测（sample_v09，720×1280，2026-10-25）**：

- 量测耗时 **1.2 秒**；得到 `size_pct=4.65, position=(0.5007,0.7555), width_scale=0.983,
  letter_spacing_pct=0.26, color=#FEFEFE, outline=#010202`，置信度 0.79；
- 3 行黄字按行覆盖（`#FCE203` / `#FADC03`），成片与源片同帧对比字高/颜色/位置一致
  （对比图：`workspace/字幕样式对齐验证.jpg`）；
- 闭环精度（造已知样式片子再量回）：字号误差 ≤3%、字宽 ≤1%、字距 ≤0.1%、位置 ≤0.002；
- 全量测试含 1 条真渲染闭环用例。

**已知限制**：

- 全片一份；如果一条片子里不同镜头字幕样式明显不同，只有一个主样式 + 逐行颜色（二期再做按段）。
- 量的是**解码后画面的颜色**，不是剪映面板里的设计色；有 LOGO/花字压在同一帧时可能量不准（会降置信度或跳过）。
- 参考渲染只做 1 次，字体固定用当前默认字体（`probe_options.font` 可改）。
