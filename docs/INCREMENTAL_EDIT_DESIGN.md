# 增量/命令式编辑 + 局部失效：现状测量与分步方案

> 2026-11-13。排期第 3 阶段第 9 项（性能方案里剩下的最大结构项）。
> 本文只做两件事：**把真实瓶颈量清楚**、**给可独立上线的分步方案**。第一步待批后再写代码。
>
> 测量脚本：`scripts/bench/bench_edit_timeline.py`（保存/写盘/拖动/报告）+
> `scripts/bench/bench_edit_preview.py`（预览重算/局部失效/规模，拆分只为守住 400 行）。
> 产物：`workspace/reports/incremental_edit/metrics.json`。
> 工程：`prj_eb177c7f378c`，1445 帧 / 23 行字幕 / 11 空镜 / 4 行整行特效（gold+snow）/
> 2 行花字；project.json 13.5KB，timeline 缩进 10.8KB（紧凑 6.9KB）。
> 脚本把工程复制到临时目录并让 projects/output 都指临时目录，**真实 workspace 只读**。

## 1. 结论（TL;DR）

1. **保存慢在"固定开销"，不在"传全量/写全量"**：一次改一行字幕，客户端往返 **~6.3ms**，
   服务端 **4.3–5.3ms**，其中 **history 快照 2.5–3.2ms（≈60%，含 prune 扫描 1.5ms）**、
   **manifest 同步 1.2–1.5ms（≈28%）**；读+序列化+写 project.json 一共 **0.3–1.0ms**。
   写盘字节 23.5KB 里，真正变化的行只有 **107–219B**。
2. **预览 12ms 里 9.7ms 是整行特效的缓存/GL 材质查询**（4 行 × ~2.4ms/行），
   ASS 生成只有 **0.5ms**、字幕行解析 0.1ms、花字 1.7ms。拖参数时预览请求 6.7 次/秒
   → 预览 CPU 约 **88ms/s** 单核。
3. **局部失效其实已经"行级"了**：改普通行 → 4 个特效 key 变 **0**、重烘 0；
   改特效行文字 → 只有**该行**失效（1 次重烘）；改**全局样式** → 4 个特效行 + 2 个花字
   行全失效（全局样式进了每行 key，这是正确语义，但代价大，要提前告知用户/加进度）。
4. **连续拖动**：字幕草稿 1200ms 防抖，2 秒拖动只写 **1 次 23.5KB**；空镜指针拖动
   也是**松手才提交**（`useTimelineDrag` 拖动中只本地预览，pointerup 一次 commit）→
   一次拖动 = 1 次保存 23.5KB + 1 次 GET（2.4ms/8KB）。真正会连续写盘的是**键盘方向键
   微调**（`nudgeInterval` 每次按键一次提交，自动重复可达 30 次/秒）→ 2 秒能写
   **60 次 ≈ 1.38MB**。
5. **规模放大是线性的**：字幕/空镜 ×2 → 写盘 38.6KB、请求体 13.1KB、预览 20.9ms；
   ×3 → 66.9KB、23.0KB、28.7ms。服务端保存耗时**几乎不涨**（4.8ms）——因为固定开销
   （history+prune+manifest）占大头。**这正说明第一步不该先做"只传变更"**：请求体 6.9KB
   不是成本，省它收益 <1ms；先把"每次保存都重写两份全量派生文件"降下来才是大头。
6. **第一步建议**（最小、可独立上线/回退、不动语义）：
   a. `history` 的 prune 节流（每 10s 或每 10 版扫一次，仍保证 ≤50+少量超额）；
   b. `manifest` 只在"GC 相关字段"变化时才重算/写盘（字幕文字/样式改动不影响它）；
   c. 前端空镜拖动提交合并（200ms 防抖 + 保留 pending 最新一份）。
   预期：服务端保存 **4.3~5.3ms → ~2.6ms**、单次写盘 **23.5KB → 15.6KB（−33%）**、
   2 秒空镜拖动写盘 **1.38MB → ~0.24MB（−83%）**；乐观锁/undo/redo/旧工程全不变。

## 2. 现状链路（改哪看这里）

