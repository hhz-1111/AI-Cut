# 预览架构（PREVIEW_ARCHITECTURE，现状册）

> 2026-11-13 整理。这是**编辑器预览链路的现状说明**（不是计划/不是历史）。
> 事实源优先级：**代码 > `docs/DECISIONS.md` > 本文 > `docs/archive/`**。
> 数字都标了来源；查不到代码依据的标「需确认」。
> 旧文档已由 Lead 归档：`docs/archive/handoff/HANDOFF_PREVIEW_SINGLE_PLAYER.md`、
> `docs/archive/handoff/HANDOFF_TIMELINE_PREVIEW_AXIS.md` 等（其余预览/GPU 旧文档归档后路径以
> `docs/INDEX.md` 为准）。本文只留结论，不重复历史推导。
> 相关手册：总架构 `docs/ARCHITECTURE.md §2.3`、GPU 细节 `docs/GPU_EFFECTS_HANDBOOK.md §5`、
> 默认开关 `docs/DECISIONS.md §3`、查询缓存 `docs/INCREMENTAL_EDIT_DESIGN.md §9`。

## 0. 一句话

编辑器预览 = **一个主播放器（源片 `<video>`，带声音、当时钟）** + 叠在它上面的 **4 类字幕/特效画布层 + 1 层 DOM 兜底**
（JASSUB 字幕 / 花字 / 整行特效 / 粒子贴图 / DOM 字幕兜底），**不碰出片**；后端只提供 ASS 文本、
烘焙帧地址和 GL 材料，前端按播放头合成。预览固定 **30fps**，出片仍按工程 fps。

## 1. 端到端数据流

```
编辑器状态（草稿 timeline，未保存也能预览）
   │  body: subtitles/style/canvas/fps/playhead_sec
   ▼
POST /api/subtitles/preview.ass?gl=1&quality=540      routes_subtitles.py:38-41
   │  后端：subtitle_lines_of / subtitle_style / 动画/花字解析 → ASS 文本（只算不存）
   │        整行特效(可缺) / 花字(可缺) / 贴图 / GL 材料地址
   ▼
usePreviewAss（150ms 防抖；pending 时 1.2s 后重拉）  usePreviewAss.ts:13,15,54,68-71
   │  返回：ass / textures / huazi / effects / effectsPending / huaziPending
   ▼
CompositePhone 合成（唯一播放器）                    CompositePhone.tsx:214-339
```

- `preview.ass` 不写工程、不碰时间轴；花字行**不进 ASS**（否则和花字图重影），栅格器不可用时才退回 ASS 普通文字
  （`preview_subtitles.py:1-12`）。
- 前端失败回退：接口挂了 → `ass=null`，预览退回 DOM 字幕（`usePreviewAss.ts:73-76`）。
- 整行特效/花字**预览不现烘**：`effects_of` 只查缓存，没烘过的行踢后台任务、这一轮先留在 ASS/2D，前端
  `pending` 后 1.2s 重拉；原因写在 `preview_effects.py:35`（"一行 1080p 要十几秒，前端早 abort 了"）。
- 切画质时旧档烘焙帧立即隐藏、等新档返回（`usePreviewAss.ts:85-88`）。

## 2. 单播放器与播放状态

- **唯一主播放器**：`CompositePhone` 的源片 `<video>` 挂 `film.videoRef` + `film.events`，**不静音**，是
  时间轴和预览共用的时钟（`CompositePhone.tsx:217-229`；`useFilmPlayback.ts:1-3`）。
  旧的「左原片 / 中新素材 / 右成片」三屏已删（`docs/archive/handoff/HANDOFF_PREVIEW_SINGLE_PLAYER.md`）。
- 段逻辑：已替换段播 b-roll（`muted`；`brollList` = 当前段 + 预载下一条，`visibleSrc` 双缓冲 + opacity 过渡，
  `CompositePhone.tsx:113-124,230-256`）；保留原片段只显示源片；还没选素材时源片照常挂载，只盖一层「待选素材」提示
  （`CompositePhone.tsx:261-267`）。
