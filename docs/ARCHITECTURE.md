# Cut 架构（当前代码版）

> 目的：新人 5 分钟知道**东西在哪、每块干什么、改哪**。
> 原则：**只写当前代码里真实存在的结构和行为**；不抄历史方案（旧 TECH_DESIGN 里已失效的选型、固定命令模板都不算架构事实）。
> 事实源优先级：**代码 > AGENTS 定案 > HANDOFF_2026-11 > 本文件**。本文件随代码改，改结构时顺手更新。

---

## 0. 30 秒版本

- 这是一个**本地桌面工具**：FastAPI 后端 + React 前端（浏览器打开 `http://127.0.0.1:8000`，
  `启动.bat` 一键起）。
- 干的事：在**已有口播成片**里，帧级换掉空镜、重建字幕、加特效/音频；**不做**从零生成视频。
- 服务器端三层：`api` 收请求 → `domain` 业务规则 → `infra` 具体实现（FFmpeg / ffprobe / 文件 / 模型）。
- 唯一真相源是**工程 JSON 里的时间轴**（`workspace/projects/<id>/project.json`），
  预览、出片、检测、配镜都围着它转。
- 入门阅读顺序：本文件 → `README.md`（怎么跑）→ `AGENTS.md`（规矩+定案）→
  `docs/INDEX.md`（文档地图）→ `docs/DECISIONS.md`（定案事实/默认开关/no-go）→
  `docs/archive/handoff/HANDOFF_2026-11.md（历史交接）`（当前进度）→ `docs/ACCEPTANCE_CHECKLIST_2026-11-13.md`（默认开关/验收）。

---

## 1. 分层与依赖方向

### 1.1 后端（`apps/server`）

```
请求
 └── api/        只做参数校验 + 转发 + 任务编排（不写业务规则）
      └── domain/    业务规则：时间轴、施工单、字幕、配镜、检测
           └── infra/      具体实现：FFmpeg 滤镜图/执行、ffprobe、文件仓库、模型调用
```

- **依赖方向单向**：`api → domain → infra（只依赖接口）`，具体实现由 `api/app.py` 在启动时装配
  （`app.state.probe` / `app.state.library_factory` / `app.state.renderer` … 都是接口）。
  `domain` 里不许 `import` 具体 `infra` 实现。
- 例外/说明：`domain` 内部子包之间可以互相用（`render` 用 `timeline`/`subtitle`），同层不算跨层。
- 接口示例（在 `domain/render/assets.py` 定义，`infra/media/*` 实现）：
  `MediaProbe`、`AssetResolver`、`FontProvider`；渲染器接口在 `domain/render/service.py`
  （`Renderer`）、`domain/render/effect_renderer.py`（`EffectFrameSource`）。

### 1.2 前端（`apps/web/src`）

```
router/pages ──> components ──> hooks ──> lib/api
                       └──────> preview/gl（WebGL2 渲染器）
```

- `pages/`：5 个页面（首页/素材库/分析/自动出片/手动精修）。
- `components/`：按页面/领域分目录（`editor` 最大）；只做展示与交互。
- `hooks/`：取数、任务轮询、编辑状态（`useEditor`、`useJob`、`usePreviewAss`…）。
- `lib/`：纯逻辑/工具（帧换算、字幕模型、时间轴模型、ASS 加载、下载…），不直接渲染。
- `preview/gl/`：WebGL2 特效/花字渲染器（`effectGlRenderer`、`huaziGlRenderer`、`flags`）。
- `api/`：HTTP 客户端 + 类型定义；不写业务规则。

### 1.3 其它目录

| 目录 | 角色 |
| --- | --- |
| `packaging/` | 打包/安装包：stage 组装、full ffmpeg、干净环境验收（`.ps1`） |
| `scripts/` | 工具与验证脚本（`bench/` 基准、导入贴图、检查、清理缓存），**不是产品代码** |
| `tests/` | 172 个测试文件（pytest，收集 2163 条用例）；`tests/test_architecture.py` 是架构守卫 |
| `config/` | 配置：`app.json`（路径/模型/开关）、`style.json`、`text_animations.json`、`text_effects.json`、`huazi_styles.json`、`projects.json` |
| `workspace/` | 运行数据（**不进 git**）：`projects/` 工程、`library/` 素材、`output/` 成片、`cache/` 派生缓存、`assets/` 贴图序列 |
| `docs/` | 文档；唯一入口是 `docs/INDEX.md`（当前状态见 HANDOFF_2026-11、定案见 DECISIONS） |