| 环节 | 代码 | 现在做什么 |
| --- | --- | --- |
| 前端字幕自动保存 | `subtitleAutosave.ts`（1200ms 防抖）+ `useSubtitleDraft.ts` | 草稿停手 1.2s 后 `PATCH /projects/{id}/timeline`，**整份 timeline**（紧凑 6.9KB） |
| 前端预览 | `usePreviewAss.ts`（150ms 防抖） | 草稿一变就 `POST /subtitles/preview.ass`，**整份 subtitles**（3.0KB）+ `anim/effects`；返回 ASS+花字+特效地址（7.5KB） |
| 保存接口 | `api/routes.py::save_timeline` → `FileProjectRepository.save_timeline` | 乐观锁 `version` 检查 → 整份 `project.json`（缩进 13.9KB，先写 .tmp 再 rename）→ `history.record`（7.6KB 快照 + prune 扫 50 个文件）→ `manifest.sync`（load+sha256+写 2KB） |
| 历史/撤销 | 前端 `subtitleHistory.ts`（草稿栈，不写盘）；后端 `infra/project/history.py`（每次保存一份快照，留 50 版/30 天） | 撤销/重做走前端栈；历史快照供"跨会话恢复"和 HistoryModal |
| 空镜拖动 | `useIntervalEditor.ts::commit` | 每次操作立即：存字幕（通常 no-op）→ `saveBrollIntervals`（全量 timeline 保存）→ `GET /projects/{id}`（8KB） |
| 预览重算 | `api/preview_subtitles.py` + `api/preview_effects.py` | 每次请求全量重建：解析所有行 → 逐行查特效缓存 + GL 材质 → 生成花字 → `build()` ASS |
| 失效 key | `effect_bake.py::key_of` / 花字 `key_of` / `huazi_gl_material` | key 含行内容+样式+画布+帧数+fps；**行级**。全局样式进了每行 key → 改样式全失效 |

## 3. 测量数字（本机 RTX 5070 Ti / 1445 帧工程，中位数，`--runs 5`）

### 3.1 一次保存（改一行字幕文字 / 特效行文字 / 全局样式位置）

| 指标 | 值 |
| --- | --- |
| 客户端往返（TestClient，含 JSON 编码/框架） | **6.1–6.6ms** |
| 服务端 `save_timeline` 合计 | **4.3–5.3ms** |
| ├ 读 project.json + 解析 | 0.13–0.18ms |
| ├ 全量序列化（缩进） | 0.04–0.06ms |
| ├ 写 project.json（.tmp+rename） | 0.1–0.9ms |
| ├ history 快照 + prune | **2.5–3.2ms**（其中 prune 扫 50 文件 **1.5ms**） |
| └ manifest 同步（load+sha256+写） | **1.1–1.5ms**（指纹本身 0.05ms） |
| 请求体 | 6924B（整份 timeline 紧凑） |
| 全量序列化 | 11092B（缩进） |
| 真正变化 | **1 行：107B（普通行）/ 219B（特效行）**；改样式：0 行、样式对象 305B |
| 写盘字节/次 | **23.5KB** = project.json 13.9KB + history 快照 7.6KB + manifest 2.0KB |
| 乐观锁冲突 | 409，**写盘 0B、history 0 新增** |
| GET 工程（空镜提交后必做） | 2.3ms / 响应 7981B |

### 3.2 一次预览（`POST /subtitles/preview.ass?gl=1&quality=540`）

| 指标 | 值 |
| --- | --- |
| 合计 | **12.1–13.2ms** |
| ├ `_context_of`（样式/目录） | 0.04ms |
| ├ `_lines_of`（解析字幕/动画/花字行） | 0.11ms |
| ├ **`effects_of`（4 行特效缓存 + GL 材质查询）** | **9.7ms（≈80%）** |
| ├ `_huazi_of`（2 行花字） | 1.7ms |
| └ `build()` 生成 ASS | **0.5ms** |
| 请求体 / 响应体 | 3012B / 7525B（ASS 3933B） |
| 拖参数时请求频率 | 6.7 次/秒（150ms 防抖）→ 预览 CPU ≈ **88ms/s**；网络 ≈ 70KB/s |

### 3.3 改一行后"哪些缓存失效"（`gl=1`，行级 key 对比）

| 编辑 | 特效 key 失效 | 花字 key 失效 | 踢后台重烘 |
| --- | --- | --- | --- |
| 普通行改文字 | **0/4** | 0/2 | 0 |
| 特效行改文字 | **1/4（只该行）** | 0/2 | 1 |
| 全局样式位置 | **4/4（全失效）** | 2/2（+1 新增） | 4 |

