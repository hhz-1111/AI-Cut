# Cut 前后端对接文档

> 面向接手 Cut 的前端/后端同学。
> 目标是：不用翻聊天记录，按这份文档能把现有页面、接口和数据结构接起来。
>
> 本地代码基线：`4250967 手动区间/字幕样式/断句/校对工具链`
> 更细的接口契约在 `workspace/agent/api-contract.md`，实现状态在 `docs/IMPLEMENTATION_STATUS.md`。

---

## 1. 跑起来

```powershell
# 后端（同时伺服前端构建产物）
.venv\Scripts\python.exe -m uvicorn server.api.web:create_web_app --factory --port 8000 --app-dir apps

# 前端构建（改完前端必须构建，后端直接读 apps/web/dist）
cmd /c "cd apps\web && npm run build"

# 后端测试
.venv\Scripts\python.exe -m pytest
```

打开：`http://127.0.0.1:8000`

环境变量：

| 变量 | 用途 |
| --- | --- |
| `MIMO_API_KEY` | 画面检测 + MiMo ASR 校对共用 |
| `CUT_PROJECTS_DIR` / `CUT_LIBRARY_DIR` / `CUT_OUTPUT_DIR` | 工程/素材/成片目录 |
| `CUT_ASR_BASE_URL` / `CUT_ASR_MODEL` / `CUT_ASR_TIMEOUT_SEC` | ASR 可选覆盖，默认小米 MiMo |

---

## 2. 总体架构

```
浏览器（React/Vite）
  └─ /api/* ── FastAPI（apps/server）
                 ├─ api/          参数校验、路由、装配
                 ├─ domain/       业务规则（区间、字幕、计划、渲染施工单）
                 ├─ infra/        FFmpeg、PySceneDetect、MiMo、文件仓库
                 └─ 本地磁盘：workspace/projects、library、output、history
```

依赖方向是单向的：`api -> domain -> infra（接口）`。  
domain 不 import 具体 infra 实现，换 MiMo/FFmpeg 只改 infra 和组合根 `api/app.py`。

---

## 3. 通用约定

### 3.1 路径和编码

- 所有业务接口前缀：`/api`
- 请求/响应：UTF-8 JSON
- 时间轴里的时间一律 **帧号 int**；秒只在 UI 展示和 FFmpeg 参数里出现
- 区间一律**半开区间** `[start_frame, end_frame)`，首尾相接不算重叠
- 帧率用字符串分数（如 `"30000/1001"`），不要用浮点乘除

### 3.2 版本号与冲突

工程有 `version`，所有写操作都要带当前版本：

- 成功：version 递增；
- 版本对不上：`409`，`detail = {"error": "...", "server_version": N}`；
- 前端处理：提示「时间轴被别处改过，请重新加载」，不要覆盖。

### 3.3 错误

普通错误：

```json
{"detail": "一句中文，能直接给剪辑师看"}
```

409 冲突：

```json
{"detail": {"error": "版本冲突", "server_version": 12}}
```

前端统一走 `apps/web/src/lib/errors.ts` 的 `describeError` + `ApiError`。

### 3.4 任务

分析/检测是异步：

1. `POST /projects/{id}/match` 或 `/detect` → `{job_id,status}`
2. 轮询 `GET /jobs/{job_id}` → 阶段、进度、结果/错误
3. 配镜结果同时写入本地缓存；服务重启后 apply 仍能兜底

---

## 4. 时间轴数据模型

`GET /projects/{id}` 返回 `timeline`。核心结构：

```jsonc
{
  "version": 12,
  "title": "普拉提",
  "timeline": {
    "fps": "30",
    "duration_frames": 1385,
    "canvas": {"w": 720, "h": 1280},
    "base": {"asset_id": "sample_v03", "start_frame": 0},
    "brolls": [
      {
        "id": "br_manual_1",
        "start_frame": 554,
        "end_frame": 640,
        "status": "manual",
        "semantics": {"project": "普拉提", "category": "痛点", "origin": "ai"},
        "asset": {"asset_id": "..."},
        "fit": {"mode": "cover_crop"}
      }
    ],
    "subtitles": {
      "enabled": true,
      "lines": [
        {"id": "se_1", "start_frame": 554, "end_frame": 610, "text": "第一句", "source": "imported"}
      ],
      "style": {
        "font": "特黑体",
        "size_pct": 4.375,
        "bold": true,
        "color": "#FFFFFF",
        "outline_color": "#000000",
        "outline_pct": 0.4297,
        "shadow_pct": 0,
        "position_x": 0.5083,
        "position_y": 0.66,
        "width_scale": 1.08,
        "letter_spacing_pct": 0,
        "box_enabled": false,
        "box_color": "#000000",
        "box_alpha": 128,
        "box_radius_pct": 18
      }
    },
    "bgms": [],
    "image_overlays": []
  }
}
```

