# 模仿剪映的「字体动画 / 花字 / 视频特效」：方案

> 日期：2026-10-26
> 状态：**只做调研 + 本机实测，没有改任何业务代码**
> 一句话：**三样都能做，但做法完全不同。字体动画走 libass（ASS 标签）；花字走 SDF 栅格 PNG + overlay（2026-11-11 更正：当初"花字走 libass"判断有误，实现在 `apps/server/infra/render/huazi.py:1-8`），视频特效走 FFmpeg 滤镜 + GPU shader，粒子类只能拿现成素材叠。**

---

## 一、先看结论

| 想模仿的 | 能不能 | 能做到几成 | 靠什么 | 建议顺序 |
| --- | --- | --- | --- | --- |
| **字体动画** | ✅ | **8~9 成**（剪映那 170 个入场里挑 12~15 个覆盖绝大多数） | ASS `\fad` `\move` `\t` `\clip` + 逐字事件 | **第 1 个做** |
| **花字** | ✅ 分两档 | 一档（多层描边/发光/立体/投影）**9 成**；二档（渐变/纹理填充、贴纸）**8 成** | 一档纯 ASS 多层叠字；二档 `drawtext` 出蒙版 + `alphamerge` 上纹理 → PNG 叠层 | 第 2 个做 |
| **视频特效** | ✅ 分三类 | 调色/闪光/抖动/颗粒/扫描线 **8 成**；故障/水波/光晕要自写 shader **6~7 成**；粒子/雨雪 **0 成自研，只能素材叠** | 原生滤镜 + `libplacebo` 自定义 GLSL + 透明素材 `overlay` | 第 3 个做（量最大） |

**三者本质区别**：动画是**时间函数**（改标签）；花字是**外观**（改画法）；视频特效是**逐像素处理**（要加一条新渲染支路）。

**额外结论**：剪映草稿里**能读到**用户原来用的动画/花字/特效的**名字、时长、参数**（本机 21 个草稿实测），所以"把原片那套效果认出来、再用我们的实现近似复现"这条路是通的。

---

## 二、我在这台机器上实测过的事

以下每条都跑过，不是查资料抄的。