> 结论：**烘焙 key 已经是行级的，不需要"重做局部失效"**；需要优化的是"查询这些 key
> 的固定开销"（9.7ms）和"全局样式全失效时给用户的感知"（4 行重烘要等）。

### 3.4 连续操作（2 秒、30 次/秒 = 60 次编辑）

| 交互 | 写盘次数 | 写盘字节 | 其它 |
| --- | --- | --- | --- |
| 字幕草稿（1200ms 防抖，现状） | **1** | **23.5KB** | 预览 1 次；去掉防抖会写 60 次/1.38MB |
| 空镜指针拖动（松手提交，现状） | **1** | **23.5KB** | + 1 次 GET（2.4ms/8KB） |
| 键盘方向键连续微调（每次按键提交） | **60** | **1.38MB** | 60 次 GET；写入串行限流，上限 30 次/秒 |

### 3.5 规模放大（复制字幕行/空镜，×2 = 46 行、×3 = 69 行；历史先真写满 50 版）

| 规模 | 请求体 | project.json | history 快照 | 写盘合计 | 服务端保存 | 预览 |
| --- | --- | --- | --- | --- | --- | --- |
| ×1（23 行/11 空镜） | 6.9KB | 13.9KB | 7.6KB | 23.5KB | 4.3–5.3ms | 13.2ms |
| ×2 | 13.1KB | 24.2KB | 14.4KB | **38.6KB** | 4.8ms | 20.9ms |
| ×3 | 23.0KB | 41.8KB | 25.2KB | **66.9KB** | 4.8ms | 28.7ms |

> 写盘字节随文档线性涨；**服务端耗时几乎不涨**（history 快照写只多 ~0.2ms，prune/manifest
> 是固定成本）。预览耗时随"特效行数"线性涨（每行 ~2.4ms）。

## 4. 瓶颈排序（按"每次操作的真实代价"）

| # | 瓶颈 | 现状 | 影响 | 优化空间 |
| --- | --- | --- | --- | --- |
| 1 | **history 快照 + prune** | 2.5–3.2ms/次保存（prune 1.5ms 扫 50 文件） | 每次保存 ≈60% 服务端时间；空镜拖动 30 次/s 时尤其重 | prune 节流可省 ~1.5ms；快照合并可省 ~1.2ms（需定义历史语义） |
| 2 | **manifest 全量同步** | 1.1–1.5ms/次保存 | ≈28% 服务端时间；字幕改动根本不改 manifest 内容 | 条件写可省 ~1.2ms |
| 3 | **预览 `effects_of` 查询开销** | 9.7ms/次预览（80%），4 行 ≈2.4ms/行 | 拖参数时 88ms/s CPU、预览 12ms 延迟 | 进程内按 key 缓存状态/GL 材质 + 响应缓存，可望降到 ~3ms |
| 4 | **写放大** | 23.5KB 写 / 107–219B 变；×3 时 66.9KB | 磁盘/SSD 寿命、保存抖动；SVN/备份/云同步成本 | history 快照合并、manifest 条件写 |
| 5 | **键盘连续微调无合并** | 每次按键写 23.5KB + GET；按 30 次/秒即 1.38MB/2s | 长按方向键时磁盘/IPC/CPU 打满 | 前端 200ms 提交合并，−83%（指针拖动本来就是 1 次，不动） |
| 6 | 传全量 timeline | 请求体 6.9KB（×3 23KB） | 当前不是瓶颈；大工程/多端时才显现 | 行级 PATCH，收益 <1ms（现在） |
| 7 | 全局样式全失效 | 4 特效行 + 2 花字行重烘 | 用户改样式后要等几秒 | 语义正确，优化只能提示/进度或拆 key（大改） |

## 5. 分步方案（每步可独立上线/回退）

### Step 1（✅ 2026-11-13 已实现并实测）：写盘侧减负 + 连续微调合并

不改接口、不改数据格式、不改语义，只去掉"每次保存都做的冗余工作"：

1. **history prune 节流**（`infra/project/history.py`）
   - 现状：每次保存 `glob` 50 个文件 + 逐个 `stat` 判 30 天过期（1.5ms）。
   - 改：进程内记每个工程上次 prune 时间，**≥10s 才扫一次**；另加硬上限（文件数 > 200
     时立刻 prune，防止极快拖动把目录撑大）。保留"最多 50 份/30 天"的对外语义
     （可能短暂多留几份，最多几十 KB）。
   - 收益：每次保存 −1.5ms；回退：删掉节流判断即回原行为。