### 1.4 精简目录树

```
apps/server/
├─ api/                 路由（routes_*.py）+ 编排（*_pipeline / apply_flow / *_support）+ schemas
│  └─ app.py            装配：config / 仓库 / 探测 / 渲染器 / 后台任务 / 挂路由
├─ domain/
│  ├─ timeline/         models / timecode / segment / validator / fps_convert
│  ├─ render/           施工单 models、plan_from_timeline、service、sources、rules、字幕/空镜/BGM/特效施工单
│  ├─ subtitle/         字幕样式 spec / ASS 生成 / 动画预设 / 花字风格
│  ├─ video/            检测、配镜、文案、计划、区间、素材库、ASR 文案
│  └─ project/          工程记录模型 + Repository 接口
└─ infra/
   ├─ media/            ffprobe 探测、素材库、预览代理、缩略图、波形
   ├─ render/           graph（滤镜图）、runner（跑 ffmpeg）、特效烘焙/GPU、编码器、段缓存
   ├─ project/          JSON 工程仓库、manifest、history、缓存 GC
   ├─ video/            模型调用/缓存：检测、分类、计划缓存、读字幕
   ├─ subtitle/         逐行量样式（像素级）
   ├─ asr/              MiMo ASR 客户端
   └─ jianying/         读剪映草稿（密码/解密/取字幕样式）

apps/web/src/
├─ pages/               Home / Library / Analyze / Auto / Editor
├─ components/          editor(87) / analyze / auto / library / home / ui
├─ hooks/               useEditor / useJob / useProject / usePreviewAss / usePlanActions …
├─ lib/                 timeline 模型、字幕模型、帧换算、jassubLoader、textAnimation …
├─ preview/gl/          WebGL2 渲染器 + flags
└─ api/                 client.ts、mediaUrls、types*.ts
```

---

## 2. 核心数据流

### 2.1 主链（工程 → 出片）

```
编辑/保存
  └─ workspace/projects/<id>/project.json
       │  Timeline（唯一真相源：base / brolls / subtitles / audio_tracks / canvas / fps）
       ▼
检测 & 配镜（时间基准 = 源片帧）
  routes_match → matching_pipeline：detect_pipeline（镜头/旧空镜区间）
               → 读源片文案（OCR）→ 打标 → 云端模型配镜 → 分镜计划 plan（源帧）
       │  缓存：detection_cache / plan_cache / video_scripts.json / reuse_history
       ▼
采纳（两个入口，写回时间轴）
  routes_apply（整份计划） / routes_intervals（手动区间）
       └─ apply_flow → apply_plan（plan→brolls，源帧→工程帧 fps_convert）
                    → apply_subtitles（保留/重建字幕，量行样式）
                    → apply_materials（素材合法性/循环校验）
       ▼
出片
  routes_render（同步整片/分段） 或 routes_export_job（后台任务）
       └─ domain/render/service.render_project
            ├─ plan_from_timeline：Timeline → RenderPlan（施工单）
            ├─ service_effects：整行特效烘焙（effect_bake / CPU / gold 批处理）
            ├─ infra/render/graph.build_graph：RenderPlan → ffmpeg filter_complex
            └─ infra/render/runner：执行 ffmpeg（进度/取消/回退）→ output.mp4
```

要点：
- 分段出片不走 `-ss` 另写一套：`domain/timeline/segment.crop_timeline` 先裁时间轴重基，
  再走**同一条** `render_project` 路；`infra/render/fast_seek` 只负责输入侧快进（默认开）。
- 后台任务统一走 `infra/jobs.JobManager`（进程内单队列）；前端 `hooks/useJob` 轮询 `/jobs/{id}`。

### 2.2 两套帧率（最容易踩的坑）

| 数据 | 用什么帧 | 在哪 |
| --- | --- | --- |
| 检测/OCR/配镜计划 | **源片帧**（对着源视频算） | `api/matching_pipeline._source` 用源 fps；plan 里 `fps=源fps` |
| 时间轴/字幕/空镜/overlay/ASS | **工程帧** | `Timeline.fps`（新建=30） |
| 换算边界（只在这三处） | — | ① 采纳：`api/apply_flow` 用 `domain/timeline/fps_convert.plan_at_fps`；② 字幕生成：`api/apply_subtitles` 用 `script_at_fps`；③ 渲染：`infra/render/graph._base_trim_frames` 把工程帧换回源帧 trim |

