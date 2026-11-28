# 架构与代码定位

> 目标：5 分钟内知道“东西在哪、改哪里”。详细规则见 `AGENTS.md`，产品结论见 `DECISIONS.md`。

## 1. 运行入口

```
启动.bat
  └─ .venv python -m uvicorn server.api.web:create_web_app --factory --port 8000 --app-dir apps

apps/server/api/web.py     创建 FastAPI + 挂载 apps/web/dist 静态前端
apps/server/api/app.py     路由注册、依赖装配（库/工程/渲染/任务）
apps/web/src/main.tsx      React 入口（Hash 路由，无 SSR）
config/app.json            本机配置（不进仓库；样板 config.example.json）
config/projects.json       项目/素材分类（示例数据，按业务改）
```

前端直接由后端伺服：先 `npm --prefix apps/web run build`，再启动后端。

## 2. 分层

```
apps/server/api/      参数校验 + 路由转发；不写业务规则
apps/server/domain/   业务规则：时间轴/字幕/渲染计划/配镜/数字人
apps/server/infra/    具体实现：工程存储、FFmpeg/GPU、媒体探测、素材库、剪映导入
apps/web/             React 前端
```

依赖单向：`api → domain → infra 接口`；domain 不直接 import 具体 infra 实现。
时间轴 JSON 是唯一真相源；编辑器本地状态最终经接口落盘。

## 3. 后端目录

### 3.1 domain

| 目录 | 负责 | 关键文件 |
| --- | --- | --- |
| `timeline/` | 时间轴模型/校验/帧换算 | `models.py`（Timeline/Broll/SubtitleLine）、`validator.py`、`timecode.py`（帧↔秒）、`fps_convert.py`（源帧↔工程帧）、`segment.py`（分段/裁剪） |
| `video/` | 检测、配镜、素材库、项目分类、空镜区间 | `brolls.py`、`detector.py`、`matching*.py`、`retrieval*.py`、`library.py`、`project.py`、`intervals.py`、`subtitle_detect.py` |
| `subtitle/` | 字幕样式/ASS/动画/花字/来源 | `style.py`、`ass_writer.py`、`ass_*.py`、`animation*.py`、`huazi*.py`、`provenance.py`、`fonts.py` |
| `render/` | 时间轴→渲染计划、字幕可见性、角标检查 | `plan_from_timeline.py`、`models.py`、`subtitle_visibility.py`、`subtitle_track.py`、`overlay_check.py` |
| `digital_human/` | 数字人成片业务 | `plan*.py`、`transcript.py`、`vad*.py` |

### 3.2 infra

| 目录 | 负责 |
| --- | --- |
| `project/` | 工程读写/历史/锁/最近方案缓存 |
| `media/` | ffprobe 探测、代理、缩略图/雪碧图、媒体文件服务 |
| `render/` | FFmpeg 图/编码、分段缓存、GPU/花字/特效烘焙、快进 |
| `subtitle/` | 字幕样式量测、采样、逐字图缓存等实现 |
| `video/` | 镜头切分、人脸/OCR/分类等检测实现、剪映导入 |
| `digital_human/` | 飞影/Fish/声音/形象等外部实现 |

### 3.3 api 路由组（118 个端点）

| 文件 | 能力 |
| --- | --- |
| `routes.py` | 工程列表/创建/详情/时间轴保存/换源片/历史 |
| `routes_materials.py`、`routes_assets.py`、`routes_library.py` | 素材上传/暂存/移动/删除/素材库分页 |
| `routes_match.py`、`routes_plan.py`、`routes_apply.py` | 分析方案、配镜、采纳计划 |
| `routes_intervals.py` | 编辑器写回空镜区间（`/broll-intervals`） |
| `routes_subtitles.py`、`subtitle_detect.py` | 字幕生成/重建/导入/导出/识别当前段 |
| `preview_subtitles.py`、`preview_effects.py`、`preview_effect_cache.py` | ASS 预览、特效预览/缓存（不是独立路由文件，由 app 注册） |
| `routes_render.py`、`routes_export.py`、`routes_export_job.py` | 出片、导出预检、导出任务 |
| `routes_media*.py`、`routes_fonts.py`、`routes_animations.py`、`routes_huazi.py` | 媒体文件/字体/动画/花字 |
| `routes_clips.py`、`routes_audio.py` | 原片剪辑、音频轨 |
| `routes_digital_human*.py` | 数字人工程/气口/空镜 |
| `routes_settings.py`、`routes_catalog.py` | 设置、项目分类 |

## 4. 前端目录