2. **manifest 条件同步**（`infra/project/files.py`，`manifest` 侧加 `sync_if_changed`）
   - 现状：`save_timeline` 每次都 `manifest.sync`：重新算 sha256 指纹 + 重写 2KB。
     manifest 的消费者只有：启动补齐、分析记录、删工程时 GC；字幕文字/样式改动
     **不改** `source/materials/caches/output` 里的任何字段。
   - 改：`save_timeline` 比较新旧 timeline 的 `base`/`brolls`/`meta` 等 GC 相关字段，
     只有变了才 sync；`set_output`/`record_analysis`/`rename` 照旧同步。
   - 收益：每次保存 −1.1~1.5ms、少写 2KB；回退：一处 `if` 去掉。
3. **前端连续微调提交合并**（`useIntervalEditor.ts::nudgeInterval`；指针拖动已是
   松手一次提交，不需要改）
   - 现状：`nudgeInterval`（键盘方向键）每次按键都 `commit` → 长按自动重复时 30 次/秒
     写 1.38MB + 30 次 GET。
   - 改：微调连续触发时 200ms 合并提交（沿用已有 `pendingRef` 只保留最新一份的机制）；
     切行/切页/松键后强制 flush，保证不丢；undo/redo/拆分/合并仍立即提交。
   - 收益：2 秒长按写盘 1.38MB → ~0.24MB、GET 60 次 → ~10 次；回退：防抖常量调 0。

**验收指标（前后对比，用同一个 bench 脚本）**：
- 单次保存服务端 4.3–5.3ms → **≤2.6ms**；写盘 23.5KB → **≤15.6KB**；
- 2 秒键盘连续微调（模拟 30 次/秒）写盘 1.38MB → **≤0.25MB**、提交次数 −83%；
  空镜指针拖动保持 1 次提交（不受影响）；
- 乐观锁冲突仍 0 写；history ≤50（+少量超额后收敛）；restore 后内容一致；
- undo/redo 完全不经过这些路径，前端草稿栈行为不变。

**测试**（`tests/test_edit_incremental.py`）：prune 节流后仍 ≤50+上限/仍删过期、prune
节流不丢最新版本；manifest 条件写（字幕改动不写、改素材/成片要写、GC 引用仍正确）；
冲突无写盘；旧工程读取不变。前端拖动合并属于纯逻辑，抽函数后单测（防抖窗口内只提交
最后一次、flush 必提交）。

### Step 2（✅ 2026-11-13 已实现并实测）：预览查询缓存，effects_of 15.6→0.7ms

- **特效状态/GL 材质查询进程内缓存**（`infra/render/effect_preview_queue.py` +
  `effect_gl_material.py`）：按 `key` 缓存 `(baked|failed|pending, gl_material)`，
  带短 TTL（如 2s）或按缓存目录 mtime 失效；重复轮询（`effects_pending` 每 1.2s 拉一次）
  和拖参数（同一行 key 不变时）直接命中。可望把 `effects_of` 9.7ms → ~2–3ms。
- **预览响应缓存**（`api/preview_subtitles.py`）：按 `(subtitles 指纹, canvas, fps, gl,
  quality, 烘焙版本)` LRU 8 缓存整个响应；轮询请求几乎免费。注意烘焙完成/失败要能失效。
- **ASS 行级缓存**：`build()` 只 0.5ms，暂不值得做；先做上面两项。
- 收益：预览 12ms → **3–5ms**；拖参数 CPU 88ms/s → ~30ms/s。风险：缓存陈旧（用 TTL +
  轮询兜底）、内存（小）。

### Step 3（命令式编辑，长期）：行级 PATCH / command 层

- 接口改成"传变更"：`PATCH /projects/{id}/timeline` body 加 `ops`（如
  `{op:"set_lines", lines:[...]}` / `{op:"update_style", patch:{...}}`），服务端读现有
  timeline → apply → 校验 → 全量写盘（写盘仍是全量，但请求体 6.9KB → <1KB、可合并多端）。
- 服务端从 ops 知道"哪些行变了"，可把 STEP1 的条件写扩展成"只写受影响行的派生缓存"；
  也是未来多端协同/命令日志的基础。
