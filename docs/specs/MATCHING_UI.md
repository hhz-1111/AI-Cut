# 分镜配空镜：两种模式与前后端对接

> 用户 2026-10-18 定的用法：**① 全自动换空镜；② 我只做切分，用户手动挑空镜**。
> 这份文档给下一个会话看：接口、数据长什么样、前端怎么接、哪些还没做。
> 相关：`docs/MATCHING.md`（配镜算法/素材库约定）、`docs/HANDOFF.md`

---

## 一、两种模式（同一份分镜计划）

```
选源片 → 【拆分并配空镜】后台任务
        → 分镜面板（原片空镜段 + 每段分类 + 自动挑好的素材）
        → 全自动：直接【采纳自动方案】
        → 半自动：点任意一段 → 从同项目同分类素材里【换素材】→【采纳方案】
        → 写进时间轴 → 出片
```

- **全自动**：系统按"原片思路 + 文案 + 剪辑风格 + 跨片去重"配好，用户点一下采纳。
- **半自动**：切分和分类由系统做；用户点某一段，候选只列**同项目、同分类**的素材，
  选完就替换这一段。两种模式可以混用（一部分自动、一部分手动）。

---

## 二、接口

### 1. 提交配镜任务（异步）

```
POST /api/projects/{id}/match
→ 202 {"job_id": "job_xxx", "status": "running"}
```

原因：检测+读字幕+配镜要几分钟，同步 HTTP 会被浏览器/代理超时。任务在进程内线程池跑，
**服务重启后 job 会丢**（整条计划缓存还在磁盘上，重跑能命中）。

### 2. 查任务进度

```
GET /api/jobs/{job_id}
→ {
    "job_id": "job_xxx",
    "kind": "match",
    "status": "running" | "done" | "failed",
    "progress": 0~100,
    "message": "配镜 3/9",
    "error": "",                       // failed 时是给人看的一句话
    "result": null | 分镜计划           // done 时才有
  }
```

前端每 1.2 秒轮询一次；切工程会作废旧轮询（`matchToken`），不会把结果写到新工程。

### 3. 手动换素材的候选列表

```
GET /api/materials?project=普拉提&category=利益点&exclude=sample_v01
→ [ {asset_id, filename, category, category_short, frames, duration_sec, ...} ]
```

- 只返回**登记过的空镜分类**里的素材；项目/分类过滤在 ffprobe 之前做（不会探测整个库）。
- 传空串 = 不过滤（项目内全部空镜素材）。
- 同一个 asset_id 的 `content_hash` 相同的多份（两个项目复制）分别列，属于各自项目。
- `profiled=true` 表示这条素材已有画像；没画像的不会被自动配镜选中。

### 3.1 给素材建画像（用户加了新素材之后）

```
POST /api/materials/profile
→ 202 {"job_id": "job_xxx", "status": "running"}
```

- 后台跑，`GET /api/jobs/{job_id}` 看 `progress` / `message`。
- 只给**没有画像**的素材调模型；已有画像按内容哈希复用（同一段复制到两个项目只读一次）。
- 结果：`{"entries": 88, "profiles": 88, "asked": 0, "skipped": []}`
  - `asked` = 这次实际花了模型调用的条数
  - `skipped` = 读不出来的文件
- 缓存：`workspace/materials_profile.json`，按内容哈希存。
- 没有 key 时接口直接 422（不会把任务跑起来才失败）。
- 界面入口：工作台右上「更新素材画像」，进度条显示「读懂素材 x/y」。

### 4. 采纳（写时间轴 + 补字幕）

```json
POST /api/projects/{id}/apply-plan
{
  "version": 5,
  "job_id": "job_xxx",
  "overrides": {"3": "普拉提/利益点/10月17日 (1)(1)"}   // 段下标 → 手动换的素材
}
→ {
  "version": 6,
  "brolls": 9,
  "subtitle_lines": 33,
  "warnings": []
}
```

后端一次完成（`api/routes_apply.py`）：

1. 从 job 拿分镜（服务重启 job 没了会 409，提示重新拆分；计划缓存会命中）
2. 计划 → brolls（`domain/video/apply_plan.py`）
   - **自动段**：每段拆好的 pieces 原样写（带 `src_in_frame`，精确到帧）
   - **手动段**：整段用用户选的那一条，`src_in_frame=0`；素材比区间短就循环
3. **校验手动素材**：必须存在、和片子同项目、必须是空镜分类里的、循环次数 ≤ 上限
4. **补字幕**（`domain/video/subtitle_plan.py`）：
   - 只给**被空镜盖住的区间**补新字幕
   - 起止用字幕自己的真实切换帧；跨区间边界会裁到边界内
   - 相邻字幕之间 ≤15 帧的小空档接上（防闪烁）；大空档不动（那是没被替换的区域，
     原片字幕还在，补上去会重影）
   - 写入 `timeline.subtitles = {enabled: true, lines: [...]}`
5. 记进跨片去重历史（手动换的素材也算"用了"）
6. 保存时间轴（乐观锁；版本对不上 409）

`brolls` 的每一段：

```json
{
  "id": "br_plan_3_1",
  "start_frame": 859,
  "end_frame": 947,
  "status": "suggested",
  "asset": {"asset_id": "普拉提/对着手机练习/10月17日 (1)(8)", "src_in_frame": 0},
  "fit": {"mode": "cover_crop"},
  "locked": false
}
```

- **采纳是整体替换 `brolls`**：这次分镜就是全部要换的段，旧 brolls 会被覆盖（总时长不变）。
- 采纳和检测建议一样，都是"机器给方案、人来拍板"，必须点按钮才写。
- 实测：9 段自动 + 1 段手动 → `brolls=9`、`subtitle_lines=33`，出片 2039 帧无提醒。