- `useFilmPlayback` 对外接口（`useFilmPlayback.ts:8-38`）：
  `currentSec`（播放头）/ `previewSec`（预览轴帧，null=跟播放头）/ `displaySec = previewSec ?? currentSec`；
  `seekPreview/commitPreview/clearPreview`（只动画面，不动播放头；点击才转正）；`playRange`（播一段就停）；
  `liveTimelineSec()`（播放中读视频真实 `currentTime` 换算时间轴秒）；播放中写 state 限到 30Hz（`:51`），
  避免 60Hz 全树渲染。

## 3. 时间轴预览轴（悬停预览）

- 默认开；`Shift+P` 或时间轴右上角眼睛按钮切换；记忆在 `localStorage.cut.timeline.previewAxis`（`'0'`=关）
  （`EditorLeftColumn.tsx:25`、`TimelineHead.tsx:118`、`useTimelineShortcuts.ts:85`）。
- 鼠标在时间轴移动：黄色预览线 + 顶部时间气泡跟随，**播放头不动**；鼠标离开 → 黄线消失、画面回播放头。
- 实现：`TimelineStrip` 内 `schedulePreview` 用 rAF 节流、只在帧号变化时发 `onPreviewFrame`（`TimelineStrip.tsx:174-181`），
  `EditorLeftColumn.tsx:247` 接到 `useFilmPlayback.seekPreview`；播放/拖动块/拖播放头时让路，松手/暂停恢复。
- 点击预览轴 = `commitPreview`（播放头落到黄线）；`Ctrl+B` 拆分：黄线开且鼠标在时间轴上按黄线拆，否则按播放头
  （`docs/archive/handoff/HANDOFF_TIMELINE_PREVIEW_AXIS.md`）。
- 历史口径：主预览 seek 曾有 **80~120ms 节流**（同上交接）；现在代码是 rAF 节流，未见固定 80~120ms 常量——**需确认**是否还保留该延迟目标。

## 4. 合成层（DOM 顺序 = 叠放顺序，CSS `z-index` 只用于个别层）

`CompositePhone` 内部的真实顺序（`CompositePhone.tsx:214-339`）：

| # | 层 | 实现 | 画布/尺寸 | 触发条件 |
| --- | --- | --- | --- | --- |
| 1 | 源片视频 | `<video>`（主时钟/声音）| 手机内 100% | 始终 |
| 2 | b-roll 视频（当前段 + 预载下一条）| `<video muted>` × `brollList` | 手机内 100% | 有替换段素材时；`visibleSrc` 双缓冲 + opacity 过渡 |
| 3 | 封面 | `.ed-phone-poster` 背景图 | 手机内 100% | b-roll 未 ready 时（`z-index:1`，`editor.css:57`）|
| 4 | 待选素材提示 | `.ed-phone-keep` | 手机内 100% | `composite.missing` |
| 5 | JASSUB 字幕 | `SubtitleAssLayer`（libass WASM）| 渲染缓冲 **540×960**（`SubtitleAssLayer.tsx:64-65`）| 已替换段 + 有 ASS + JASSUB 可用 |
| 6 | 花字 | `SubtitleHuaziLayer`（GL 或 2D 图）| 2D 缓冲 **540×960**（`SubtitleHuaziLayer.tsx:36-37`）| 有花字 item |
| 7 | 整行特效（gold/snow）| `SubtitleEffectLayer`（GL 或 2D 帧）| 2D 缓冲 **540×960**（`SubtitleEffectLayer.tsx:35-36`）| 有整行特效 item |
| 8 | 粒子贴图（金粉/冰雪逐字）| `SubtitleTextureLayer` | 2D 缓冲 **540×960**（`SubtitleTextureLayer.tsx:18-19`，`.ed-tex-canvas{z-index:4}` `editor.css:43`）| 有贴图 placements |
| 9 | DOM 字幕兜底 | `AnimatedSubtitlePreview` / `SubtitlePreviewText` | DOM/CSS | JASSUB 失败或没有 ASS、且不是整行特效行 |

