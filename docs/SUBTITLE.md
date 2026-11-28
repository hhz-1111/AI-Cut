# 字幕系统（当前实现）

## 1. 数据

字幕存在时间轴 `subtitles`，不是独立文件：

```jsonc
"subtitles": {
  "enabled": true,
  "style": { ... },              // 全局样式，可被单行 style_override 覆盖
  "lines": [
    {
      "id": "sub_...",
      "start_frame": 0,          // 工程帧，半开 [start, end)
      "end_frame": 60,
      "text": "……",
      "char_times": [],          // 字级时间，逐字动画用
      "highlight": [],
      "style_override": null,
      "pos_override": null,
      "locked": false,
      "origin": "manual|generated|imported|digital_human|unknown",
      "source": { "kind": "script", "asset_id": "...", "script_version": "9|mimo|320" }
    }
  ]
}
```

- 模型：`apps/server/domain/timeline/models.py` 的 `SubtitleLine`。
- 默认字体：`特黑体`（思源黑体 Heavy，Apache 2.0）；字体登记表：`domain/subtitle/fonts.py`。
- `origin/source` 可选，旧数据没有不报错；重建时按同文同时间锚点复用旧 id/动画/花字
  （`domain/subtitle/provenance.py`）。
- `source` 新写对象，SRT 历史数据的 `source` 是字符串 `"imported"`（校验两种都收）。
- `script_version` 是字符串口径（缓存版本|模型|抽帧宽度，如 `"9|mimo|320"`）。

## 2. 独立轨（关键）

字幕是独立轨，不是空镜的附属品：

- 编辑器所有区间写回固定 `subtitles_mode=fixed`；拖/缩/移/删/保留/恢复空镜只改 brolls，
  **字幕行一个字段都不动**。
- 先看 `subtitles.enabled` 总开关：关掉整轨都不烧。
- 开着时，是否真正烧录看“字幕行与 brolls 并集有没有交”：
  `domain/render/subtitle_visibility.py`。
  - 普通换空镜工程：只烧与空镜区间有交的行；相交就整行保留，不裁半句。
  - 数字人工程、没有空镜的纯字幕工程：整轨保留。
- 出片/预览走同一份可见性；导出预检在 `subtitle_lines_of` 之后还会按替换区间再筛一次
  （`domain/render/overlay_check.py` 的 `_in_replaced_range`），这是当前实现的第二道过滤。
- 保留原片时该段字幕不可见，恢复替换后自动重新可见；不需要手动补识别。

后端旧模式 `keep/retime/follow/clamp/regenerate_changed` 仍保留在
`api/schemas_intervals.py` 兼容旧调用；`subtitles_mode` **默认仍是 keep**，
不传这个字段的旧调用会按旧逻辑改字幕。新前端固定发 `fixed`。

## 3. 显式识别当前空镜段

入口：时间轴空镜块右键「识别字幕」→ `useDetectSubtitles.ts` → 弹窗确认。

服务端流程：

1. `POST /projects/{id}/subtitles/detect`，body `{start_frame, end_frame}`；
2. `api/subtitle_detect.py` 读取该工程分析时的源片字幕缓存（不跑 OCR）；
3. `domain/video/subtitle_detect.py` 按范围取行，返回带 `se_N` id 的 `lines/warnings/reason`；
4. 前端 `mergeDetectedLines` 丢弃服务端 id、重新发 `sub_manual_N`，删除与区间相交的旧行，
   区间外完全不重叠的行保留；**跨边界的旧行会被整行替换**，不会保留块外半截；
5. 一次撤销回到识别前。

没有分析缓存、工程有剪辑切点（`base.clips` 非空）、起止越界时明确返回人话错误，
不伪装识别成功。区间**跨空镜边界**当前没有额外校验，一次识别可以覆盖任意范围。

## 4. 重建与来源

- `POST /projects/{id}/subtitles/rebuild`：按当前文案重建；同文同时间锚点复用旧 id；
  区间外手建/导入行补回，不吞。
- `apply_plan/apply_subtitles`：生成行标 `origin=generated` + `source={kind:script,...}`；
  SRT 导入标 `imported`；数字人整轨标 `digital_human`。
- 用户手改文字的行，重建时按文案覆盖，不冒领旧 id。

## 5. 预览、出片、SRT

- 预览：`api/preview_subtitles.py` + `preview.ass`，用可见性过滤草稿字幕。
- 出片：`domain/render/subtitle_track.py` 用可见性取行 → 生成 ASS → FFmpeg。
- SRT：`GET /projects/{id}/subtitles/export.srt?scope=all|visible`
  - 默认 `all`：整轨，交付/校对用；
  - `visible`：只导会烧的行，与成片同源；
  - 非法值 422。
- 样式/动画/花字：`domain/subtitle/`、`infra/render/{huazi,gpu*}.py`；
  规范见 `UI_STANDARD.md` 与代码注释，不在本文复制参数表。

## 6. 常见改动位置

| 要改 | 文件 |
| --- | --- |
| 字幕行字段/校验 | `domain/timeline/models.py`、`validator.py` |
| 可见性规则 | `domain/render/subtitle_visibility.py` |
| 预览 | `api/preview_subtitles.py`、`api/routes_subtitles.py` |
| 出片 | `domain/render/subtitle_track.py` |
| 识别当前段 | `api/subtitle_detect.py`、`domain/video/subtitle_detect.py`、`useDetectSubtitles.ts` |
| 重建/来源 | `api/apply_subtitles.py`、`domain/subtitle/provenance.py` |
| 字体 | `domain/subtitle/fonts.py`、`assets/fonts/` |