- `Timeline.base.source_fps` 记源片帧率；旧工程缺这个字段 ⇒ 按「源 fps == 工程 fps」处理（行为不变）。
- 改帧率相关代码前先读 `fps_convert.py` 顶部注释 + `tests/test_apply_source_fps.py`。

### 2.3 预览链（编辑时）

```
工程 JSON（timeline）
  ├─ 源片/空镜：useFilmPlayback → <video>（代理：preview_proxy 540/720/1080；1080p H.264 直通源文件）
  │                proxy_prewarm 打开工程时后台预热
  ├─ 字幕：usePreviewAss → POST /api/subtitles/preview.ass（preview_subtitles：草稿→ASS，只算不存）
  │          → JASSUB（libass WASM，SubtitleAssLayer）→ 失败退回 DOM 预览
  ├─ 整行特效：preview_effects（effects_of）→ routes_effect_frames 取烘焙 PNG
  │          → SubtitleEffectLayer：WebGL2（preview/gl/effectGlRenderer）或 2D
  └─ 花字：preview_huazi → SubtitleHuaziLayer：WebGL2（huaziGlRenderer）或 2D 图
```

- GL 开关唯一真源 `preview/gl/flags.ts`：默认 **auto**，`?gpuEffects=off/on` 可临时覆盖。
- 预览固定 30fps（`api/preview_effects.PREVIEW_FPS`），出片仍按工程 fps。

### 2.4 存储与缓存

- 工程：`workspace/projects/<id>/project.json` + `manifest.json`（引用/缓存清单）+ 历史版本目录。
- 素材库：`workspace/library/<项目>/<分类>/...`；画像/索引在 `workspace/*.json`。
- 派生缓存：`workspace/cache/{effect,huazi,preview_proxy,segment}` 等，按 manifest 引用做 GC
  （`infra/project/cache_gc.py`、`scripts/prune_caches.py`）。
- 缓存都**可重建**；`时间轴 JSON` 里绝不写缓存路径（AGENTS §3.3）。

---

## 3. 关键模块职责

### 3.1 `domain/render`（时间轴 → 施工单 → 出片编排，渲染的业务核心）

| 文件 | 职责 |
| --- | --- |
| `models.py` | 施工单数据结构：RenderPlan / BaseSpec / BrollSpec / AssSpec / 特效/花字 overlay / Canvas / Material |
| `plan_from_timeline.py` | **时间轴 → RenderPlan**（只在这里读时间轴、查素材、量提示；不含 ffmpeg） |
| `service.py` | 出片编排：plan → 烘焙特效 → build_graph → runner；整片/分段共用 |
| `service_effects.py` | 判断/准备/烘焙整行特效，按后端（CPU / gold 批处理）选择 |
| `sources.py` | `apply_source`：选源片、定画布/时长/工程帧率（不再改工程 fps） |
| `rules.py` | 不支持设置的拦截、PlanWarning |
| `subtitle_track.py` / `subtitle_overlays.py` / `plan_bgm.py` | 字幕 ASS、贴图/花字/特效 overlay、BGM 施工单 |
| `effect_models/layout.py` / `effect_renderer.py` | 整行特效参数/布局 + 帧来源接口 |
| `subtitle_animation/huazi_*.py` / `overlay_*.py` | 动画/花字/角标相关的施工单转换与检查 |

### 3.2 `domain/subtitle`（字幕样式与 ASS）/ `domain/timeline` / `domain/video`

- `subtitle/`：`style.py`/`style_spec.py`/`style_template.py`（样式定义与 RGB→ASS）、
  `ass_writer.py`/`ass_animated.py`/`ass_*.py`（ASS 生成）、`animation_*`（动画预设/曲线/粒子/标签）、
  `huazi_style*.py`（花字风格）、`metrics/text_width`（字宽）。
- `timeline/`：`models.py`（Timeline 数据模型）、`timecode.py`（帧↔秒，**唯一换算入口**）、
  `segment.py`（分段裁剪重基）、`validator.py`（区间/时长校验）、`fps_convert.py`（源帧↔工程帧）。