- 每层独立 canvas、各自 rAF 循环、只按"内容/时间变了"重画；JASSUB 播放中最小重画间隔 **1/30s**
  （`SubtitleAssLayer.tsx:67-68`），`READY_TIMEOUT_MS = 8000` 后才回 DOM（`:69-70`）。
- 花字/整行特效的 GL 变体：GL canvas 只负责该层，输出 blit 到 540×960 视图层，不改 DOM 结构（§7）。
- 图层"一行只走一边"：GL 画过的行会从 2D 通道剔掉，同一行不会一半 GL 一半 2D（`effectGlRenderer.ts:7`）。

## 5. 三档画质与代理

- 三档：**540 流畅 / 720 清晰 / 1080 原画质**（用户 2026-11-13 定，`api/mediaUrls.ts:5-8`）；默认 540。
  切换入口：**时间轴工具条**下拉（选项：流畅/清晰/原画质）/ URL `?previewQuality=`（`docs/DECISIONS.md §3`）。
- 预览烘焙画布：`_preview_canvas`（`api/preview_effects.py:178-195`）——1080 = **工程画布原尺寸**（和出片同源）；
  540/720 只缩不放大（工程本身更小就保持），宽按比例取整后偶数化。
- 视频代理（`apps/server/infra/media/preview_proxy.py:25-41`）：540p/720p 按高度缩 + 短 GOP；**1080p 不缩**，
  浏览器能解（H.264/8bit）就**直通源文件、0 落盘**，解不了才转兼容代理；兼容代理源高 > **1920** 才降
  （`MAX_FALLBACK_HEIGHT`，`:41,106-107`；路由逻辑 `routes_media.py:152-156`）。
- 打开工程会后台预热当前档位代理；1080p 能直通的不排队（`routes_media.py:112-131`）。
- 缓存 tier：1080p-fallback(2) → 720p(1) → 540p(0)，回收先删高档（`infra/project/cache_tiers.py:16`、
  `cache_budget.py:8,198`）。
- 注意：低层 `proxy_of(profile=1080p)` 对解不了的源仍会转码，这是内部回退行为；**产品路由**对可播源的 1080p
  是直通、0 新缓存文件（`docs/GPU_EFFECTS_HANDBOOK.md §5.4`，别把内部函数行为当产品缺陷）。
- 规模参考：540 代理约 **66.8MB**（`docs/DECISIONS.md §5`）；单个 57.84s 工程 540p 代理实测 5.7MB
  （`docs/archive/preview/PREVIEW_AUDIO.md §3.1`，该文件归档后以 INDEX 为准）。

## 6. 预览 30fps

- 常量：`PREVIEW_FPS = 30`、`PREVIEW_RATE = Fraction(30,1)`（`api/preview_effects.py:22-23`）。
  来源是用户 2026-11-13 指令：动画/特效预览统一 30fps，**导出仍按工程 fps**（`preview_effects.py:8-11`）。
- 用在哪：
  1. 整行特效/花字动画的烘焙帧率（`_samples` / `_huazi_preview_spec` 把工程帧换算到 30fps：
     `start30 = round(start_sec*30)`、`line30`、`anim30`，`preview_subtitles.py:198-208`；`preview_effects.py:127-129`）。
  2. 返回数据里的 `anim.fps=30`（`preview_effects.py:162`、`preview_subtitles.py:280-284`）。
  3. 前端 JASSUB 重画间隔 1/30（`SubtitleAssLayer.tsx:68`）。
- 换算口径：**秒不变**，只是把工程帧按工程 fps 换成秒，再乘 30 得预览帧；`start_sec/end_sec` 始终按工程 fps
  （`preview_subtitles.py:198-208,263-284`）。出片/时间轴/ASS 仍是工程帧（`docs/ARCHITECTURE.md §2.2-2.3`）。
