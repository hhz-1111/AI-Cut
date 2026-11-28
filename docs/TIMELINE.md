# 时间轴与空镜区间

## 1. 帧模型

- 内部一切用 `int` 帧；秒只在 UI/FFmpeg 边界换算。
- 帧率用 `Fraction`；工程 fps 存在 `timeline.fps`。
- 源片/素材帧与工程帧是两套：
  - 顶层 `duration_frames`：工程帧；
- `base.in_frame/out_frame`：工程帧；
- `base.source_fps`：源片 fps，渲染 trim 时换回源帧；
- `broll.asset.src_in_frame`：**素材原生帧**。
- 换算：`domain/timeline/fps_convert.py`、`domain/timeline/timecode.py`。
- 空镜区间半开 `[start_frame, end_frame)`；首尾相接不算重叠；成片总时长不变。

## 2. 时间轴结构

`workspace/projects/<id>/project.json` 的 `timeline`：

```jsonc
{
  "fps": "30",
  "duration_frames": 1234,
  "canvas": { "w": 720, "h": 1280 },
  "base": { "asset_id": "...", "in_frame": 0, "out_frame": 1234, "source_fps": "30" },
  "brolls": [
    { "id": "br_manual_1", "start_frame": 60, "end_frame": 120,
      "asset": { "asset_id": "...", "src_in_frame": 126 },
      "fit": { "mode": "cover_crop" }, "semantics": {}, "locked": false }
  ],
  "subtitles": { "enabled": true, "lines": [] },
  "audio_tracks": [],
  "image_overlays": []
}
```

模型/校验：`domain/timeline/models.py`、`validator.py`。

## 3. 编辑器区间模型

前端以 `EditorInterval` 为本地真相源（`components/editor/intervalModel.ts`）：

```ts
{
  id, startFrame, endFrame, assetId, category, categoryShort,
  origin: 'ai'|'manual'|'adjusted'|'merged',
  kept: boolean,
  srcInFrame: number,   // 素材原生帧
  srcFps: number|null,
  frames: number|null,  // 素材总帧
}
```

- 打开工程：`intervalsFromBrolls`；方案页：`aiIntervals`；保留段：`withKeptGaps`。
- 拖边界/移动/拆分/合并/保留/恢复/换素材：`intervalEdit.ts` 纯函数。
- 每次改动进入本地撤销栈；选好素材的区间经 `POST /projects/{id}/broll-intervals` 落盘。
  新画但还没选素材的区间只在本地（标“未保存”），选中素材后才写回。
- 当前写回固定 `subtitles_mode=fixed`：只改 brolls，字幕不动。

## 4. 写回与校验

接口：`api/routes_intervals.py` → `domain/video/intervals.py`。

- 区间按 `start_frame` 排序、互不重叠、不超总长、每段至少 `MIN_INTERVAL_FRAMES`（8 帧）。
- 空列表 = 所有空镜恢复原片。
- 每个区间带 `asset_id`、`src_in_frame`、`category`、`origin`。
- 素材校验：`api/apply_materials.py`：素材必须属于本工程且是空镜分类；`src_in_frame`
  必须在素材范围内；非零入点剩余帧必须够区间长度；`src_in=0` 保持旧循环行为。
- 版本冲突返回 409；前端刷新/重试，不静默覆盖。

## 5. 入点与重选时段

- 重选入口：时间轴空镜块右键「重选时段」→ `SourceRangeDialog.tsx`。
- v1 只改 `src_in_frame`；区间位置/长度、字幕都不动；一次确认一次撤销。
- 弹窗按素材 fps 显示时间码；选区窗口宽度 = 区间所需素材帧 / 素材总帧；拖动整窗改起点。
- 起点上限 = `素材总帧 - 区间所需帧`；素材本身比区间短时禁用确认。
- 预览/缩略图/出片都用入点；同素材不同入点各自独立预览。
- 不做完整出点/慢放/冻结/批量分配。

## 6. 区间操作规则

| 操作 | 结果 |
| --- | --- |
| 拖左/右边界 | 只改区间几何；入点不动 |
| 整段移动 | 只改 `start/end`；入点不动 |
| 拆分 | 左段原入点；右段 `srcInFrame += round(切点工程帧 × 素材fps / 工程fps)`；素材 fps 未知时右段先沿用原入点，meta 到后不会自动补算 |
| 合并 | 保留较长段的素材/入点 |
| 保留原片 | `kept=true`，不写 broll；字幕数据保留但不可见 |
| 恢复替换 | 用原素材/原入点恢复，字幕自动可见 |
| 换素材/「用这条」 | `srcInFrame=0` |
| 恢复 AI | 用方案 `pieces[0].src_in_frame` 和素材 |

## 7. 字幕独立

时间轴写回只传 brolls 和 `subtitles_mode=fixed`；后端不再按区间删/移/夹字幕。
字幕可见性见 `SUBTITLE.md`。

## 8. 常改位置

| 要改 | 文件 |
| --- | --- |
| 区间字段/初始生成 | `components/editor/intervalModel.ts` |
| 拖边/拆合/保留/换素材 | `components/editor/intervalEdit.ts` |
| 撤销/写回 | `components/editor/useIntervalEditor.ts`、`hooks/useEditor.ts` |
| 重选弹窗 | `SourceRangeDialog.tsx`、`useMaterialMeta.ts`、`sourceTime.ts` |
| 后端区间校验 | `domain/video/intervals.py`、`api/apply_materials.py` |
| 时间轴渲染 | `components/editor/TimelineStrip.tsx`、`timelineMenus.ts` |