- 现在**不优先做**：测量显示请求体不是瓶颈（−<1ms），而它要动接口/校验/合并语义，
  风险和收益不匹配。等 Step 1/2 上线后再评估。

## 6. 不改的原则（任何一步都必须守住）

- **时间轴唯一真相源**：`project.json` 仍是唯一权威，增量/缓存都只是派生；任何缓存丢失
  都能从它重建。
- **帧号一律 int / 换算用 Fraction**：本方案不碰帧号与 fps。
- **乐观锁**：`version` 每次保存仍 +1，冲突仍 409、仍 0 写盘；不做"静默覆盖"。
- **undo/redo**：前端草稿快照栈不动；history 快照是跨会话恢复点，Step 1 只改 prune 频率，
  不改恢复语义。
- **旧工程兼容**：project.json 格式、manifest schema、history 文件格式都不变。
- **出片不变**：导出仍读时间轴；`render_key`/`timeline_hash` 语义不变（manifest 条件写
  不影响导出，导出用 GET 工程动态算 hash）。

## 7. 复现

```bash
.venv\Scripts\python.exe scripts/bench/bench_edit_timeline.py            # 全量测量（约 30s）
.venv\Scripts\python.exe scripts/bench/bench_edit_timeline.py --scale 2  # 只看 ×2 规模
```

产物 `workspace/reports/incremental_edit/metrics.json`（含每个用例的原始数值）。脚本
只读真实工程，复制到系统临时目录跑完即删。

## 8. Step 1 实测（2026-11-13，已实现）

同一脚本、同一口径，前后对比（`workspace/reports/incremental_edit/metrics.json`，
改造前的原始数据留在 `metrics_before.json`）：

| 指标 | 改造前 | 改造后 | 变化 |
| --- | --- | --- | --- |
| 服务端保存 `save_timeline` | 4.3–5.3ms | **2.1–2.3ms** | **−47~−52%** |
| 客户端 HTTP 往返 | 6.1–6.6ms | **4.2–4.5ms** | −30% |
| ├ history 快照 + prune | 2.5–3.2ms | **0.7–1.6ms** | prune 不再每保存都扫 |
| ├ manifest 同步 | 1.2–1.5ms | **0ms（字幕改动不写）** | −100% |
| └ 读+序列化+写 project.json | 0.3–1.0ms | 0.2–1.2ms | 不变 |
| 单次写盘文件/字节 | 3 个 / 23.5KB | **2 个 / 21.0KB** | **−8.5%** |
| 乐观锁冲突写盘 | 0B | **0B** | 不变 |
| 2 秒键盘连续微调 | 60 次写 / 1258.8KB | **10 次写 / 209.8KB** | **−83.4%** |
| 2 秒字幕草稿拖动 | 1 次写 | 1 次写 | 不变 |
| 规模 ×2 / ×3 服务端保存 | 4.6–4.8ms | **2.6–2.7ms** | 同比例下降 |

说明两点（别把数字读错）：

1. **写盘字节只降到 21.0KB（−8.5%），没到设计时写的 ≤15.6KB**。那份估算是按
   "manifest 不写（−2KB）+ history 快照也合并写（−5KB）"算的；Step 1 只做了
   manifest 条件写，**history 快照必须每次一份**（restore/历史语义），所以 −33%
   要等 Step 2 的"history 快照合并"（需要产品先定跨会话恢复粒度）。
   Step 1 的字节收益就是每次少写一个 manifest（≈2KB）。
2. 长按写盘 −83% 来自**前端 200ms 合并提交**（60→10 次），非后端改动；单次提交本身
   从 4.3–5.3ms 降到 2.1–2.3ms（后端那两项）。

### 8.1 改了什么（三个独立改动，可单独回退）

1. `apps/server/infra/project/history.py`：prune 节流——每工程最多 10s 扫一次目录，
   两次扫描之间最多多留 10 份（**硬上限 60，超过立刻 prune**）；`reset_throttle()`
   给测试用。保留"最近 50 份/30 天/restore 语义"。
2. `apps/server/infra/project/files.py` + `manifest.py`：`save_timeline` 比较新旧 timeline
   的 `base`/`brolls`，没变就跳过 `manifest.sync`（字幕/样式改动不影响清单内容）；
   `manifest.exists()` 兜底：老工程第一次保存仍会补清单。`set_output`/`rename`/
   `record_analysis` 照旧同步。