- 为什么 30：用户 2026-11-13 指令（`preview_effects.py:8-11`），且与 JASSUB 重画频率（1/30）一致；
  **没做过 30 vs 60 的对比测试**（需确认是否有性能依据，当前只按指令执行）。

## 7. WebGL2（默认 auto，失败回 2D）

- **唯一开关真源** `apps/web/src/preview/gl/flags.ts`（`flags.ts:1-13`）：默认 **auto**；
  优先级 **URL `?gpuEffects=` > localStorage `gpuEffects` > auto**；`on/off/auto` 大小写不敏感、非法值当没写；
  URL 覆盖不写 localStorage。`webgl2Available()` **只缓存成功**（失败下次重试，`:21-22,50-64`）。
- 渲染器（前端）：
  - `preview/gl/effectGlRenderer.ts`：整行特效 snow 材质 + 粒子复合，GL canvas 视图 **540×960**（`:20-21`），
    实际渲染分辨率 = 后端烘焙小画布 ROI（如 203×360，`:5`），再全屏 blit 放大（翻 Y、预乘 alpha、零回读）。
  - `preview/gl/huaziGlRenderer.ts`：动画花字逐 quad，`VIEW 540×960`（`:19-20`），末帧/定格回 2D。
  - `preview/gl/effectParticles.ts`：snow 粒子层（材质之后、一次 alpha 复合）。
- 后端材料：`POST preview.ass?gl=1` 时，特效/花字 item 多一个 `gl` 块（材料图/JSON 另走 GET）；材料由子进程生成，落在
  `workspace/cache/{effect,huazi}/<baked key>/gl/`，`manifest.json` 最后写=就绪；单飞 + **60s 超时** +
  `MATERIAL_REVISION`（effect=`gl2`，huazi=`hg2`）让旧材料自动失效（`infra/render/effect_gl_material.py:8-9,23,26,152,214`；
  `huazi_gl_material.py:24-27,137,203`）。
- **分层回退**（`docs/GPU_EFFECTS_HANDBOOK.md §5.1`）：上下文创建失败/`webglcontextlost` → **整层**回 2D；
  单行材料 404/尺寸不符/粒子图缺 → **该行**回 2D，其余行继续 GL；2D 图始终预载，回退"下一帧无缝顶上"。
- 实测精度/性能（详见 GPU 手册 §5.2，来源脚本见 §11）：材质+粒子整帧 **MAE 0.062/255、IoU 0.9868**；
  参数覆盖延迟中位 **0.70ms / 最差 1.70ms**（默认 auto 复测中位 1.1ms）；花字 fade/shrink **MAE 0.152/0.212、
  切帧中位 0.30~0.40ms**；材质单帧 2.8ms（worst 1.9ms、均值 0.388ms，`docs/DECISIONS.md §5`）。
- 限制：GL 渲染分辨率 = 2D 烘焙小画布，**清晰度上限和 2D 一样**（`effectGlRenderer.ts:5`）；
  产品参数滑块未做（只有调试 URL 覆盖）；材料首次生成约 1.5s，期间该行画 2D。

## 8. JASSUB（libass WASM 字幕）

- 懒加载：2MB wasm/worker **不进主包**，只在要看字幕时 `import('jassub')`；worker/wasm 走 Vite 资源导入，
  构建后是本地文件、**不依赖 CDN**（离线安装包可用，`lib/jassubLoader.ts:1-34`）。
- 与出片同一份 ASS：`preview_ass` 只算不存，样式/动画/花字解析和出片同一条代码路（`preview_subtitles.py:1-12`）。
- 字体：传字体 label，后端 `/api/fonts/file` 给字体文件，作为 JASSUB `fonts` 加载（`SubtitleAssLayer.tsx:12,23-26,278-286`）。
- canvas 由 `SubtitleAssLayer` 自建自挂：JASSUB `destroy()` 会把它从 DOM 移除，交给 React 管会崩白屏
  （`SubtitleAssLayer.tsx:7-8`）；渲染缓冲固定 540×960（`:63-65`）。
