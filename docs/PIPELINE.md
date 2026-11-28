# 主链路：素材 → 分析 → 配镜 → 精修 → 出片

## 1. 页面与职责

| 页面 | 文件 | 职责 |
| --- | --- | --- |
| 首页 | `pages/HomePage.tsx` | 工程列表/新建/打开/删除 |
| 素材库 | `pages/LibraryPage.tsx` | 上传、分类、筛选、移动、删除 |
| 分析 | `pages/AnalyzePage.tsx` | 换源片/检测空镜/生成方案/进度 |
| 自动出片 | `pages/AutoPage.tsx` | 方案采纳、自动出片 |
| 手动精修 | `pages/EditorPage.tsx` | 时间轴、空镜区间、字幕、预览、导出 |
| 数字人 | `pages/DigitalHumanPage.tsx`、`DigitalHumanCreatePage.tsx` | 形象/音色/文案/成片 |

路由：`apps/web/src/router.tsx`（Hash 路由）。

## 2. 素材库

- 上传先暂存再确认：`routes_materials.py`、`stage_support.py`。
- 文件存 `workspace/library/<项目>/<分类>/...`；工程素材存 `workspace/projects/<id>/`。
- 素材 ID 是相对路径（去扩展名），如 `普拉提/利益点/全身/11月21日(1)`；
  同名不同目录不撞车。
- 列表/分页：`domain/video/library.py`、`api/library_pages.py`、`routes_library.py`。
- 素材元数据：`GET /api/library/materials/meta?asset_id=...`（重选时段用）。
- 素材删除进回收站：`library_ops.py`、`routes_library.py`。

## 3. 分析/检测/配镜

```
换源片 set_source
  → 探测 media/probe
  → 镜头切分 + 空镜检测（domain/video/detector.py、brolls.py）
  → 分类/场景/人脸/OCR 信号（infra/video/）
  → 配镜（domain/video/matching*.py、retrieval*.py）
  → MatchPlan（分析方案）
```

- 方案缓存在工程/计划存储；旧缓存不兼容时重算。
- 手动改方案/强制配镜：`match_forced.py`、`routes_match.py`。
- 采纳方案：`api/routes_apply.py` → `apply-plan` → 时间轴 brolls。
- 缓存键/版本：`*cache_key.py`、`detection_cache.py`、`domain/video/*cache*`。

## 4. 精修

- 时间轴读写：`routes.py`、`domain/project/`、`infra/project/`。
- 区间写回：`routes_intervals.py`（详见 `TIMELINE.md`）。
- 字幕：`routes_subtitles.py`（详见 `SUBTITLE.md`）。
- 预览：`preview_subtitles.py`、`preview_effects.py`；前端 `components/editor/`。
- 重选素材时段：`SourceRangeDialog.tsx`。
- 导出：`routes_export.py`（预检/设置）、`routes_export_job.py`（任务）、`routes_render.py`（出片）。

## 5. 数字人

- 页面：`pages/DigitalHumanPage.tsx`、`DigitalHumanCreatePage.tsx`；组件 `components/digital/`。
- 接口：`routes_digital_human*.py`；业务：`domain/digital_human/`；
  外部音色/形象：`infra/digital_human/`（飞影/Fish）。
- 与普通工程共用时间轴/渲染，但字幕整轨保留，不套普通空镜可见性。
- 细节见 `DIGITAL_HUMAN.md`。

## 6. 关键不变量

1. 时间轴是唯一真相源；所有编辑最终落盘 `project.json`。
2. 空镜覆盖不改变总时长；音轨不重算。
3. 字幕独立；区间写回 fixed。
4. 预览和出片共用字幕可见性、素材入点/fps 口径。
5. 素材入点是素材原生帧；工程帧/源帧换算只在边界。
6. 后端错误给人话，前端不吞异常。

## 7. 常改位置

| 要改 | 文件 |
| --- | --- |
| 换源片/探测 | `api/routes.py`、`infra/media/` |
| 检测/切分 | `domain/video/detector.py`、`brolls.py`、`infra/video/` |
| 配镜/检索 | `domain/video/matching*.py`、`retrieval*.py` |
| 素材库 | `domain/video/library.py`、`api/library_pages.py`、`routes_library.py` |
| 方案/采纳 | `api/routes_match.py`、`routes_plan.py`、`routes_apply.py` |
| 前端页面 | `apps/web/src/pages/`、`components/<模块>/` |
| API client | `apps/web/src/api/` |
