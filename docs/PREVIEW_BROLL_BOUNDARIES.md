# 空镜预览边界切换（2026-11-15）

> 本文只记录**编辑器成片预览**里 b-roll 换层这一件事。导出渲染不受影响。
> 目的：把这次"空镜开头/结尾漏一帧旧画面"的排查过程、结论、验证方法和坑固定下来，避免下次再靠猜。

## 0. 一句话

预览里源片和 b-roll 是**独立的 `<video>` 元素**，浏览器没有统一的帧合成器；边界切换必须在 `video.currentTime`
真正到达之前提前切，并且**不能依赖 React 的 30Hz 状态或 `playing` 状态**。现在实现是：
**保留"当前 + 下一条"双缓冲**，用 rAF + `requestVideoFrameCallback` 在进口提前 **1.5 帧**、出口提前 **0.5 帧**
直接切 DOM 可见性，最多 3 个 video，不恢复全量预热。

## 1. 现象与历史

- 2026-11-09 提交 `1968427` 把预览从"单条 b-roll + 首帧封面"改成"当前 + 下一条双缓冲"，
  解决了十几条 1080p 同时开 video 导致的卡顿；该提交说明里已写明：
  > 替换段露原片 0 帧（仅空镜转回原片 1 帧的 React 边界）
  也就是说**结尾 1 帧当时就存在**，只是边界少时不明显。
- 2026-11-15 用户报"空镜开头还是有旧画面"，集中在「我宣布」「我们呢」「在线上」三句，
  对应三个空镜块起点 128 / 387 / 701 帧。
- 之前的 headless 边界测试在 **400Hz rAF** 下跑，看起来已经修好；真实 60Hz 浏览器里
  边界前最后一次 rAF 可能只差几毫秒，半帧提前量不够，浏览器先把 b-roll 第一帧画出来，
  下一拍才切层，于是漏一帧原片。**headless 结果不能直接当 60Hz 结论。**

## 2. 现在的实现

代码：

- `apps/web/src/components/editor/useBrollPreview.ts`（核心）
- `apps/web/src/components/editor/CompositePhone.tsx`（只负责挂当前 + 下一条）
- `VideoStage.tsx` / `EditorBody.tsx`（把全部段 `segments` 传给预览层）

行为：

1. 预览仍然只挂 **当前 + 下一条** b-roll，最多 3 个 video（源片 + 2 条 b-roll）；
2. 用 `segments` 里的 `startSec / endSec / assetId / srcInFrame` 判断当前段；
3. 播放时用 rAF（最多 60Hz）+ `requestVideoFrameCallback` 读 `video.currentTime`，
   直接改源片 / b-roll / 封面的 `classList`、`style`，不等 React 渲染；
4. **进口提前 1.5 帧**：保证空镜第一帧画出来之前底层源片已经 `visibility:hidden`；
5. **出口提前 0.5 帧**：隐藏 b-roll、显示源片；不让旧 b-roll 留在边界之后；
6. 播放/暂停判断读 `video.paused`，不依赖 React 的 `film.playing`（播放事件可能晚一拍）；
7. b-roll 没解码好时用素材首帧封面顶住；底层源片始终隐藏，不会露旧原片；
8. 暂停/拖动/预览轴用 `useLayoutEffect` 同步一次，打开工程停在空镜时第一帧前就藏好。

刻意**没有**做的事：

- 没有给所有 b-roll 各开一个 video（会抢解码器，回到卡顿）；
- 没有用 React state 控制 b-roll 可见性（边界会慢一拍）；
- 没有用 `opacity` 过渡（过渡期间会透出底层源片）；
- 没有改导出渲染、时间轴、音频链路。

## 3. 最容易踩的坑（按重要性）

1. **headless 的 rAF 不是 60Hz。** 实测 headless Edge 能跑到 400Hz；用它验证边界会"提前很多次"，
   把真实 60Hz 的问题掩盖掉。边界问题必须用 **headful（有窗口）Edge + `Page.bringToFront`** 验证。
2. **窗口在后台时 rAF 会被节流。** headful 测试不 `bringToFront` 会出现"有时好有时漏"的假象；
   真实用户在前台看，但自动化必须保证焦点。
3. **不能依赖 React 的 `playing` 状态启动切层循环。** 播放事件可能晚一拍；切层循环应该常驻，
   每次读 `video.paused` 和 `video.currentTime`。