- 线程：多线程需要 `SharedArrayBuffer` → 需 COOP/COEP；服务器默认**不开**（灰度，`config.py:102,174`；
  `docs/DECISIONS.md §3`），所以现在是单线程回退。
- 失败兜底：8s 没 ready → `onUnavailable` → `assFailed` → DOM 字幕（`:69-70`、`CompositePhone.tsx:279-289,320-339`）。

## 9. 花字与整行特效预览

**花字**（`HUAZI_HANDBOOK` 有样式细节，这里只讲预览链路）：

- 静态花字：后端栅格成**整画布 PNG**，前端当图层画；**不进 ASS**（`preview_subtitles.py:1-12,211-228`）。
- 动画花字：30fps 帧序列（`huazi_anim_preview_queue`）或 GL `motions.json`；动画最后一帧/定格图仍走 2D
  （CPU 用整行栅格裁切，`huazi_gl_material.py:26-27`）；`motions.json` 只存前 frames-1 帧。
- 栅格器不可用：花字行留在 ASS 里显示普通文字 + 一条提醒（`preview_subtitles.py:10-11`）。

**整行特效（gold/snow）**：

- 后端把行按 **30fps** 预烘成 PNG 帧序列（`effect_bake` / `PreviewBakeQueue`），前端 2D canvas 或 GL 画；
  预览**不现烘**：`effects_of` 只查缓存，缺的行踢后台并返回 pending（`preview_effects.py:35,58-74`）。
- 金粉/冰雪的"烘焙 key"含内容/样式/画布/材质等；1080p 一行可能要十几秒，所以预览不阻塞等它。
- 缓存目录 `workspace/cache/effect/<key>/{seq.mov,still.png,region.json,...}`；GL 材料在同目录 `gl/`；
  prune 脚本按目录整清（`docs/GPU_EFFECTS_HANDBOOK.md §5.3`）。
- `pending` 时前端 1.2s 重拉（`usePreviewAss.ts:15,68-71`），期间该行先按 ASS 普通字幕显示。

## 10. 音频与 A/V 同步（一期口径）

- **只有一个声音源**：基座源片 `<video>`（不静音、volume=1）；b-roll 全部 `muted`；页面没有 `<audio>`，
  也没有第二路在响的媒体（`docs/archive/preview/PREVIEW_AUDIO.md §2`；代码 `CompositePhone.tsx:217-256`）。
- 时间映射：`sourceStartSec = in_frame / 工程fps`；预览秒 = `sourceStartSec + timelineSec`
  （`EditorLeftColumn.tsx:33-36`、`useFilmPlayback.ts:69-73`），与出片 `start_frame/plan.fps` 同口径。
- seek/播放：`seek`/`playRange` 都是 `video.currentTime = sourceSecOf(目标)`；A/V 由浏览器同一 `<video>` 保证；
  预览轴只 `seekPreview` 不动播放头，点播放前 `toggle` 会先 `clearPreview`（`useFilmPlayback.ts:98-162`）。
- 实测（headless Edge + 真服务，见 `docs/archive/preview/PREVIEW_AUDIO.md §3`）：
  - 工程 A（25fps、57.8s、in_frame=0）**27/27 PASS**；播放 3s `currentTime` 0→3.217s，唯一声音源 1 个；
  - 工程 B（30fps、30s、in_frame=630=21.0s）**25/25 PASS**；seek 5/20s = 26/41s，超出片长夹到 51s；
  - 540p 代理音频完整：57.84s、aac 44100Hz 1ch、整文件全解码 **0 错误**（5.7MB）。
- **BGM/闪避/响度不进预览**（一期只承诺源片原声）；出片仍按 `audio.py` 混音（`docs/DECISIONS.md §4`）。

## 11. 性能数字与测量脚本