### 4.1 区间编辑的“前端模型”

手动编辑器不直接改 `brolls`，而是先转成 `EditorInterval`：

```ts
{
  id: string
  startFrame: number
  endFrame: number
  assetId: string
  category: string
  categoryShort: string
  origin: 'ai' | 'manual' | 'adjusted' | 'merged'
  kept: boolean
  frames: number | null
}
```

- 写回后端时只发 `ai` / `manual`；`adjusted/merged` 是本次会话显示状态。
- 删除区间 = 从列表移除；全部删空 = 写 `intervals: []`，服务端清空 brolls 和对应字幕。

### 4.2 字幕行

```jsonc
{"id":"se_1","start_frame":30,"end_frame":90,"text":"第一句","source":"ocr|imported|asr|manual"}
```

- 字幕时间可以重叠吗？不要。拆分/合并/导入都保证不重叠。
- 字幕只覆盖被空镜替换的区间；没被替换的原片字幕不能重烧。

---

## 5. 接口清单

### 5.1 工程、历史、源片

| 方法 | 路径 | 说明 |
| --- | --- | --- |
| `GET` | `/api/projects` | 工程列表 |
| `POST` | `/api/projects` | 建工程，body 至少 `{title, timeline}` |
| `GET` | `/api/projects/{id}` | 工程详情（前端主要数据源） |
| `PATCH` | `/api/projects/{id}/timeline` | 整份时间轴保存，body `{version, timeline}` |
| `POST` | `/api/projects/{id}/source` | 指定源片，重算画布/帧率/时长 |
| `GET` | `/api/projects/{id}/history?limit=20` | 历史版本列表 |
| `POST` | `/api/projects/{id}/history/{version}/restore` | 恢复旧版本（写成一个新版本） |
| `DELETE` | `/api/projects/{id}` | 删除工程 |

恢复历史是整份时间轴回退，字幕/样式/区间一起回去，版本号继续增长。

### 5.2 分析、计划、出片

| 方法 | 路径 | 说明 |
| --- | --- | --- |
| `POST` | `/api/projects/{id}/detect` | 只检测空镜，异步 job |
| `POST` | `/api/projects/{id}/match` | 检测 + 配镜，异步 job |
| `GET` | `/api/jobs/{job_id}` | 任务进度/结果 |
| `POST` | `/api/projects/{id}/apply-plan` | 按 plan 采纳；自动出片用 |
| `POST` | `/api/projects/{id}/render` | 同步渲染，`apps/web/dist` 由后端直接伺服 |
| `GET` | `/api/projects/{id}/output` | 下载成片文件 |

`apply-plan` 和手动区间是两条写路径：

- **自动出片**：plan 段采纳，走 `apply-plan`；
- **手动编辑器**：任意区间，走 `broll-intervals`；
- 两者不要混着调。

分镜计划（`GET /api/jobs/{id}` 的 `result.segments[]`）每段除了 `script/scene/strategy/category/pieces`，
2026-10-22 起还带两个“为什么这么配”的字段（设计见 `docs/MATCHING_COPY.md`）：

```jsonc
{
  "reading": {                     // 文案理解：这段在说谁、说什么、推荐哪类
    "subject": "老师本人",          // 老师本人 / 学员\/助教 / 用户 / 课程\/价格 / 不明确
    "intent": "老师资历",           // 老师资历/动作汇总/动作教学/效果展示/痛点缓解/跟练方式/价格课程/对比/学员见证/其他
    "categories": ["示例老师甲老师带学员练习", "示例老师甲老师动作"],
    "reason": "这句话说的是老师本人的从业经历",
    "source": "模型"                // 模型 / 规则（兜底）
  },
  "picks": [{"asset_id": "...", "why": "画面是老师本人演示，和文案一致"}]
}
```

旧计划缓存里没有这两个字段，前端要按可选字段处理。改文案理解/挑素材提示词后要同步
`plan_cache.signature` 的 `copy_prompt` / `chooser_prompt` 版本，否则会命中旧计划。

### 5.3 手动区间：`POST /api/projects/{id}/broll-intervals`

```jsonc
// 请求
{
  "version": 12,
  "intervals": [
    {
      "start_frame": 554,
      "end_frame": 640,
      "asset_id": "素材id",
      "category": "痛点",
      "category_short": "痛点",
      "origin": "ai"
    }
  ],
  "subtitles_mode": "keep"
}
```

响应：

```jsonc
{
  "version": 13,
  "brolls": 5,
  "subtitle_lines": 15,
  "warnings": []
}
```