- `video/`：`detector.py`（检测编排）、`matching.py`（配镜编排）、`retrieval*`/`score.py`（素材检索打分）、
  `plan.py`（分镜计划结构/合并）、`script.py`/`subtitle_plan.py`/`subtitle_reflow.py`（文案与台词行）、
  `apply_plan.py`（计划→brolls）、`intervals.py`（手动区间）、`materials/library/project*.py`（素材/项目规则）。

### 3.3 `infra/render`（具体干活的渲染层）

| 文件/组 | 职责 |
| --- | --- |
| `graph.py` | 时间轴/施工单 → FFmpeg 滤镜图；base trim、fps 归一化、overlay enable；
长命令写 `-/filter_complex <文件>` |
| `runner.py` | 真跑 ffmpeg：进度解析、超时、fast_seek 失败回退、写文件 |
| `encoder.py` / `audio.py` / `fast_seek.py` | 编码器探测；音频链（loudnorm/BGM/duck）；输入侧 `-ss` 计算 |
| `effect_cpu.py` / `gold_effect.py` / `snow_effect.py` | 整行特效的 CPU 实现（默认/回退，像素基准） |
| `effect_bake.py(+_worker)` / `effect_preview_queue.py` | 烘焙器（逐帧 RGBA + 定格图）、后台队列 |
| `gpu_*.py` / `effect_gpu_*.py` / `gpu_gold_batch.py` | libplacebo/Vulkan 实验与 gold 整段批处理（预览始终 CPU） |
| `huazi_*` / `effect_*` / `overlays.py` / `textures.py` | 花字/特效贴图/角标资源与渲染 |
| `segment_cache.py` | 分段渲染缓存（版本化 + LRU/GC） |
| `font_metrics.py`/`fonts.py` | 字体度量与字体文件 |
| `footprint` | `domain/render/service.py::Renderer` 接口的实现注册点 |

### 3.4 `infra/project` / `infra/media` / `infra/video` / 其它

- `project/`：`files.py`（**JSON 文件仓库**，不是数据库）、`layout.py`（workspace 目录布局）、
  `manifest.py`（缓存引用/成片版本）、`history.py`（版本快照）、`cache_gc/budget/tiers/junk.py`。
- `media/`：`probe.py`/`details.py`/`models.py`（ffprobe）、`library.py`（素材库文件）、
  `preview_proxy.py`（540/720/1080 代理，1080 直通）、`proxy_prewarm.py`、`thumb_cache.py`、`waveform.py`。
- `video/`：`vision.py`（多模态调用）、`caption_track.py`（逐帧找字幕换字点）、`classify*`、
  `detection_store.py`/`plan_cache.py`/`script_reader.py`/`matching_cache.py`/`reuse.py`。
- `subtitle/`：`line_measure.py`/`style_measure.py`/`measure_cache.py`（逐行量样式）、`text_*`（颜色/描边/区域）、`font_match.py`。
- `asr/`：MiMo ASR 客户端 + 音频切片；`jianying/`：解密/读取剪映草稿（样式参考）。
- `jobs.py`：进程内任务队列；`config.py`：配置加载（env > config/app.json > 默认）。

### 3.5 `api/`（按资源分组）

| 文件 | 资源/职责 |
| --- | --- |
| `routes.py` | 工程 CRUD、时间轴保存、历史版本、源片设置 |
| `routes_match.py` / `matching_pipeline.py` | 检测+配镜任务（`/match`、`/detect`）+ `/jobs/{id}` |
| `routes_plan.py` / `routes_apply.py` / `routes_intervals.py` | 读最近方案、采纳计划、手写空镜区间 |
| `routes_render.py` / `routes_export_job.py` / `routes_export.py` | 同步整片/分段出片、后台一键出片任务、导出设置/预检 |
| `routes_media.py` / `routes_assets.py` / `routes_library.py` / `routes_materials.py` | 媒体文件/源片上传、素材库页面、素材写入/回收站 |
| `routes_subtitles.py` / `routes_asr.py` / `routes_animations.py` / `routes_huazi.py` | 字幕预览/重建/量样式/SRT、ASR 校对、动画与花字目录 |
| `routes_effect_frames.py` / `preview_effects.py` / `preview_subtitles.py` | 预览帧地址、特效查询、草稿 ASS |
| `routes_settings.py` / `routes_fonts.py` / `routes_catalog.py` | 本机设置、字体、分类目录 |
| 协作模块 | `apply_flow`（采纳编排）、`apply_support`（落盘上下文）、`apply_materials`、`apply_subtitles`、`export_support`、`stage_support`（上传预识别）、`match_inputs`、`match_cache_key`、`detection_cache`、`preview_effect_cache`、`web.py`（伺服前端 dist） |