**预览请求耗时**（真工程 4 行特效，HTTP 中位；来源 `workspace/reports/incremental_edit/metrics.json`，
口径见 `docs/INCREMENTAL_EDIT_DESIGN.md §9`）：

| 场景 | 关查询缓存 | 开（默认）|
| --- | --- | --- |
| 稳定预览 | 20.0ms | **4.2ms** |
| `effects_of` 阶段 | 15.63ms | **0.68ms** |
| 改普通行文字（特效行不变）| 14.4ms | 4.0ms |
| 改特效行文字（该行必 miss）| 19.7ms | 8.5ms |
| 改全局样式/切画质/切 gl | — | 全部 miss（语义正确）|

- 查询缓存默认开，`CUT_PREVIEW_QUERY_CACHE=0` 可关（`config.py:106,175`、`docs/DECISIONS.md §3`）。
- 历史播放帧率（三屏时代，CDP 实测）：1 路 43.8fps / 2 路 29.2fps / 4 个 `<video>` 17.8fps（`archive/preview/PREVIEW_PERFORMANCE.md`，
  归档后以 INDEX 为准）；单播放器验收目标 **≥24fps、理想 30**（`archive/preview/PREVIEW_SINGLE_PLAYER_PLAN.md §7`）。
  **需确认**：该 FPS 数在单播放器+GL 之后是否有同口径复测（现有文档未见新的 rVFC 复测记录）。
- GL 数字：见 §7 与 `docs/GPU_EFFECTS_HANDBOOK.md §5.2`。
- 脚本与产物：

```powershell
.venv\Scripts\python.exe scripts\bench\bench_edit_timeline.py --preview-cache   # 预览查询耗时
node scripts\bench\preview_audio_check.mjs                                       # 音频/A-V 验收
node scripts\bench\gl_preview_check.mjs                                          # snow 材质（Phase 1）
node scripts\bench\gl_preview_api_check.mjs                                      # 特效整帧+粒子（Phase 2/2.5）
node scripts\bench\gl_preview_huazi_check.mjs                                    # 动画花字 GL（Phase 3）
node scripts\bench\gl_debug_check.mjs                                            # 参数实时性（调试页）
```

- 产物：`workspace/reports/incremental_edit/`、`workspace/reports/gl_preview/`（gitignore）。

## 12. 已知限制（只记录，不修）

| # | 限制 | 依据 |
| --- | --- | --- |
| 1 | BGM/闪避/loudnorm 不进预览，一期只承诺源片原声 | `docs/archive/preview/PREVIEW_AUDIO.md §5`、`docs/DECISIONS.md §4` |
| 2 | 辅助 `<video>`（素材选择器/段预览 autoPlay/导出预览/素材详情）自带声音，**未做打开时自动暂停主预览**；正常编辑预览只有基座一个声音源 | `docs/archive/preview/PREVIEW_AUDIO.md §5`、`docs/DECISIONS.md §7` |
| 3 | 27 字超长字幕行会撑爆逐字图缓存（snow 涨到 82.5s/行；真实 8~12 字口播行不触发）| `docs/LONGFILM_10MIN.md:126`、`docs/DECISIONS.md §7` |
| 4 | 老工程可能有素材引用 404（旧分类路径），对应段落显示源片/占位，预览救不了 | `archive/preview/PREVIEW_PERFORMANCE.md §二.7`（归档后按 INDEX）|
| 5 | b-roll `<video>` 常驻挂载（不在段内也不卸载）；canvas 层各跑 rAF；按需挂载/层合并没有做 | `archive/preview/TIMELINE_PREVIEW_INTEGRATION_PLAN.md §7`（归档后按 INDEX）、`CompositePhone.tsx:230-256` |
| 6 | 预览代理只做 540/720/1080 三档；"h265/大分辨率源片"仍可能需兼容转码 | `preview_proxy.py:25-41,106-107` |
| 7 | GL 渲染分辨率 = 2D 烘焙小画布，清晰度上限和 2D 一致 | `effectGlRenderer.ts:5` |
| 8 | COOP/COEP 默认关 → JASSUB 单线程；转正待真机/安装包验证 | `config.py:102,174`、`docs/DECISIONS.md §3,§7` |
| 9 | 动画花字最后一帧/定格由 2D 画（GL 只画前 frames-1 帧）| `huazi_gl_material.py:26-27` |
| 10 | 预览整行特效首次烘焙 1080p 一行十几秒，只能等后台；预览不现烘 | `preview_effects.py:35` |
| 11 | 参数滑块/持久化未做：`?gpuEffects=on&glowRadius=...` 只是调试钩子 | `docs/GPU_EFFECTS_HANDBOOK.md §5.4` |