规则：

- 区间必须有序、不重叠、不越界、最短 8 帧；
- `asset_id` 必须存在、同项目、是空镜、循环次数不超限；
- 空 intervals 会清空 brolls 和对应字幕；
- `subtitles_mode=keep`：保留仍落在新区间里的字幕，补完全没字幕的区间；
- `subtitles_mode=regenerate_changed`：边界变化的区间重建整段；用户在段内改过的字幕可能被覆盖。

### 5.4 字幕断句重排：`POST /api/projects/{id}/subtitles/reflow`

**只算不存**，前端拿结果改草稿，用户点「保存字幕」才 PATCH timeline。

```jsonc
// 请求
{
  "lines": [{"id":"se_1","start_frame":0,"end_frame":300,"text":"很长的一句话……"}],
  "fps": "30",
  "word_cuts": [[2,4,7,10]]   // 可选：浏览器 Intl.Segmenter 的词边界提示
}

// 响应
{
  "lines": [{"id":"se_1","start_frame":0,"end_frame":218,"text":"前半句"}, ...],
  "changed": true
}
```

规则：每行约 16 全角格、优先标点/词边界、时间按文字比例分配、每段至少约 6 帧。

### 5.5 SRT 导入/导出

导入（整体替换字幕行，保留样式/开关）：

```jsonc
POST /api/projects/{id}/subtitles/import
{"version": 12, "content": "1\n00:00:01,000 --> 00:00:03,000\n第一句\n\n..."}
→ {"version": 13, "lines": [...], "warnings": []}
```

导出：

```http
GET /api/projects/{id}/subtitles/export.srt
→ text/plain 附件
```

解析支持 BOM/CRLF/多行/序号可缺；超时长/重叠会裁剪并在 warnings 说明。

### 5.6 MiMo ASR 校对：`POST /api/projects/{id}/subtitles/asr`

**不是从零生成字幕**。MiMo 只返回文字、没有时间戳，所以接口用现有字幕行的时间当锚点：

```jsonc
POST /api/projects/{id}/subtitles/asr
{"version": 12}
→ {"version": 13, "lines": [...], "warnings": []}
```

行为：

- 没有字幕行 → 422，提示先分析生成或导入 SRT；
- 没有 `MIMO_API_KEY` → 422；
- 逐行抽音频送 `mimo-v2.5-asr`，只替换 `text`，保留 start/end、颜色、样式；
- 单行失败保留原文字并给 warnings；
- 一次最多 60 行，每行间隔 0.3 秒。

### 5.7 字体

列表：

```http
GET /api/fonts
→ [{"label":"特黑体","internal":"Source Han Sans CN Heavy","note":"默认，和剪映一致"}, ...]
```

字体文件（给浏览器预览，不给 libass）：

```http
GET /api/fonts/file?label=特黑体
→ font/otf 或 font/ttf，长缓存
```

前端用 `FontFace(label, url)` 注册到 `document.fonts`，`fontFamily` 仍写 label。  
字由那批是商业授权字体，只在本机/内部服务使用，不要对外分发。

### 5.8 素材库

| 方法 | 路径 | 说明 |
| --- | --- | --- |
| `GET` | `/api/library` | 项目/分类树 |
| `GET` | `/api/library/materials` | 素材查询（项目/分类/搜索/排序） |
| `POST` | `/api/materials/upload` | 上传素材 |
| `POST` | `/api/materials/profile` | 读懂素材（异步 job） |
| `GET` | `/api/materials/{asset_id}` | 素材详情 |
| `GET` | `/api/media/{asset_id}/file` | 原文件 |
| `GET` | `/api/media/{asset_id}/thumb?t_sec=&width=` | 缩略图 |
| `GET` | `/api/library/trash` | 回收站 |
| `POST` | `/api/library/trash/{id}/restore` | 恢复 |

素材之间用 `asset_id`，不要拿文件名当时刻标识。

---

## 6. 前端模块地图