| # | 结论 | 怎么验的 | 结果 |
| --- | --- | --- | --- |
| 1 | **libass 动画能用** | 造 ASS 用 `\fad` `\t(\fscx)` `\move`，抽 0.1s/1.0s/2.5s 三帧 | 淡入、缩放、位移全部生效 |
| 2 | **`\clip` 能被 `\t` 动画**（打字机/擦除的地基） | 逐帧数白像素 | 白像素 22721 → 30993 单调变化，动画真的动 |
| 3 | **多层叠字能用**（花字地基） | 4 层叠同一句：矢量底框 + 粗描边 + 细描边 + 主字，三层同时带 `\t` | 层序正确、多层同时动画生效（包围盒 249→271px） |
| 4 | **事件数不是瓶颈，`\blur` 才是** | 180 秒 / 1080×1920 只烧字幕：200 行静态 8.97s；4000 事件 9.70s；28000 事件 29.24s；**200 行 × 3 圈描边 + blur = 62.16s** | 事件随便拆；**模糊和多层叠字才是慢的**（87fps vs 602fps） |
| 5 | **纹理填充文字能做，零新依赖** | `gradients` + `drawtext` 出蒙版 + `alphamerge` → RGBA PNG | 出图成功，文字被渐变填满 |
| 6 | **GPU 自定义 shader 能用** | 写 mpv `.hook` GLSL（反色），`libplacebo=custom_shader_path=...` | 输出像素 = 原图取反，shader 生效；本机 9.0.2 带 `--enable-libplacebo --enable-vulkan` |
| 7 | **剪映的"特效"是 shader 包，不是视频素材** | 打开 `User Data\Cache\effect\<id>\` | 里面是 `.frag/.vert`（GLSL）+ `Process.lua` + png 贴图 + prefab，**没有预渲染视频** |
| 8 | **剪映草稿能读动画/花字/特效** | 用项目自带的 `draft_crypto` 解 21 个草稿 | `material_animations` / `text_effect` / `video_effects` 三类字段都有名字、时长、参数 |

**性能底座**：1080×1920、300 帧（10 秒）——空跑 0.80s；常见 CPU 滤镜链 0.85s；`libplacebo` 两段 shader 2.27s（≈132fps，3 分钟约 41s）。

---

## 三、剪映那三样东西到底是什么（这决定方案）

| 剪映 | 真实结构（本机实测） | 对我们的含义 |
| --- | --- | --- |
| **字体动画** | 草稿 `materials.material_animations[]`：`{type:"in"/"out"/"loop", name:"弹入", duration:500000(µs), resource_id, path}`；资源包里是 `.lua`（如"渐显"= alpha 0→1、0.1s、`quadOut`） | 名字/时长/参数能读；行为用 ASS 重写。**三件事里最合算的** |
| **花字** | 草稿 `materials.effects[]`：`{type:"text_effect", name:"花字", effect_id, category_id:"panel-text-flower", path}`；资源包是多 pass 模糊 shader（`TextBloom.lua` + 8 组 `glow_blur_*.frag`） | 本质是"多层发光/模糊 + 颜色"，**用 ASS 多层叠字可以近似**；纹理/贴图那部分要栅格化 |
| **视频特效** | 草稿 `materials.video_effects[]`：`{name:"模糊", effect_id, category_name:"画面特效", adjust_params:[{name:"effects_adjust_blur", value:0.5}], path}`；资源包是 GLSL + Lua | 参数能读（`adjust_params` 语义统一）；渲染自己写 |

**三条硬事实**：
1. 剪映的效果引擎不开源，资源是本机按需下载、**会过期清理**；
2. 它的贴图/shader 有版权，**不能打包进我们的产品**；
3. 我们出的是 FFmpeg 视频，不可能逐像素一样。

→ 目标定成 **"同类观感 + 参数化 + 可预览"**，不是"逐像素一样"。

---

## 四、两条路线，先想清楚做哪个

| 路线 | 做什么 | 价值 | 成本 |
| --- | --- | --- | --- |
| **R 复刻** | 从剪映草稿读出现有动画/花字/特效的名字和参数 → 映射到我们的预设，重建字幕时套回去 | 原来什么观感，重建后还是什么观感（不倒退） | 低（读字段 + 映射表） |
| **A 创作** | 用户在我们的界面里挑预设、调参数、应用到某行/全片 | 新能力，不用回剪映 | 中（面板 + 预览） |

**建议：先把"A 创作"的管道做出来（预设 → 施工单 → 渲染 → 预览），再顺手接"R 复刻"的读取映射。** 理由：管道是同一套；先把"能加"，再把"能自动从草稿认出原来那个"。
（草稿路线要注意：我们的字幕来源是画面/文案，不一定和草稿的文字片段一一对应，所以 R 更适合做"全片套同一个预设"，别指望逐行精确还原。）

---

## 五、总体架构（怎么接进现有代码）

### 5.1 数据流

```
时间轴 JSON（唯一真相源）
   ├─ subtitles.style.animation      新：整片字幕动画（入场/出场/循环）
   ├─ subtitles.lines[].animation    新：逐行覆盖（可选）
   ├─ subtitles.style.text_effect    新：花字预设 id + 参数
   ├─ effects[]                      新：画面特效区间（新轨）
   └─ （现有）brolls / style / lines
             │
             ▼ domain：预设解析 + 校验 + 施工单
   ├─ subtitle/animation_*           动画预设 → ASS 标签 / 逐字事件
   ├─ subtitle/text_effect_*         花字预设 → 图层方案（ASS 层 或 栅格化参数）
   └─ render/effect_*                特效预设 → EffectSpec（起止帧/强度/参数）
             │
             ▼ infra：落地
   ├─ render/graph.py                在"空镜之后、字幕之前"插特效支路
   ├─ render/effects/*.py            每个特效一个函数 + 注册表
   ├─ render/text_effect_layer.py    花字 → PNG → overlay
   └─ subtitle/ass_writer.py         动画标签注入（拆到新文件，不撑爆 300 行）
             │
             ▼ 前端：同一份预设
   ├─ lib/looks/*.ts                 帧号 → 进度 → 内联样式（不做 CSS 动画，保证任意帧可 seek）
   └─ 面板：动画 tab / 花字 tab / 特效轨
```

### 5.2 渲染顺序（改 `infra/render/graph.py`）

现在：`源片 → 缩放 → 空镜覆盖 → 烧字幕 → 角标`

改成：`源片 → 缩放 → 空镜覆盖 → **画面特效** → **花字层** → 烧字幕 → 角标`

- 特效在字幕**之前**（字幕保持清晰），但单个特效可开 `cover_text`（故障/抖动这类希望字一起抖）；
- 花字和普通字幕**二选一**（同一行不会画两遍）。

### 5.3 五条设计原则

1. **预设外置**：动画/花字/特效全写 `config/presets/*.json`，代码里不硬编码参数。
2. **预览和出片同源**：同一份预设喂两边；前端是近似，差异写进文档。
3. **不做自由关键帧**：一期只有"预设 + 时长/强度/颜色"这几个旋钮。
4. **能用便宜做法就不上 GPU**：原生滤镜能做的绝不上 shader。
5. **每个效果都要能验收**：抽帧/命令可复现，不接受"我觉得像"。

---

## 六、字体动画怎么落地

### 6.1 首批做这些（名称就用剪映的，方便对得上）

| 剪映名字 | 类型 | 我们的 ASS 做法 | 难度 |
| --- | --- | --- | --- |
| 渐显 | 入场 | `\fad` 或 `\alpha` + `\t` | ★ |
| 弹入 / 缩小 / 放大 / 轻微放大 | 入场 | `\fscx\fscy` 两段 `\t`（带回弹）；缩小是 1.5→1，放大是 0.8→1 | ★★ |
| 向上滑动 / 向下滑动 / 向右缓入 | 入场 | `\move` | ★ |
| 向上擦除 / 向右擦除 / 向上露出 | 入场 | **整句一个事件 + `\t(...,\clip(...))`**（实测可行） | ★★ |
| 打字机 I / II / III / 居中打字 | 入场 | 同上，`\clip` 从左往右推；居中打字再配一个光标方块（`\p1`） | ★★ |
| 模糊 / 扭曲模糊 | 入场 | `\blur` + `\alpha` 的 `\t`（**层数要省，blur 最费**） | ★★ |
| 旋入 / 水平翻转 | 入场 | `\frz` + `\fscx` 的 `\t` | ★★ |
| 逐字显影 / 逐字旋转 / 逐字弹跳 | 入场（逐字） | 一行拆 N 个事件，每个字自己的起点 + `\t` | ★★ |
| 淡出 / 缩小淡出 | 出场 | `\fad` / `\t` 缩放 | ★ |
| 闪动 / 呼吸 / 微抖 | 循环 | **按周期铺事件**（一句 2 秒铺 2~3 个循环节） | ★★ |
| 卡拉 OK（逐字高亮） | 逐字 | `\k` / `\kf`，或逐字事件 + `\t` 变色 | ★★ |

**打字机不要一个字一条事件**：整句一个事件 + 动画 `\clip` 就够了，文件小、时间基准统一（实测）。

**循环动画的代价**：ASS 的 `\t` 只能做有限段，所以循环 = 铺事件。一句 ≤200 帧时铺 2~4 节，超过就只铺 1 节（避免事件爆炸）。

### 6.2 数据结构

```jsonc
"subtitles": {
  "style": {
    "animation": {
      "in":   {"preset": "弹入",  "frames": 15, "intensity": 1.0},
      "out":  {"preset": "渐显",  "frames": 8},
      "loop": {"preset": "无",    "intensity": 1.0}
    }
  },
  "lines": [
    {"text": "...", "start_frame": 630, "end_frame": 700,
     "animation": {"in": {"preset": "打字机 I", "frames": 10}}}   // 逐行覆盖，可选
  ]
}
```

- 时长一律**帧数**，换算只走 `frame_to_sec` / ASS 时间函数；
- 剪映默认入场 0.5s（多数），我们 @30fps 就是 15 帧，默认值跟它对齐；
- 一行太短（< 2×动画时长）自动缩短动画，不能出现"动画没播完字幕没了"。

### 6.3 落点（别撑爆现有文件）

`domain/subtitle/ass_writer.py` 已经 285 行，贴红线，**不能往里堆**：

- `domain/subtitle/animation_spec.py`（~120 行）：数据结构 + 校验
- `domain/subtitle/animation_presets.py`（~80 行）：从 `config/presets/text_animations.json` 加载
- `domain/subtitle/animation_tags.py`（~200 行）：预设 → 标签串 / 逐字事件
- `ass_writer.py` 只加 20 行："这行要不要拆事件、标签给谁"

### 6.4 前端预览

**不要用 CSS animation**：拖时间轴要能 seek 到任意帧，CSS 动画对不齐。
做法：`lib/looks/animation.ts` 纯函数 `styleAt(animation, localFrame, spec) -> {scale, dx, dy, opacity, blur, clipPct}`，预览按当前帧算内联样式。任意帧都对、跟出片同一套数学、好单测。

### 6.5 验收

- 单测：标签字符串快照（每个预设固定输入 → 固定 ASS 标签）；
- 端到端：`scripts/verify_text_animation.py` 渲 3 个预设，抽"起点/中间/末尾"三帧，量字高/透明度/位移是否落在预期区间；
- 人眼：6 张对照图放 `workspace/reports/`。

---

## 七、花字怎么落地

### 7.1 先分清两件事

| | 是什么 | 做不做 |
| --- | --- | --- |
| **花字"创作"** | 用户在我们界面挑一个花字预设套到字幕上 | ✅ 做 |
| **花字"复刻"** | 从原片认出"这行是哪个花字"，自动套回去 | ❌ 一期不做（要视觉分类模型；现在量测遇到花字直接豁免，先保持） |

### 7.2 分档规则（有实测依据）

| 档 | 长什么样 | 怎么渲 | 依据 |
| --- | --- | --- | --- |
| **A 档** | 多层描边、外发光、立体投影、圆角底牌、双色描边 | **纯 ASS 多层叠字**（Layer 0..3 各一层） | 实测能叠 4 层、能同时动画 |
| **B 档** | 渐变填充、纹理填充、金属/霓虹质感、带贴纸 | 花字**渲成一张带透明通道 PNG**，再 `overlay`（外观静态，动的是位置/缩放/透明度） | 实测 `drawtext`+`alphamerge` 能出纹理字 |

**为什么渐变必须走 B 档**：libass **不支持字内部渐变**（`\1vc()` 没实现）。用 8~16 条 `\clip` 色带硬凑会**有接缝、而且把描边切成条纹**，观感不行。这是查证到的结论，不要在上面浪费时间。

### 7.3 A 档：多层叠字

- 每层一个 Dialogue 事件，同一个 `\pos`、同一时间段；
- 从下往上：矢量底牌（`\p1`）→ 最粗描边（色 A）→ 中描边（色 B）→ 主字；
- 外发光：一个比主字粗的彩色层 + `\blur`；
- 立体字：主字多份、每份偏移 1~2px、颜色从暗到亮（3~5 层）。
- **硬限制**：`\blur` 和多层很贵（实测 200 行 × 3 圈 + blur 掉到 87fps）。所以：**每行最多 4 层，blur 层只给最需要的那几种预设**。

### 7.4 B 档：栅格化叠层（零新依赖，已实测）

```
渐变/纹理源 ─┐
             ├─ alphamerge ─→ 一张 RGBA PNG（缓存）
文字蒙版 ────┘   （drawtext 出白字 → format=gray）
```

- 每行花字 = 1 张 PNG（不逐帧：外观静态）；
- 缓存 key = `sha1(text + 预设 + 参数 + 画布)`，落 `workspace/cache/textfx/`；
- 渲染时 `overlay=x=...:y=...:enable='between(n,a,b-1)'` 叠上去；
- **代价**：每行多一条 overlay。**限制 B 档花字条数**（超过 ~30 行就提示改用 A 档），写进设计。

### 7.5 和现有"逐行量测"的关系

- 量测遇到花字仍然"整份不写、退回主样式"（`style_probe.py` 现有行为），**这条不改**；
- 用户主动选了花字，这一行 `style_override` 不再生效（跟"手动样式优先"同一条规则）。

---

## 八、视频特效怎么落地

### 8.1 分三类，各自一个后端（别写巨型 if/else）

| 类 | 适合 | 实现 | 能不能按时间开关 |
| --- | --- | --- | --- |
| `native` | 调色、闪白/闪黑、抖动、推拉、像素化、颗粒、扫描线、模糊、色差 | 直接生成 filter 串 | ✅ `enable='between(n,a,b-1)'` |
| `shader` | 故障、水波、色散边缘、光晕、录像带 | 自写 `.hook` GLSL + `libplacebo` | ❌ 只能分段渲 |
| `asset` | 粒子、雨雪、速度线、漏光、光斑 | 透明素材 + `overlay`/`blend` | ✅ |

### 8.2 时间门与性能

| 做法 | 用在哪 | 实测/预估 |
| --- | --- | --- |
| 整片滤镜 + `enable` | native 类 | 300 帧滤镜链 0.85s，几乎不涨 |
| 分段渲染再拼 | shader 类、`geq` 类 | `libplacebo` 300 帧 2.27s（≈132fps）；`geq` 复杂式只有 24fps，必须分段 |
| 素材 overlay | asset 类 | 几乎免费 |

**决定**：native 走"整片 + enable"；shader/asset 走"**只渲特效那一段，再拼回主片**"（复用 TECH_DESIGN 7.7 的局部重渲染思路，拼接点选在特效区间边界）。

### 8.3 参数语义（顺手跟剪映对齐，将来好接草稿）

剪映的画面特效参数是统一的 `effects_adjust_*`：`speed / blur / filter / intensity / range / color / texture / rotate / size / horizontal_shift / vertical_shift / luminance / number / sharpness / chromatic`。
我们的 `EffectSpec.params` 直接用这套名字，**从草稿读出来能直接映射**，不用再造一套词汇。

### 8.4 首批 12 个

| 特效 | 类 | 要点 |
| --- | --- | --- |
| 闪白 / 闪黑 | native | `fade=...:color=white` 进+出两段 |
| 快速推近 / 心跳放大 | native | `scale=...:eval=frame` + `crop`，表达式带 `t` |
| 手持抖动 | native | 放大 106% + `crop` 的 x/y 用 `sin/cos(t)` |
| 像素化 | native | `pixelize` |
| 胶片颗粒 | native | `noise=alls=12:allf=t+u` |
| 扫描线 / 老录像带 | native | `drawgrid` + `blend=multiply` + `curves` + `rgbashift` |
| 色差分离 | native | `rgbashift`（强度随帧插值） |
| 模糊 / 模糊变焦 | native | `gblur`（sigma 分段变） |
| 故障 glitch | shader | `geq` 太慢，用 GLSL：按帧随机切条 + RGB 偏移 |
| 水波纹 | shader | GLSL：UV 加 `sin` 扰动 |
| 光晕 / bloom | shader | split → blur → screen（原生也能做，shader 更省） |
| 漏光 / 粒子 / 雨雪 | asset | 透明素材叠加（CC0 素材） |

### 8.5 shader 路线的四个坑（实测）

1. **不吃 CUDA 帧**：要 CPU 帧上传 GPU，输出能接 NVENC（有一次上下行，别指望零拷贝）；
2. **没有 timeline**：不能 `enable`，只能整段/分段跑；
3. **静默失败**：shader 编译失败只打一行 `Failed executing hook, disabling`，然后**原片照常输出**。必须抓 stderr 判失败，否则用户拿到"没效果还以为成功"的片子；
4. **shader 里没时间**：只有 `frame`，时间是 `frame/fps`。

### 8.6 前端预览

- native 类：CSS `filter` 近似（`blur/contrast/saturate/hue-rotate/sepia`）；
- shader/asset：**不复刻**（两份 shader = 永久维护两个渲染器），只画标签 + 参数；看效果点「精确预览」→ 服务端渲 1~2 秒小段。

### 8.7 转场

**建议一期不做**。我们是"空镜完全替换、总时长不变"，接缝本来就是硬切；剪映的转场主要在"两段素材之间"，场景里没有。
真要做只做 `xfade` 的 5~6 种（淡入淡出/推移/闪白），挂在空镜区间头尾 4~8 帧。别碰 `gltransition`（要重编 FFmpeg）。

---

## 九、预览一致性：要不要上 JASSUB（可选，但值得考虑）

现状：字幕预览是 DOM 近似，历史上已经因此踩过好几次"预览和成片不一致"（HANDOFF §18/§19）。

[JASSUB](https://github.com/ThaUnknown/jassub)（**MIT**）把 libass 编译成 WASM，在浏览器里**直接渲染 ASS 字符串**——等于前端跑的是同一个渲染器。

| | 好处 | 代价 |
| --- | --- | --- |
| 用 JASSUB | 动画/花字预览**所见即所得**，一次消掉"预览不一致"这类 bug | 多一个 npm 依赖（WASM 约 1~2MB）；预览要拿到当前状态的 ASS 串 |
| 继续用 DOM 近似 | 零依赖、轻 | 动画/花字永远有偏差，只能靠文档说明 |

**建议**：P1 先用 DOM 近似把动画跑通；花字（P2）再做 JASSUB，因为花字的多层描边/发光用 CSS 根本近似不了。接口上只要后端提供 `POST /projects/{id}/subtitles/preview.ass`（返回当前时间窗的 ASS 片段）即可。

---

## 十、新增/改动文件清单（守 300 行 / 40 行 / 3 层缩进）

### 后端

| 文件 | 层 | 干什么 | 预估行数 |
| --- | --- | --- | --- |
| `config/presets/text_animations.json` | 配置 | 动画预设表 | — |
| `config/presets/text_effects.json` | 配置 | 花字预设表 | — |
| `config/presets/video_effects.json` | 配置 | 特效预设表 | — |
| `domain/subtitle/animation_spec.py` | domain | 动画数据结构 + 校验 | ~120 |
| `domain/subtitle/animation_presets.py` | domain | 预设加载/查询 | ~80 |
| `domain/subtitle/animation_tags.py` | domain | 预设 → ASS 标签 / 事件 | ~200 |
| `domain/subtitle/text_effect_spec.py` | domain | 花字数据结构 + 校验 | ~110 |
| `domain/subtitle/text_effect_plan.py` | domain | 花字预设 → 图层方案 | ~160 |
| `domain/render/effect_models.py` | domain | `EffectSpec` / `TransitionSpec` | ~90 |
| `domain/render/effect_plan.py` | domain | 时间轴 → EffectSpec + 校验 | ~140 |
| `infra/render/effects/__init__.py` | infra | 注册表 + 分发 | ~70 |
| `infra/render/effects/native_color.py` | infra | 调色/闪光/色差 | ~120 |
| `infra/render/effects/native_motion.py` | infra | 推拉/抖动/像素化 | ~140 |
| `infra/render/effects/native_grain.py` | infra | 颗粒/扫描线/模糊 | ~120 |
| `infra/render/effects/shader_pass.py` | infra | shader 分段渲染 + 拼回 | ~180 |
| `infra/render/effects/asset_overlay.py` | infra | 素材叠加 | ~120 |
| `infra/render/effects/shaders/*.hook` | 资源 | 自写 GLSL | — |
| `infra/render/text_effect_layer.py` | infra | 花字栅格化 + 缓存 + overlay | ~200 |
| `infra/render/graph.py` | infra | **改**：插两条支路 | +30 |
| `domain/subtitle/ass_writer.py` | domain | **改**：问一句"要不要拆事件" | +20 |
| `domain/render/models.py` | domain | **改**：`RenderPlan` 加字段 | +10 |
| `infra/jianying/draft_looks.py` | infra（二期） | 读草稿的动画/花字/特效 | ~150 |
| `config/presets/jianying_map.json` | 配置（二期） | 剪映名字 → 我们的预设 | — |

### 前端

| 文件 | 干什么 | 预估行数 |
| --- | --- | --- |
| `lib/looks/animation.ts` | 帧号 → 动画内联样式（纯函数） | ~150 |
| `lib/looks/textEffect.ts` | 花字预览 CSS（或 JASSUB 的接线） | ~140 |
| `lib/looks/videoEffect.ts` | 特效 → CSS filter 近似 | ~100 |
| `components/editor/SubtitleAnimationPanel.tsx` | 动画 tab | ~200 |
| `components/editor/SubtitleTextEffectPanel.tsx` | 花字 tab | ~180 |
| `components/editor/EffectLane.tsx` | 时间轴特效轨 | ~200 |
| `components/editor/useEffectEditor.ts` | 特效状态 + 撤销 + 写回 | ~180 |

> `SubtitleStylePanel.tsx` 已经 9.9KB，再加 tab 会撑爆 → 拆成独立 tab 组件，面板只负责切换。

### 脚本

| 文件 | 干什么 |
| --- | --- |
| `scripts/scan_jianying_looks.py` | 扫本机剪映草稿，统计用过哪些动画/花字/特效（已可用） |
| `scripts/verify_text_animation.py` | 动画预设抽帧验收 |
| `scripts/verify_text_effect.py` | 花字出图验收（成片 vs 素材） |
| `scripts/verify_video_effect.py` | 特效抽帧验收（有/无 + 强度） |

---

## 十一、分阶段路线

| 阶段 | 内容 | 验收 | 工期 |
| --- | --- | --- | --- |
| **P0（完成）** | 可行性实测 | 本文第二节 | — |
| **P1** | 字体动画：数据结构 + **7 个预设（时长可调 0.1~1.5s，默认 0.3/0.5s）** + 动画 tab + 预览 + 验收脚本 | 3 个预设抽帧通过 | **3~4 人日** |
| **P2** | 花字 A 档：多层叠字 + 12 套预设 + 花字 tab（+ JASSUB 可选） | 每套出图对照，无出框/糊边 | **2~3 人日** |
| **P3** | 视频特效 native：特效轨 + 8 个原生特效 + 时间门 + 导出接入 | 有/无对照帧 + 时长不变 | **3~4 人日** |
| **P4** | 花字 B 档：栅格化 + 缓存 + overlay 支路 + 6 套渐变/纹理预设 | 缓存命中、条数上限 | **2~3 人日** |
| **P5** | shader 特效：`libplacebo` 分段渲染 + 3~4 个 shader | 失败可见（不静默） | **4~6 人日** |
| **P6** | 素材型特效（漏光/粒子/雨雪）+ 素材授权清单 | 素材出处可追 | **2 人日** |
| **P7（可选）** | 草稿复刻：读 `material_animations`/`text_effect`/`video_effects` + 名字映射 | 21 个草稿能读出名字 | **1~2 人日** |

**P1+P2+P3 ≈ 8~11 人日**，就能把"最像剪映"的三样主要观感拿到手；P4 以后是锦上添花。

---

## 十二、风险和明确不做的事

| 项 | 说明 |
| --- | --- |
| ❌ 不做"逐像素跟剪映一样" | 引擎和资源在人家手里；目标是同类观感 + 参数可调 |
| ❌ 不打包剪映资源 | 贴图/shader 有版权；用自写 shader、CC0 素材 |
| ❌ 不抄剪映 Lua/JS | 只学参数结构 |
| ⚠️ 循环动画是"铺事件" | 长句 + 循环事件线性增长，一句超 ~200 帧就降频 |
| ⚠️ `\blur` 和多层叠字最贵 | 每行 ≤4 层；花字预设里 blur 要节制 |
| ⚠️ B 档花字条数要限 | 每行一条 overlay，200 行会让滤镜图很长 |
| ⚠️ shader 会静默失败 | 必须抓 stderr，失败要说人话 |
| ⚠️ 预览只是近似（除非上 JASSUB） | 最终以出片为准 |
| ⚠️ FFmpeg 是 GPL v3 | 本地自用没事；对外分发要提前想（尤其带 libplacebo 的构建） |

---

## 十三、已拍板（2026-10-26）

| # | 决定 | 结论 |
| --- | --- | --- |
| 1 | 先做哪个 | **先做字体动画**（P1） |
| 2 | 剪映资源能不能用 | **能用**（读草稿/读资源包参数 → 自己写等价实现；仓库里不放剪映二进制/贴图/shader） |
| 3 | JASSUB | **待定**（P1 先 DOM 近似，做花字前再定） |

---

## 十四、字体动画预设（2026-10-26 定稿 10 个，10-27 晚补 3 个 = 13 个）

用 `scripts/scan_jianying_looks.py` 扫了本机 17/21 份草稿、927 条文字素材，用户实际用过的动画只有 9 种：

| 剪映名字 | 类型 | 次数 | 时长 |
| --- | --- | --- | --- |
| 跃进 | 入场 | 12 | 0.30~0.50s |
| 渐显 | 入场 | 7 | 0.50s |
| 弹入 | 入场 | 6 | 0.30~0.50s |
| 缩小 II | 入场 | 5 | 0.30~0.50s |
| 渐隐 | 出场 | 4 | 0.50s |
| 放大 | 入场 | 2 | 0.30s |
| 闪烁 | 循环 | 2 | 0.50s |
| 光线划过 | 入场 | 1 | 0.50s |
| 冰雪飘动 | 入场 | 1 | 0.50s |

**用户拍板去掉：渐隐（出场）、闪烁（循环）、逐字显影。** 加上后补的「跃进」「波浪弹入」，首批 10 个：

| # | 预设 id | 动画 | 机制 | 参数来源 | 实现 |
| --- | --- | --- | --- | --- | --- |
| 1 | `fade_in` | 渐显 | 透明度 | 通用 | `\alpha` |
| 2 | `slide_up` | 向上滑动 | 位移 | 通用 | `\move` |
| 3 | `pop_in` | 弹入 | 缩放回弹 | **剪映 Lua**：0→1.1→1，两段贝塞尔 | 两段 `\t(\fscx\fscy)` |
| 4 | `shrink_in` | 缩小 | 缩放（1.5→1） | **剪映 Lua**（ShrinkIn） | `\t` 缩放 + 淡入 |
| 5 | `shrink_in_2` | 缩小 II | 缩放（**10→1**） | **剪映 Lua**（BounceIn 变体） | `\t` 缩放 + 40% 前淡入 |
| 6 | `enlarge_in` | 放大 | 缩放（0.5→1） | **剪映 Lua**（EnlargeIn） | `\t` 缩放 + 淡入 |
| 7 | `typewriter_1` | 打字机 I | **逐字硬出现**（一个字一个字蹦出来） | 通用 | 每个字一条事件，到点直接出现（不做擦除） |
| 8 | `wipe_up` | 向上擦除 | 裁切（下→上） | 通用 | `\t(\clip)` |
| 9 | `wave_in` | 波浪弹入 | **逐字**：-0.3h → +0.4h → 0 | **剪映 Lua**（波浪弹入） | 每字一条事件 + 两段 `\move` |
| 10 | `leap_in` | 跃进 | **逐字**：右下 (1.08h, 0.53h) → 原点，中途过冲 | **剪映 Lua**（AE 关键帧） | 每字一条事件 + `\move` + 淡入 |
| 11 | `spring_in` | 弹簧 | 缩放弹簧：0→1.35→0.88→…→1（阻尼正弦采样） | **剪映 Lua**（`SpringIn.lua`） | 21 个关键帧的 `\t(\fscx\fscy)` |
| 12 | `gold_in` | 金粉飘落 | **粒子团从左扫到右、把字揭开** + 金色碎屑 | **剪映资源 Lua + 用户慢放视频对照** | `\clip` 扫开 + `\move` 光头 + 粒子（图层 2） |
| 13 | `snow_in` | 冰雪飘动 | **白色粒子团扫过、字跟着露出** + 雪花碎屑 | **剪映资源 Lua + 用户慢放视频对照** | `\clip` 扫开 + `\move` 光头 + 雪花（图层 2） |

> ⚠️ 9、10、13 是**逐字**动画。用户之前说"逐字显影不要"，但有些效果本身就是一个字一个字起跳的；
> 做成整句版会明显不像。11/12 是整句，金色/雪色粒子是叠加层（剪映原本是贴图序列帧，
> libass 播不了序列帧，用小菱形 + `\move` + `\fad` 近似）。

### 14.1 从剪映资源里读到的真实参数

**弹入**（`BounceIn.lua`）：

- 0 → 57%：scale `0 → 1.1`，缓动 `cubic-bezier(0.00, 0.00, 0.51, 1.00)`；
- 57% → 100%：scale `1.1 → 1`，缓动 `cubic-bezier(0.20, 0.00, 0.13, 1.00)`；
- 另外有 `blurStep` 0.3→0 的运动模糊（首批先不做，`\blur` 太贵）。

**缩小 II**（`BounceIn.lua` 变体）：scale `10 → 1`（`cubic-bezier(0.43,0.09,0.44,0.96)`），透明度 0→40% 淡入。

**缩小 / 放大**（`ShrinkIn.lua` / `EnlargeIn.lua`）：scale `1.5→1` / `0.5→1`，配 `\alpha 0→1`，`quadOut`。

**波浪弹入**（`T4646165643831105538.lua`）：**纯逐字**。

- 每字：`move_y` 从 **-0.3 字高**（下）到 **+0.4 字高**（上）用 30% 时间，再用 70% 落回 0；
- 第一段缓动 `cubic-bezier(.33,1,.68,1)`，第二段 `cubic-bezier(.37,0,.48,1.36)`（**y=1.36 = 过冲**）；
- 透明度前 30% 线性淡入；每字动 50% 时长、起步铺开 50%。

**跃进**（`AE.lua` 关键帧 + `TextMain.lua` 逐字节奏）：**纯逐字**。

- 起点 = 右 **1.08 字高**、下 **0.53 字高**，走一条微弧回到原位，50% 处过基线；
- 透明度在单字窗口的 53% 处全不透明；
- 每字动 ≈48% 时长、起步铺开 ≈52%。

**弹簧**（`SpringIn.lua`，资源 id `6884154692398486023`）：

- 整句 scale 0 → 1，缓动用阻尼正弦 `exp(-7t)·sin((t-0.075)·2π/0.3)+1`；
- 算下来峰值 **1.35**（0.15 处）、回压 **0.88**（0.30 处），之后越摆越小收到 1；
- **采样的坑**：ASS 的 `\t` 只在整帧可见，按关键帧自己的 at 采样会采偏 ——
  15 帧的动画第一帧只画出 0.49 倍（剪映 0.89）。改成"关键帧多的曲线按整帧采样"后逐帧误差 ≤2px；
- 同一脚本还有 blurStep 1→0 的运动模糊（没做，`\blur` 太贵）；
- Lua 里的逐字 `animateChar` 是空实现，所以按整句做。

**金粉飘落**（资源 id `7330561002922054196`，原包 `extra.json` 的 `animation_duration` = **2.0s**）：

- 用户发了 2 倍慢放参考（`D:\外快\01023\金粉飘落.mp4`）：**不是淡入**，而是一团金色粒子
  **从左扫到右**，扫到哪儿的字就从哪儿露出来，身后拖着金色碎屑 + 一层辉光；
- 原包里也是"金色粒子序列贴图 + 遮罩"的扫光结构；
- **导出用原版粒子序列**（本机自用）：`scripts/import_cut_textures.py` 把剪映缓存里的
  213 帧 PNG 拷到 `workspace/assets/jianying_textures/gold/`，导出时按行叠上去；
  ASS 只负责文字 `\clip` 从左往右揭开。详见 `SUBTITLE_ANIMATION.md` §9。

**冰雪飘动**（资源 id `7314291622525538843`，原包 `animation_duration` = **1.5s**）：

- 用户 2 倍慢放参考（`D:\外快\01023\冰雪飘落.mp4`）：同样是**白色粒子团扫过揭开文字**，
  粒子更细更密、偏冷白色；
- **导出用原版粒子序列**：86 帧 PNG 同上述导入/叠加方式（素材名 `snow`）。

> ⚠️ 剪映粒子序列是剪映版权素材，只能本机自用，不能打包进仓库/安装包；
> 预览（JASSUB）仍是矢量近似，导出才是原版粒子。

→ 这就是"读剪映资源校准"的具体用法：**把缓动和幅度抄进 `config/text_animations.json`，不抄它的文件。**

### 14.2 动画时长：可调

| 项 | 定法 |
| --- | --- |
| 存什么 | **帧数（int）**：`animation.frames`，守"内部一切用帧号"底线 |
| 面板显示 | 秒（步长 0.1），只在 UI 层换算，走 `frame_to_sec` / `sec_to_frame` |
| 全局区间 | **0.2 ~ 0.7 秒**，默认 **0.5 秒**（用户指定） |
| 单预设例外 | 慢动画（波浪弹入 2.0s、跃进 1.2s）用剪映自己的默认和上限，否则 0.7 秒会赶得看不出效果 |
| 和行时长冲突 | 动画必须**短于该行时长 − 6 帧**（留至少 6 帧完整显示）；超了自动缩并在 warnings 里说清楚 |
| 幅度 | **不随时长变**。缓动按比例缩放：0→1.1→1 压到 0.3s 只是更快，不会变"小" |
| 29.97 帧/秒 | 帧率用 `Fraction` + `sec_to_frame`，不手写乘法 |

---

## 十五、剪映资源使用约定（已同意用，边界写清楚）

| 用途 | 做法 | 落哪 |
| --- | --- | --- |
| 知道用户原来用的哪个效果 | 解密草稿读 `material_animations` / `text_effect` / `video_effects` 的 name + duration + resource_id | `scripts/scan_jianying_looks.py`（已可跑） |
| 校准动画参数 | 读资源包里的 `.lua`/`.frag`，抄**缓动曲线、幅度、时长比例** | `config/presets/text_animations.json` |
| 验收基准 | 拿剪映导出的成片当"标准答案"，同帧对照 | `scripts/verify_text_animation.py` |

**不做**：不把剪映的 `.lua/.frag/.png/.prefab` 拷进仓库、不随产品分发、不在代码里 import 它们。
理由：参数是事实（不受版权保护），文件是资产（受保护）。

---

## 十六、JASSUB 是什么（一句话 + 代价）

**一句话**：JASSUB 把 libass（FFmpeg 烧字幕用的那个 C 库）编译成 WebAssembly，跑在浏览器里；喂它 ASS 字符串 + 字体 + 视频/画布，它就按时间把字幕画出来。
→ **前端预览跑的就是 libass，和出片同一个渲染器**，动画/多层描边/发光所见即所得。

| | 说明 |
| --- | --- |
| 许可证 | MIT（[ThaUnknown/jassub](https://github.com/ThaUnknown/jassub)） |
| 依赖 | 1 个 npm 包 + WASM 约 1~2MB（首屏按需加载） |
| 现有预览 | 是 DOM/CSS 自己模拟（两层描边），历史上已因此踩过几次"预览和成片不一致"（HANDOFF §18/§19） |
| 接入成本 | 前端预览层换成 canvas；后端要能给"当前编辑状态的 ASS 串"（或前端按时间窗拼一份）；字体走现有 `/fonts/file` 注册给它 |
| 什么时候值得上 | **做花字 A 档时必须考虑**（CSS 近似不了多层描边/发光）；只做动画的话，CSS 能把缩放/位移/透明度/裁切都近似得不错 |

### 16.1 以后打本地安装包能不能用（结论：能，本来就适合离线）

JASSUB 不需要联网，自包含三样东西：`jassub-worker.js`、`jassub-worker.wasm`、字体文件。**只要这三样跟安装包一起发、走本地路径，就能离线跑。**

| 事项 | 怎么做 |
| --- | --- |
| 资产打包 | Vite 用 `?url` 导入 worker/wasm，构建后进 `apps/web/dist`，由现有 FastAPI 静态伺服 —— 不碰 CDN |
| 关键开关 | 显式传 `workerUrl` / `legacyWorkerUrl` 指向本地路径（默认值是相对路径，容易在子路由下 404） |
| 字体 | 复用现有 `GET /api/fonts/file?label=`；或把字体也打进安装包，走本地静态目录 |
| Electron / Tauri | 前端走**本地 HTTP**（我们本来就是 FastAPI 起 http，最省事）。别用 `file://` 直接加载 `.wasm`，会撞协议/同源限制 |
| MIME | 静态服务器要给 `.wasm` 返回 `application/wasm`（FastAPI 默认就认；Tauri/Electron 自定义协议要手动配） |
| 加了 CSP 的话 | 需要允许 `wasm-unsafe-eval`，否则 WASM 起不来 |
| 体积 | WASM 约 1~2MB（估），对安装包无压力；也可以按需懒加载，不进首屏 |

**一句话**：这不是"要连外网的云服务"，是一个前端渲染库；本地部署/打包安装包反而是它最舒服的场景。

---

## 十七、落地状态（2026-10-27）

**字体动画 P1 已经做完并真烧进成片**；花字和视频特效还是方案阶段。

| 项 | 状态 | 落在哪 |
| --- | --- | --- |
| 13 个入场动画预设 | ✅ 已完成 | `config/text_animations.json` |
| 时长可调（0.2~0.7s，默认 0.5s） | ✅ 已完成 | `domain/subtitle/animation_spec.py`（`fit_to_line` 夹进"这一行放得下"） |
| 关键帧 → ASS 标签（贝塞尔多段逼近） | ✅ 已完成 | `domain/subtitle/animation_curve.py` + `animation_tags.py` |
| 逐字动画（波浪弹入、跃进） | ✅ 已完成 | 同上（每字一条事件、按比例错开） |
| 接进渲染链路 | ✅ 已完成 | `render/subtitle_animation.py` + `subtitle_track.py` + `ass_writer.py` |
| 前端面板 + 样例预览 | ✅ 已完成 | 仿剪映方块网格 `SubtitleAnimationGrid.tsx`（悬停自动播） |
| 成片预览里也跟着动 | ✅ 已完成 | `AnimatedSubtitlePreview.tsx` + `CompositePhone.tsx` |
| 预设列表接口 | ✅ 已完成 | `GET /api/subtitle-animations` |
| 真渲染验收脚本 | ✅ 已完成 | `scripts/verify_text_animation.py` |
| 花字（A/B 档） | ⬜ 未开始 | 见本文第六节 |
| 视频特效（native/shader/asset） | ⬜ 未开始 | 见本文第八节 |
| 动画按单条字幕绑定 | ✅ 已完成（2026-10-27） | `lines[].animation`；全片 `subtitles.animation` 已废弃，详见 `SUBTITLE_ANIMATION.md` |
| 底框跟随动画 | ⚠️ 已知限制 | 只动文字，底框整行出现（出片提醒） |
| JASSUB 预览一致性 | ✅ 已完成（2026-10-27） | 见本文第十六节 |

### 17.1 JASSUB 预览（已接）

前端「成片预览」里的字幕现在由 **libass（WASM 版 JASSUB）** 画，和出片同一个渲染器：

- 后端新接口 `POST /api/subtitles/preview.ass`：收**未保存的草稿**（字幕行 + 样式 + 动画 + 画布 + 帧率），
  用和出片完全一样的代码（`subtitle_style` / `subtitle_lines_of` / `animation_of` / `build`）生成 ASS 文本，只算不存。
- 前端 `lib/jassubLoader.ts` + `components/editor/SubtitleAssLayer.tsx`：
  懒加载 JASSUB（主包不吃 2MB wasm），把 ASS 交给它按当前时间画；播放中按视频真实 `currentTime` 重画。
- **兜底**：wasm 起不来（或 8 秒没就绪）就退回原来的 DOM 预览，界面不空白。
- 资源全部走 Vite 本地产物（worker/wasm 在 `apps/web/dist/assets`），**不依赖 CDN**，本地安装包可用。

两个纯画布模式的坑（都实测踩过，代码里注释了）：

1. JASSUB 自带的 ResizeObserver 靠视频宽高算尺寸，没有视频时算出 **0×0** 把画面清空 —— 要关掉它、自己设尺寸；
2. **换 track 会把 libass 的帧尺寸重置成 0** —— 每次 `setTrack` 之后必须重新 `_resizeCanvas`，否则整帧空白
   （实测：换完不 resize 就是 0 个不透明像素）。

**验收命令**：

```powershell
.venv\Scripts\python.exe -m pytest                          # 后端全量
cd apps\web; npm run build                                  # 前端构建
.venv\Scripts\python.exe scripts\verify_text_animation.py   # 13 个动画真渲染验收
```

---

## 附录：本次实测命令（可复现）

```powershell
# 1) ASS 动画：造 ASS 后渲 3 秒，抽 3 帧
ffmpeg -f lavfi -i "color=c=black:s=1080x1920:d=3:r=30" -vf "ass=anim.ass" -pix_fmt yuv420p anim.mp4

# 2) 多层叠字 + 同时动画
ffmpeg -f lavfi -i "color=c=black:s=1080x1920:d=3:r=30" -vf "ass=layers.ass" -pix_fmt yuv420p layers.mp4

# 3) 事件数性能（200 行 vs 28000 事件，180 秒）
ffmpeg -f lavfi -i "color=c=black:s=1080x1920:d=180:r=30" -vf "ass=per_char.ass" -c:v libx264 -preset ultrafast per_char.mp4

# 4) 纹理填充文字（零新依赖）
ffmpeg -f lavfi -i "gradients=s=1200x400:c0=0xFF0066:c1=0xFFCC00:n=3" `
       -f lavfi -i "color=c=black@0:s=1200x400,format=rgba" `
       -filter_complex "[1:v]drawtext=fontfile=assets/fonts/SourceHanSansCN-Heavy.otf:text='花字测试':fontsize=150:fontcolor=white:x=(w-text_w)/2:y=(h-text_h)/2,format=gray[m];[0:v][m]alphamerge[out]" `
       -map "[out]" -frames:v 1 -pix_fmt rgba texture_text.png

# 5) GPU 自定义 shader（libplacebo）
ffmpeg -f lavfi -i "testsrc=size=320x240:rate=30:duration=1" -vf "libplacebo=custom_shader_path=invert.hook" -frames:v 5 out.mp4
```

测试产物在 `workspace/tmp_placebo/`（可随时删）。