## 13. 代码 / 接口 / 测试索引

| 想改 | 先看 |
| --- | --- |
| 单播放器/合成层 | `apps/web/src/components/editor/CompositePhone.tsx`、`useFilmPlayback.ts`、`VideoStage.tsx` |
| 空镜 b-roll 边界切换 | `useBrollPreview.ts`；坑与验收见 [`PREVIEW_BROLL_BOUNDARIES.md`](PREVIEW_BROLL_BOUNDARIES.md) |
| 预览轴 | `TimelineStrip.tsx`、`TimelineHead.tsx`、`EditorLeftColumn.tsx`、`useFilmPlayback.ts` |
| 字幕 ASS 预览 | `usePreviewAss.ts`、`SubtitleAssLayer.tsx`、`lib/jassubLoader.ts`；后端 `api/preview_subtitles.py` |
| 整行特效预览 | `SubtitleEffectLayer.tsx`、`api/preview_effects.py`、`infra/render/effect_bake.py`、`effect_gl_material.py` |
| 花字预览 | `SubtitleHuaziLayer.tsx`、`api/preview_subtitles.py`（`_anim_huazi_of`）、`huazi_preview_queue`/`huazi_gl_material` |
| 贴图/粒子 | `SubtitleTextureLayer.tsx`、`preview/gl/effectParticles.ts` |
| GL 开关/回退 | `preview/gl/flags.ts`；测试 `tests/test_api_preview_effects_gl.py` |
| 画质/代理 | `api/mediaUrls.ts`、`previewQuality.ts`；后端 `routes_media.py`、`infra/media/preview_proxy.py` |
| 查询缓存 | `api/preview_effect_cache.py`、`preview_effects.py`；测试 `tests/test_preview_effect_cache.py` |
| 预览 30fps 常量 | `api/preview_effects.py:22-23` |
| 验收/脚本 | §11；`scripts/bench/preview_audio_check.mjs`、`gl_preview_*.mjs`、`scripts/bench/final_acceptance.py` |

## 14. 维护规则

- 改预览行为 → 同步改本文 + `docs/DECISIONS.md`（默认开关/数字）+ `docs/ACCEPTANCE_CHECKLIST_2026-11-13.md`；旧结论进 archive。
- 数字必须带来源（脚本/报告/doc/行号）；复测后替换旧数，别留两套。
- 同一事实只写一处：GL 细节归 `GPU_EFFECTS_HANDBOOK`，花字样式归 `HUAZI_HANDBOOK`，整体分层归 `ARCHITECTURE.md`，本文只做预览链路串联。

## 15. 空镜 b-roll 边界

2026-11-15 起，b-roll 换层不再由 React 挂载/卸载决定；`useBrollPreview.ts` 用 rAF +
`requestVideoFrameCallback` 在边界前直接切 DOM 可见性，仍只挂当前+下一条（最多 3 个 video）。
进口提前 1.5 帧、出口提前 0.5 帧；真实 60Hz 必须 headful 验证，headless 的 400Hz rAF 会掩盖问题。
完整坑、验证方法和压测数字见 [`PREVIEW_BROLL_BOUNDARIES.md`](PREVIEW_BROLL_BOUNDARIES.md)。