```
apps/web/src/
  router.tsx / App.tsx / main.tsx
  pages/
    HomePage / LibraryPage / AnalyzePage / AutoPage / EditorPage
  api/
    client.ts            所有请求的出口（媒体 URL 在 mediaUrls.ts）
    http.ts              ApiError / request / requestText
    types.ts             后端 JSON 类型（含区间、样式）
  hooks/
    useEditor.ts         编辑器状态装配（plan、区间、字幕、导出）
    useProject.ts        工程读取/刷新
  components/editor/
    intervalModel.ts     区间数据结构与 plan/timeline 转换
    intervalEdit.ts      拖边界/拆分/合并/删除/保留/恢复 AI 纯函数
    useIntervalEditor.ts 区间状态 + 撤销栈 + 写回队列
    useTimelineDrag.ts   时间条手势：上轨拖播放头、下轨拖边界/空白拖新区间
    TimelineStrip.tsx    时间轴卡装配（双轨 + 播放头 + 刻度）
    TimelineHead.tsx     时间轴顶栏：提示、拆分、播放、时间码
    TimelineSourceLane.tsx  上轨：原片连续缩略图 + 替换范围提示
    TimelineBrollLane.tsx   下轨：空镜区间块、手柄、新建草稿
    Filmstrip.tsx        缩略图条：按轨道宽度均匀抽帧，自适应片数
    stripModel.ts        空镜块与秒/帧 ↔ 轨道百分比的纯换算
    SegmentList/Row      区间行与操作按钮
    useSubtitleDraft.ts  字幕草稿、样式、导入/重排/ASR、撤销
    useSubtitleHistory.ts 字幕草稿历史
    SubtitleStylePanel   字幕样式面板（默认折叠）
    SubtitlePreviewText.tsx  字幕两层预览（底层描边、上层填充）
    VideoStage           顶部合成预览
```

数据流：

```
分析页 match 结果 → sessionStorage 计划
  → EditorPage 读取计划 → useEditor
  → useIntervalEditor 生成区间
  → 用户操作 → 本地状态/撤销栈
  → POST broll-intervals 写回
  → GET 工程刷新 → 重新渲染预览

字幕：
  本地 draftLines/style
  → 断开/重排/SRT/ASR 只改 draft
  → 点「保存字幕」PATCH timeline
```

---

## 7. 键盘和交互约定

- `Ctrl+Z` / `Ctrl+Y`：
  - 字幕 tab → 字幕草稿撤销/重做；
  - 空镜库 tab → 区间撤销/重做；
  - 输入框内不拦截，走浏览器原生撤销。
- 区间删除：不弹 confirm，误删用撤销。
- 合并按钮只在首尾相接且两边不是「保留原空镜」时出现。
- 字幕字体切换是按需下载，首次可能等 1~2 秒。
- 时间轴是**双轨**：上轨（原片缩略图）点/拖只动播放头；下轨（空镜块）拖两端改边界，
  下轨空白处拖一下新建区间（至少 8 帧）。两个手势不会再互相抢。
- 右栏宽度 480：面板内滚动，底部「用这条 / 保存字幕」固定；字幕样式面板默认折叠。

---

## 8. 已知限制（对接时别误解）

1. **ASR 不是从零生成**：MiMo 只返回文字，必须已有字幕行（OCR 或 SRT）才能校对。
2. **字幕时间轴覆盖范围**：只覆盖被空镜替换的区间，未替换处原片字幕仍然存在。
3. **历史回退是整份时间轴**：没有“只回退字幕”的单独快照；回退会覆盖当前未保存修改。
4. **区间最短 8 帧**；SRT 导入重叠会裁剪，超时长会在 warnings 里说明。
5. **字由字体**：只在本地/内部服务提供，不能对外分发。
6. **成片复用**：`output.version == project.version` 才直接复用；改时间轴后必须重渲。
7. **粗体开关只影响预览**：字体库里一款字体只有一个字重（特黑体=思源黑体 Heavy），
   libass 不会给单字重字体做伪粗体，所以 ASS 里的 `Bold` 字段出片时看不出区别。
   要更粗/更细得换字体文件。

---

## 9. 联调检查清单

- [ ] 后端 8000 健康：`GET /api/system/health`
- [ ] 前端构建后刷新页面，不是旧 bundle
- [ ] `GET /api/projects/{id}` 能拿到 timeline
- [ ] 分析 job 能完成，进入手动编辑
- [ ] 拖区间边界松手后 version 递增
- [ ] 删除区间后刷新仍为空
- [ ] 字幕样式保存后刷新仍保留
- [ ] 字体切换后 `document.fonts.check('16px "字体名"') === true`
- [ ] 导入 SRT 后行数/时间正确
- [ ] ASR 校对一个临时工程可跑通（注意会写服务端）
- [ ] 历史版本能恢复

---

## 10. 相关文档

| 文档 | 内容 |
| --- | --- |
| `docs/IMPLEMENTATION_STATUS.md` | 当前实现状态、模块地图、缺口 |
| `docs/UI.md` | 页面用法与已知限制 |
| `docs/INTERVAL_EDITING.md` | 区间编辑设计 |
| `docs/SUBTITLE_STYLE_SYSTEM.md` | 字幕样式/字体/断句/ASR |
| `docs/OPENFILM_SUBTITLE_BORROW.md` | OpenFilm 借鉴点 |
| `workspace/agent/api-contract.md` | 更细的字段级契约 |