### 3.6 `web/`（按页面/领域）

- `pages/`：`HomePage`（工程列表/新建上传）、`LibraryPage`（素材库）、`AnalyzePage`（检测+配镜+选方案）、
  `AutoPage`（一键出片）、`EditorPage`（手动精修：时间轴/字幕/素材/导出）。
- `components/editor/`（87 个文件，按主题分）：
  时间轴（`TimelineStrip`/`Timeline*Lane`/`timelineViewport`/`stripModel`）、
  播放（`CompositePhone`/`VideoStage`/`useFilmPlayback`）、
  字幕（`SubtitlePanel`/`SubtitleAssLayer`/`SubtitleEffectLayer`/`SubtitleHuaziLayer`/`subtitleModel`）、
  素材（`MaterialPanel`/`MaterialPicker*`）、导出（`ExportDialog`/`ExportForm`/`exportModel`/`useExportRunner`）、
  区间/撤销（`useIntervalEditor`/`intervalModel`/`useSubtitleHistory`）。
- `hooks/`：`useEditor`（编辑状态根）、`useJob`/`useAnalysisJob`、`useProject(s)`、`usePreviewAss`、`usePlanActions`。
- `lib/`：`timeline.ts`（空时间轴/保存）、`frameTimecode.ts`、`subtitleStyle.ts`、`textAnimation.ts`、
  `jassubLoader.ts`、`animFrameLayer.ts`、`renderRevision.ts`。
- `preview/gl/`：`flags.ts`（开关/探测）、`effectGlRenderer.ts`、`huaziGlRenderer.ts`、`shader.ts`、`context.ts`。
- `api/`：`client.ts`（主客户端）、`mediaUrls.ts`（代理档位→URL）、`types*.ts`。

---

## 4. 改哪里（常见任务路由）

| 想改… | 先看这些文件 |
| --- | --- |
| 加/改 API | `api/routes_*.py` + `api/schemas*.py`；前端 `apps/web/src/api/client.ts` + `types*.ts`；路由在 `apps/server/api/app.py` 的 `_include_routers` 注册 |
| 时间轴字段/工程格式 | `domain/timeline/models.py`、`infra/project/files.py`（JSON 仓库/迁移）、`api/routes.py`；前端 `lib/timeline.ts`、`api/typesProject.ts` |
| 选源片/画布/帧率 | `domain/render/sources.py`、`domain/timeline/fps_convert.py`、`api/routes.py`（`/source`）、前端 `UploadDropzone` |
| 检测（旧空镜区间） | `domain/video/detector.py` + `infra/video/{shots,caption_track,vision,classify}.py`、`api/detect_pipeline.py` |
| 配镜（选素材/打分/计划） | `domain/video/{matching,retrieval*,score,plan}.py`、`api/matching_pipeline.py` + `match_inputs` + `match_cache_key` |
| 采纳（写回时间轴） | `api/apply_flow.py`、`api/apply_support.py`、`domain/video/apply_plan.py`、`api/routes_apply.py` / `routes_intervals.py` |
| 字幕生成/断句/重排 | `domain/video/subtitle_plan.py`、`subtitle_reflow.py`、`api/apply_subtitles.py`、`domain/subtitle/ass_writer.py` |
| 字幕样式/字体 | `domain/subtitle/{style,style_spec,style_template}.py`、`infra/subtitle/{line_measure,style_measure}.py`；前端 `components/editor/SubtitleStylePanel.tsx` |
| 字幕动画预设 | `domain/subtitle/animation_presets.py`(+`_io`)、`config/text_animations.json`、`ass_animated.py`；前端 `SubtitleAnimationPanel`/`lib/textAnimation.ts` |
| 花字 | `domain/subtitle/huazi_style*.py`、`config/huazi_styles.json`、`infra/render/huazi_*`；前端 `SubtitleHuaziPanel`/`SubtitleHuaziLayer` |
| 整行特效 | `domain/render/{effect_models,effect_layout}.py`、`infra/render/{effect_cpu,effect_bake}.py`、`config/text_effects.json`；前端 `SubtitleEffectLayer` |
| 导出/成片参数 | `infra/render/{runner,encoder,audio}.py`、`api/export_support.py`、`domain/render/service.py`；前端 `ExportForm`/`exportModel` |
| 分段渲染/缓存 | `domain/timeline/segment.py`、`infra/render/segment_cache.py`、`api/routes_render.py`；清理 `scripts/prune_caches.py` |
| 预览画质/代理 | `infra/media/preview_proxy.py`、`proxy_prewarm.py`、`api/routes_media.py`；前端 `api/mediaUrls.ts`、`components/editor/previewQuality.ts` |
| 预览性能/GL | `api/preview_subtitles.py`、`preview_effects.py`、`preview_effect_cache.py`、`web/src/preview/gl/*`、`lib/jassubLoader.ts` |
| UI 交互/页面 | `web/src/pages/*`、`components/<页面或 editor>/*`；样式/组件规范见 `docs/UI_STANDARD.md`，页面用法见 `docs/specs/UI_GUIDE.md` |
| 打包/安装包 | `packaging/*.ps1`（stage/ffmpeg/launcher/installer/clean-env） |
| 跑测试/架构守卫 | `pytest -m "not render"`（快）、`pytest -m render`（真渲染）、`tests/test_architecture.py`（依赖/行数守卫） |

