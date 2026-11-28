# 预览、渲染与缓存

## 1. 预览

- 前端主预览：`components/editor/VideoStage.tsx`、`useFilmPlayback.ts`、`CompositePhone.tsx`。
- 源片播放：`useFilmPlayback`；空镜层：`useBrollPreview.ts`；字幕：JASSUB + `preview.ass`。
- 字幕预览接口：`api/preview_subtitles.py`（`POST /subtitles/preview.ass`）。
- 特效预览：`api/preview_effects.py`、`preview_effect_cache.py`；WebGL2 在 `apps/web/src/preview/gl/`。
- 画质三档：540/720/1080；URL `?previewQuality=` 或时间轴工具条。
- 预览混音：源片原声 + BGM/音效（跟随 `audio_tracks` 与静音开关）。

## 2. 出片

```
Timeline
  → domain/render/plan_from_timeline.py  生成 RenderPlan（base/brolls/bgms/subtitles/overlays）
  → domain/render/models.py              BrollSpec / Material / AssSpec / OverlaySpec
  → infra/render/graph.py                拼 FFmpeg filter_complex
  → infra/render/runner.py / encoder.py  执行、编码、合音频
```

- 空镜素材：先 `trim=start_frame=src_in`，统一 `fps`，不足按现有循环上限 loop，再裁到区间长度。
- 字幕：`domain/render/subtitle_track.py`，先按可见性取行，再生成 ASS。
- 角标/警示语：`domain/render/overlay_check.py` 预检字幕碰撞；渲染时只叠在空镜区间。
- 导出设置/预检：`api/routes_export.py`；任务：`routes_export_job.py`；
  渲染接口：`api/routes_render.py`。
- 画布默认源片尺寸；导出可选工程尺寸/竖屏/帧率。

## 3. 缓存

- 媒体探测/代理/缩略图：`infra/media/`；文件缓存 `api/file_cache.py`。
- 预览查询缓存：默认开，只缓存就绪结果；`CUT_PREVIEW_QUERY_CACHE=0` 关。
- 特效/花字烘焙缓存：`infra/render/effect_*`、`huazi_*`，以及 `api/preview_effect_cache.py`。
- 清理：缓存有 LRU/GC；本地垃圾不要提交，见 `.gitignore`。
- 缓存键必须包含输入内容指纹（时间轴/素材版本/样式/画布/fps），否则会出现“改了没生效”。

## 4. 性能开关

| 开关 | 默认 | 说明 |
| --- | --- | --- |
| `CUT_GPU_EFFECTS` | auto | WebGL2 预览，失败回 2D |
| `CUT_GPU_GOLD_BATCH` | 开 | gold 出片 GPU 批处理，失败回 CPU |
| `CUT_FAST_SEEK` | 开 | 输入侧 `-ss` 快进，失败回旧路径 |
| `CUT_PREVIEW_QUERY_CACHE` | 开 | 预览查询缓存 |
| `CUT_COOP_COEP` | 关 | 跨源隔离（JASSUB 多线程），灰度 |

默认值以 `infra/config_defaults.py` 为准。

## 5. 已定 no-go

- snow 出片整段 GPU 批处理：no-go，CPU 更快。
- 特效行并行烘焙：no-go，内存收益不成立，产品代码已回退。
- 花字出片 GPU：no-go，成本在 SDF 母版，GPU 省不了多少。
- gold 逐帧 GPU 出片：只留调试，不走导出主路径。
- 30/60 分钟长片：性能目标 10 分钟，当前不强制拦截；更长需分段渲染，未排期。

## 6. 常见坑

- 素材帧率与工程帧率不同：先转 `fps` 再按工程帧裁，否则尾帧冻住。
- 素材链不能少 `setpts=PTS+空镜起点`，否则空镜画面会提前消费/定格。
- 绝对路径不能塞进 ffmpeg 滤镜参数（盘符冒号会被当分隔符）。
- ASS 颜色是 BGR；`amix` 必须 `normalize=0`。
- 同一素材多个入点：预览节点键要包含入点，不能只按 `assetId`。

## 7. 常改位置

| 要改 | 文件 |
| --- | --- |
| 渲染计划 | `domain/render/plan_from_timeline.py`、`models.py` |
| FFmpeg 图 | `infra/render/graph.py` |
| 编码/音频 | `infra/render/encoder.py`、`audio.py` |
| 预览字幕 | `api/preview_subtitles.py` |
| 特效/花字 | `domain/subtitle/`、`infra/render/{effect_*,huazi_*}.py` |
| 缓存 | `infra/render/*cache*`、`api/preview_effect_cache.py` |
| 导出接口 | `api/routes_export*.py`、`routes_render.py` |