---

## 三、分镜计划的数据（`result`）

```json
{
  "project": "普拉提",
  "total_frames": 2039, "fps": 30.0, "total_sec": 67.97,
  "cached": false,
  "elapsed_sec": 421.8,
  "segments": [
    {
      "start_frame": 859, "end_frame": 947,
      "start_sec": 28.63, "end_sec": 31.57, "duration_sec": 2.93,
      "script": "什么时候想练了，拿起手机，哎 就可以跟练",
      "scene": "一名女性在室内做健身动作，对着手机支架…",
      "strategy": "居家手机跟练",
      "mode": "按原片思路",
      "category": "对着手机练习",
      "category_short": "手机跟练",
      "pieces": [
        {"asset_id": "...", "filename": "10月17日 (1)(8).mp4",
         "category": "对着手机练习", "category_short": "手机跟练",
         "start_frame": 859, "end_frame": 947,
         "start_sec": 28.63, "end_sec": 31.57, "src_in_frame": 0}
      ]
    }
  ]
}
```

- 每段起止 = **原片那个空镜镜头的起止**（不是按句子/平均时长切）。
- `category/category_short` 来自素材库文件夹和 `config/projects.json` 的 `short`。
- `mode` 取值：`按原片思路` / `按原片思路（库不够，允许跨片复用）` / `文案兜底（库里没有同思路的）`。
- `cached=true` 表示整条计划命中缓存（检测/读字幕/配镜都跳过了）。

---

## 四、代码在哪

| 层 | 文件 | 干什么 |
| --- | --- | --- |
| API | `apps/server/api/routes_match.py` | 提交任务、查进度 |
| API | `apps/server/api/matching_pipeline.py` | 真正流水线：检测→字幕→打标→配镜→缓存 |
| API | `apps/server/api/routes_apply.py` | 采纳：写 brolls + 补字幕 + 校验 + 跨片记录 |
| API | `apps/server/api/routes_assets.py` | `/materials`（可按项目/分类过滤，带 profiled）+ 画像任务 |
| 领域 | `apps/server/domain/video/plan.py` | 分镜结构（每段/每片） |
| 领域 | `apps/server/domain/video/apply_plan.py` | 分镜计划 → brolls（自动/手动） |
| 领域 | `apps/server/domain/video/subtitle_plan.py` | 只给替换段生成新字幕 |
| 领域 | `apps/server/domain/video/matching.py` | 逐段配镜编排（支持进度回调） |
| 基础设施 | `apps/server/infra/jobs.py` | 进程内后台任务（单工作线程） |
| 基础设施 | `apps/server/infra/video/plan_cache.py` | 整条计划缓存 |
| 前端 | `apps/web/src/components/MatchPanel.tsx` | 分镜条 + 逐段列表 + 手动换素材 |
| 前端 | `apps/web/src/components/MaterialChooser.tsx` | 同分类素材选择器 |
| 前端 | `apps/web/src/lib/planTimeline.ts` | 前端状态：手动素材类型/循环次数提示 |
| 前端 | `apps/web/src/hooks/useWorkspace.ts` | 提交任务/轮询/采纳 |

---

## 五、怎么验证

```powershell
# 1. 起服务
.venv\Scripts\python.exe -m uvicorn server.api.web:create_web_app --factory --port 8000 --app-dir apps

# 2. 打开 http://127.0.0.1:8000
#    建工程 → 选源片（sample_v01）→ 点「拆分并配空镜」
#    看进度条 → 分镜面板 → 点一段 → 换素材 → 采纳 → 出片

# 3. 接口单独验：
#    POST /api/projects/{id}/match       拿 job_id
#    GET  /api/jobs/{job_id}             看 progress/result
#    GET  /api/materials?project=普拉提&category=利益点
#    POST /api/projects/{id}/apply-plan  {version, job_id, overrides}
```

后端自动化测试：`tests/test_jobs.py`（任务进度/失败）、`tests/test_plan_cache.py`
（缓存 key 失效）、`tests/test_plan.py`（分镜结构）、`tests/test_matching_cache.py`、
`tests/test_apply_plan.py`（计划→brolls / 只给替换段补字幕）。

---

## 六、已知限制 / 还没做

1. **手动换整段只选一条素材**：素材短了就循环；循环次数超过上限（2 次）后端 apply-plan
   会直接 422，让你换一条长点的。以后可以支持"一段里拼多条"。
2. **采纳会整体替换已有 brolls**：不是在现有时间轴上追加。手工改过的段会被覆盖。
3. **任务只在内存**：服务重启 job 丢失（计划缓存在磁盘，重跑命中）。apply-plan 拿不到
   job 会 409 提示重新拆分。
4. **没有缩略图**：候选列表现在显示文件名/帧数，不能看画面。做缩略图要新增接口抽帧。
5. **字幕只能是全局样式 + 读到的字号**：逐行颜色/金色这些原片细节没复刻
   （`StyleTemplate` 支持，但 apply-plan 没给每行指定颜色）。
6. **采纳后不自动出片**：用户点「出片」。
7. **不能撤销单段**：只能重新拆分或重新采纳；时间轴版本历史也还没有。
8. **没有"项目未识别时手动指定项目"入口**：认不出项目会直接 422。
9. **apply-plan 的 job 结果没持久化**：刷新/重启后要重新拆一次（计划缓存秒回）。
10. **手动换素材没有"其他分类"兜底**：候选只列同分类；想要全项目素材还没有入口。
11. **素材画像按钮已加**：工作台右上「更新素材画像」，进度条和任务轮询复用配镜那一套。
12. **没有素材上传/删除接口**：新素材仍要手工放进 `library/<项目>/<分类>/`。

---

*最后更新：2026-10-18*