4. **半帧不够。** 60Hz 下 rAF 落在边界前几毫秒时，半帧提前量仍会让第一帧 b-roll 画在切层前；
   进口用 1.5 帧（30fps 约 50ms）才稳。
5. **`getVideoPlaybackQuality().droppedVideoFrames` 包含被隐藏的底层源片。**
   空镜期间源片 `visibility:hidden`，浏览器会把它的解码帧算进 dropped；这不是用户可见掉帧。
   要评估卡顿应看主线程 rAF 间隔、长任务、以及**可见层**（源片段/空镜层）的 dropped。
6. **不要用逐帧方向键验收。** 逐帧是 seek 后状态落定再画，没有媒体时钟竞争；必须**播放**过边界。
7. **边界误差只能选择方向。** 多 `<video>` 架构下不可能同时做到"旧画面 0 帧"和"新画面 0 帧提前"；
   当前选择：宁可新素材早 1.5 帧，也不让旧素材晚 1 帧。
8. **别在边界挂载/卸载 b-roll 元素。** React 卸载/挂载和媒体 ready 不同步；保持当前+下一条，
   只切可见性。

## 4. 验证方法（可复现）

### 4.1 边界逐帧（必须 headful）

1. 用 headful Edge 打开工程编辑页；
2. `Page.bringToFront`；
3. 用 16ms `setInterval` 采样：
   - 页面主视频 `document.querySelector('.ed-phone video').currentTime`
   - 底层源片 `getComputedStyle(base).visibility`
   - 是否有 `.ed-phone-broll.ready.active`
4. 播放经过目标空镜起点/终点，检查：
   - 起点后（`t >= start_frame/fps`）底层源片是否可见 → 必须 0 次；
   - 终点后（`t >= end_frame/fps`）旧 b-roll 是否还 active → 必须 0 次。

实测结果（headful 60Hz）：

| 工程 | 边界 | 旧源片可见次数 | 旧 b-roll 残留次数 |
| --- | --- | --- | --- |
| 瑜伽 prj_a587 | 128 / 387 / 701 帧（起点） | 0 / 0 / 0 | — |
| 瑜伽 prj_a587 | 264 / 490 / 786 帧（终点） | — | 0 / 0 / 0 |
| 普拉提 prj_e8c | 227 / 411 / 568 / 1029 帧（起点） | 0 / 0 / 0 / 0 | — |

### 4.2 性能压测（两条最新工程）

同机、同 headless Edge、同后端，完整播放一遍；headless rAF 会到 400Hz，只看**新旧相对值**：

| 工程 | 版本 | 平均帧间隔 | p95 | 最大帧间隔 | 长任务 | 播放卡住 |
| --- | --- | --- | --- | --- | --- | --- |
| 瑜伽 35.4s | 旧版 `929f5f2` | 2.531ms | 2.6ms | 40.0ms | 0 | 0 |
| 瑜伽 35.4s | 新版 `5ead264` | 2.529ms | 2.6ms | 37.5ms | 0 | 0 |
| 普拉提 43.2s | 旧版 `929f5f2` | 2.541ms | 2.6ms | 32.5ms | 0 | 0 |
| 普拉提 43.2s | 新版 `5ead264` | 2.534ms | 2.6ms | 32.4ms | 0 | 0 |

可见层单独测：源片段 5 秒 `dropped=0`；空镜层 1.2 秒 `dropped=0`。
结论：**视频元素数量、解码范围、预加载范围不变，主线程开销没有增加。**

## 5. 代码 / 提交

- 基础实现：`c588ff9`（当前+下一条双缓冲，rAF/rVFC 切层，不再靠 React 挂载）
- 60Hz 修正：`5ead264`（进口提前 1.5 帧、出口提前 0.5 帧；切层循环不依赖 `playing`）
- 核心文件：`apps/web/src/components/editor/useBrollPreview.ts`
- 接入：`CompositePhone.tsx`、`VideoStage.tsx`、`EditorBody.tsx`

## 6. 如果以后不能接受"提前 1.5 帧"

当前方案用"提前"换"不露旧帧"。如果要求边界严格到不能提前：

- 方案 A：固定两个 b-roll 槽位常驻，但仍是多 `<video>`，只能改善挂载，不能解决浏览器合成时序；
- 方案 B：段级预渲染成单视频（预览=低清成片），改完等重渲；
- 方案 C：WebCodecs + 单 canvas 合成，真正单合成器，成本最高。

在这之前，改边界相关代码必须按本文 §4.1 的 headful 方式验收，不要用 headless 或逐帧方向键下结论。