---

## 5. 不可破坏的约束（详见 `AGENTS.md`，这里只给指针）

- **已定案事实表**：AGENTS §6（空镜完全替换、新字幕直接放、总时长不变、半开区间、数字人一期不做、
  画布默认源片尺寸…）。这些**不许再问、不许改**；汇总副本 + 默认开关 + no-go 见 `docs/DECISIONS.md`。
- **时间表示法**：内部一律帧号 `int`，秒只在 UI/FFmpeg 边界换算；换算只走
  `domain/timeline/timecode.py` 的 `frame_to_sec`/`sec_to_frame`；帧率用 `Fraction`
  （29.97 用 float 会漂）。
- **时间轴是唯一真相源**：不要另存一份画面/字幕状态；缓存只是派生数据，可重建。
- **覆盖式**：空镜整段盖住旧画面、旧字幕物理消失、音轨不重算 ⇒ 总时长不变。
- **ASS 颜色是 BGR**（`&HAABBGGRR`）；**`amix` 必须 `normalize=0`**。
- **依赖方向**：`api → domain → infra(接口)`；不许跨层直接 import 实现。
- **代码规模**：文件 ≤400 行（300 建议线）、函数 ≤40 行、缩进 ≤3 层（前端组件/hook 有例外，见 AGENTS §2.2）。
- **`.scratch/` 是临时目录**（gitignore），不许当仓库资产/文档依据。

---

## 6. 当前能力与默认开关（一句话 + 指针）

- 默认开关（画质默认 540p、预览 30fps、WebGL2 auto、gold 批处理开、`-ss` 开、
  预览查询缓存开、COOP 关、新工程 30fps、1080p 直通）：**以 `docs/DECISIONS.md` §3 和
  `docs/ACCEPTANCE_CHECKLIST_2026-11-13.md` §1 为准**（每项含关闭方式）。
  文档总入口是 `docs/INDEX.md`。
- 能力边界：模式 A（换旧空镜）完整可用；模式 B/C、数字人一期不做；
  30/60 分钟长片不做（10 分钟已压测）；雪花/花字出片端 GPU 已判 no-go（gold 批处理默认开）。
- 当前进度/未做：`docs/archive/handoff/HANDOFF_2026-11.md（历史交接）`（最新结论在 §11 之后）+ `docs/DECISIONS.md` §7。
- 环境与实测：`docs/specs/ENV_VERIFIED.md`。

---

## 7. 新人第一小时建议

1. 起服务：`启动.bat`（或 `uvicorn server.api.web:create_web_app --factory --port 8000 --app-dir apps`）。
2. 跑测试：`.venv\Scripts\python.exe -m pytest -m "not render" -q`。
3. 打开真工程：`workspace/projects/prj_eb177c7f378c/project.json`，对照本文件 §2 走一遍主链。
4. 改一个小地方（比如字幕默认字号）验证流程：`domain/subtitle/style_template.py` → 预览 → 出片。
5. 动手前读 `AGENTS.md` 第六节（定案事实）、`docs/DECISIONS.md` 和本文 §5（约束），改完先跑测试再汇报。