```
apps/web/src/
├─ pages/         HomePage / LibraryPage / AnalyzePage / AutoPage / EditorPage /
│                 DigitalHumanPage / DigitalHumanCreatePage
├─ components/
│  ├─ home/       首页工程卡片、新建/重命名
│  ├─ library/    素材库上传/筛选/分类/详情
│  ├─ analyze/    分析进度/结果/方案
│  ├─ auto/       自动出片
│  ├─ digital/    数字人页面组件
│  ├─ editor/     手动精修：时间轴、区间、字幕、预览、导出、重选时段
│  └─ ui/         Modal / Spinner / EmptyState / Icon / ToastHost
├─ hooks/         useEditor、useProject、useMaterials、useJob 等
├─ lib/           格式化、帧时间码、媒体 URL、toast、存储、SRT 等
├─ preview/gl/    WebGL2 特效/花字预览
├─ api/           HTTP client、类型、各功能 client
├─ styles/        tokens/base/ui + 页面/组件 CSS
└─ router.tsx     Hash 路由
```

## 5. 核心数据流

### 5.1 工程与时间轴

1. 上传源片 → `routes.py` 换源片 → 工程目录 `workspace/projects/<id>/project.json`。
2. 时间轴包含 `base`、`brolls`、`subtitles`、`audio_tracks`、`overlays`。
3. 空镜区间 `[start_frame, end_frame)`；素材 `asset_id` + `src_in_frame`（素材原生帧）。
4. 编辑器所有区间改动 → `POST /projects/{id}/broll-intervals`；当前前端固定
   `subtitles_mode=fixed`：只改 brolls，字幕数据不动。

### 5.2 分析/配镜

`source` → 切镜头/检测空镜（`domain/video/detector.py`）→ 生成 `plan`（`domain/video/matching*.py`）
→ 前端方案页 → 采纳 `apply-plan` → 时间轴 brolls。
缓存键/版本在 `domain/video/*cache*` 与 `api/*cache*`；旧缓存不兼容会重算。

### 5.3 预览与出片

- 预览字幕：`api/preview_subtitles.py` → `domain/render/subtitle_visibility.py` 过滤 → ASS。
- 出片：`domain/render/plan_from_timeline.py` 生成 `RenderPlan` → `infra/render/graph.py` 拼 FFmpeg 图 → 编码。
- 字幕可见性**只在这一处定义**：普通空镜工程只烧与 brolls 并集有交的行；数字人/无 broll 整轨。
- 导出 SRT：`routes_subtitles.py`，`scope=all|visible`；visible 与成片同源。

### 5.4 空镜重选时段（v1）

- 入口：时间轴空镜块右键「重选时段」→ `SourceRangeDialog.tsx`。
- 只改 `asset.src_in_frame`；一次确认一次撤销；区间/字幕不动。
- 预览、缩略图、出片都用素材自己的 fps 从入点取帧。

## 6. 配置与环境变量

- `config.example.json`：路径、导出、检测/分段默认。
- `config/projects.json`：项目/分类（示例，不含真实客户数据）。
- 本机配置 `config/app.json`、`config/style.json` 不进仓库。
- 常用环境变量：`MIMO_API_KEY`、`HIFLY_API_KEY`、`FISH_API_KEY`、
  `CUT_FFMPEG`/`CUT_FFPROBE`、`CUT_GPU_EFFECTS`、`CUT_GPU_GOLD_BATCH`、
  `CUT_FAST_SEEK`、`CUT_PREVIEW_QUERY_CACHE`、`CUT_COOP_COEP`。
- 默认值以 `apps/server/infra/config_defaults.py` 和 `config/*.json` 为准；
  文档不复制易漂的开关表。

## 7. 测试与验证

```
tests/                单元 + 接口 + 真实工程回归
pytest -m "not render"  快速测试（提交前）
pytest -m render        真 FFmpeg 渲染用例
```

当前 3142 个用例。GPU/本机特效素材相关用例在缺少
`workspace/assets/jianying_textures` 时会跳过；纯净仓库不含该目录。

## 8. 改哪里（速查）

| 要改 | 先看 |
| --- | --- |
| 时间轴字段/校验 | `domain/timeline/models.py`、`validator.py` |
| 区间写回/保留/拆分 | `api/routes_intervals.py`、`domain/video/intervals.py`、前端 `useIntervalEditor.ts` |
| 空镜素材入点 | `api/apply_materials.py`、`domain/render/plan_from_timeline.py`、`infra/render/graph.py` |
| 重选时段写回 | `api/routes_intervals.py`、`domain/video/intervals.py`、`components/editor/SourceRangeDialog.tsx`、`useIntervalEditor.ts` |
| 字幕样式/动画/花字 | `domain/subtitle/`、`api/routes_subtitles.py` |
| 字幕可见性/SRT | `domain/render/subtitle_visibility.py`、`api/preview_subtitles.py`、`routes_subtitles.py` |
| 配镜/检测 | `domain/video/matching*.py`、`detector.py`、`api/routes_match.py` |
| 预览 | `api/preview_subtitles.py`、`api/preview_effects.py`、`apps/web/src/components/editor/` |
| 出片 | `domain/render/plan_from_timeline.py`、`infra/render/graph.py`、`api/routes_render.py` |
| 前端 UI 规范 | `docs/UI_STANDARD.md` |