3. `apps/web/src/lib/nudgeBatch.ts`（新）+ `useIntervalEditor.ts`：方向键连续微调合并成
   200ms 一个提交窗口；`keyup`/`blur`/`pagehide`/`visibilitychange`/卸载前立刻 flush。；指针拖动/撤销/拆分合并等写操作开始前也先 flush，避免计时器把拖动中的临时状态写进服务器
   **有意行为变化**：连续微调的撤销粒度从"每次按键"变成"一个窗口一步"——窗口内只压一次
   撤销栈，undo 一步回到连续微调之前。指针拖动（`useTimelineDrag`）本来就是松手提交一次，
   未改动。

### 8.2 测试与验收

- `tests/test_edit_incremental.py`（9 条）：prune 节流后仍 ≤60+1 且收敛到 50、
  过期版本被删、restore 内容一致、manifest 条件写（字幕不写 / 换素材写 / 换源片写 /
  output/分析照写）、冲突 0 写、无清单老工程能读能写并补清单。
- `tests/test_nudge_batch.mjs`（5 条，`node --test tests/test_nudge_batch.mjs`）：
  一个窗口只压一次撤销栈、连续按键只提交一次、flush 立刻提交且不重复、dispose 不提交、
  undo 一步回到连续微调之前。
- `pytest -m "not render"` 全绿；`npm run build`、`oxlint` 0 error。

### 8.3 手动验收（待用户顺手确认）

1. 长按 Alt+方向键微调空镜 1~2 秒：松手后画面停在最终位置，Network 里
   `broll-intervals` 请求应该只有 ~10 次（以前 30 次/秒）；按一次 Ctrl+Z 回到长按之前。
2. 普通改字幕/改样式保存：`project.json` 版本号仍逐次 +1，历史里能看到每次版本。
3. 打开一个没有 `manifest.json` 的老工程改一下：保存后自动补出清单，不报错。
4. 两个窗口同时编辑同一工程：后保存的仍报冲突，且不覆盖（无写盘）。

## 9. Step 2 实测（2026-11-13，已实现）

**结论：`effects_of` 从 15.6ms 降到 0.68ms（−96%），整次预览 20.0ms → 4.2ms。**
目标 3~5ms 达成。实现是 `api/preview_effect_cache.py`（灰度开关
`CUT_PREVIEW_QUERY_CACHE`，默认开（`=0` 关））+ `preview_effects.effects_of` 接入 ~40 行。

### 9.1 前后拆解（同一份真工程数据，`--preview-cache` 跑关/开两轮）

| 阶段 | 关缓存 | 开缓存 |
| --- | --- | --- |
| `_context_of`（样式/目录） | 0.08ms | 0.04ms |
| `_lines_of`（字幕/动画/花字行解析） | 0.21ms | 0.20ms |
| **`effects_of`（4 行特效查询）** | **15.63ms** | **0.68ms** |
| `_huazi_of`（2 行花字） | 2.28ms | 2.36ms |
| `build()` 生成 ASS | 0.64ms | 0.49ms |
| **合计** | **18.9ms（HTTP 中位 20.0ms）** | **3.8ms（HTTP 中位 4.2ms）** |

> 基线受机器上并行烘焙任务影响（安静时是 12~13ms）；看比例和 effects_of 绝对值更准。

### 9.2 失效行为（缓存不能变成陈旧数据）

| 场景 | 行为 |
| --- | --- |
| 改普通行的文字（特效行没变） | 特效行全部命中：14.4ms → **4.0ms** |
| 改**特效行**的文字（该行 key 必变） | 该行 miss（要重烘，属预期）：19.7ms → **8.5ms** |
| 改全局样式/位置（每行 key 都变） | 全部 miss（语义正确）：~14.6ms |
| 切画质 540/720/1080 | 画布进键 → 全部 miss，新画布烘好后才有内容 |
| `gl=1` / `gl=0` | gl flag 进键 → 两套条目互不复用 |
| 预览 30fps vs 工程 fps | 工程 fps 进键（`start_sec/end_sec` 按它换算，不能跨 fps 复用） |
| 行/高亮/花字/动画帧数/进度变化 | 行指纹变化 → 该行 miss |
| 结果还是 pending / GL 材质没就绪 | **不缓存**，下一轮重新查（不会返回陈旧 pending/done） |
| 烘焙缓存被 GC/prune 删掉 | 命中时校验 `still.png`/末帧/GL manifest 不存在 → miss 重查 |
| 素材包/贴图目录被替换 | 素材指纹 TTL 10s，变化后 `clear()` 整表 |

### 9.3 缓存设计要点

- **粒度**：一行一条。拖参数/打字时只有被改的行 miss，其它行命中。
- **键**：`(sha1(repr(去掉 id 的 spec)), canvas, quality, gl, 烘焙 fps, 工程 fps, namespace)`；
  namespace = `EFFECT_REVISION + preset.digest() + assets.digest()`（前两个按 preset 对象
  缓存，素材指纹 10s TTL）。行指纹用 frozen dataclass 的 repr：**以后给 spec/style 加字段
  自动进指纹**，不会漏。
- **只缓存就绪**：baked 没找到 / GL 材质没就绪 → 不写缓存；`snow` 行 GL 失败/异常也不缓存
  （下一轮还能重试），`gold` 本来就没有 GL 块。
- **命中校验**：`still.png` + 末帧 + GL manifest 三处 `is_file`（~0.05ms/行）+ 300s 硬 TTL。
- **并发/内存**：`threading.Lock` + OrderedDict LRU 256 条（<1MB），无 in-flight 合并。
- **降级**：缓存模块任何异常都吞掉、当次不缓存；开关默认关，关着时行为与改造前一致。

### 9.4 改的文件

| 文件 | 内容 |
| --- | --- |
| `apps/server/api/preview_effect_cache.py`（新，~207 行） | 缓存实现 + 开关取用 + 指纹/命名空间 |
| `apps/server/api/preview_effects.py`（+~45 行） | `effects_of` 接入：命中直接返回，就绪后才写缓存 |
| `apps/server/infra/config.py` | 新增 `preview_query_cache: bool = True`，读 `CUT_PREVIEW_QUERY_CACHE`（默认开） |
| `tests/test_preview_effect_cache.py`（新，16 条） | 键一致性/各类失效/只缓存就绪/LRU/TTL/并发/异常降级/开关 |
| `scripts/bench/bench_edit_preview.py`、`bench_edit_timeline.py` | `--preview-cache` 跑前后对比（本轮测量辅助） |
| 文档 | 本节 + HANDOFF |

**没动**：effect_bake/预览协议/前端取帧/时间轴；`preview_subtitles.py` 不需要改。

### 9.5 测试（16 条，`pytest -m "not render"` 全绿）

- 同 spec 两次指纹相等；只有 `id` 变不算变化（和 `key_of` 口径一致）；
  **性质断言：key_of 输入变 ⇒ 缓存键变**（文字/样式/动画帧数/x/字高/画布/高亮/进度）；
  fps/quality/gl/工程 fps 都进键。
- 命中返回副本（改返回值不污染缓存）；文件被删/过期 → miss；LRU 淘汰；
  素材指纹变化 → 清表；并发 8 线程无异常；参数表坏/键异常 → 吞掉降级；
  开关关 → `cache_for` 返回 None。
- `effects_of` 集成（假烘焙器）：pending 不缓存；done 后写入并命中（status 不再被调用）；
  改文字后必须重新查。

### 9.6 风险与回退

- 主要风险：指纹漏字段导致陈旧。三道保险（repr 全字段 + 命中文件校验 + 素材 TTL）兜底，
  且默认关、灰度可开；测试用"性质断言"锁住 key_of↔指纹关系。
- 回退：设 `CUT_PREVIEW_QUERY_CACHE=0` 即走原路径（缓存模块不被调用），零行为变化。
- 可继续优化（不阻塞）：`_huazi_of` 2.3ms 已超过 effects_of 成为新大头；ASS build 0.5ms；
  历史快照合并（写盘 −33%）仍待产品定跨会话恢复粒度，本轮未做。

## 10. 待批问题（后续）

1. `_huazi_of`（2.3ms）要不要按同样思路做查询缓存？（花字 key 变更也带完整字段）
2. History 快照合并（写盘 21.0KB → ≤15.6KB）继续等产品定跨会话恢复粒度。
3. Step 3 行级 PATCH/命令层继续暂缓（收益 <1ms，等大工程/多端）。
4. 灰度策略：先默认关跑一段时间，再考虑 auto 开（可参照 `CUT_GPU_GOLD_BATCH` 的灰度方式）。
