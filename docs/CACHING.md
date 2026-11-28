# 缓存设计：哪些能复用、什么会让它失效

> 2026-11-06 整理。用户反复问"工程和工程、片和片之间缓存是不是独立的，不要老是重新出片"，
> 这份文档把每层缓存的 key、失效条件、以及**不要动的地方**写清楚。
> 改任何缓存 key 之前先读本文，并且想清楚：会不会让所有老片子的缓存一起作废。

---

## 一、现在有哪些缓存

| 缓存 | 存在哪 | key 里有什么 | 什么会让它失效 |
| --- | --- | --- | --- |
| 整条分镜计划 | `workspace/plan_cache/<sha>.json` | 源片内容哈希 + **本片所属项目的配置指纹** + **本项目素材画像指纹** + 打标/配镜/文案提示词版本 + 检测切分版本 + 模型名 + 脚本版本 + 标准答案库哈希 | 本片换源片；本项目改分类/说明/老师；本项目素材增删改；上面任一版本号变；`plan_cache.VERSION` 改 |
| 最近一次方案（apply 兜底） | `workspace/last_plans/<sha>.json` | 工程 id（哈希后当文件名） | 仅该工程重新分析时覆盖；**不带版本校验**，服务重启后仍能套用 |
| 检测结果 | `workspace/detection_cache/<sha>.json` | 切分算法版本 + 源片路径 + mtime + size + 总帧数 | 源片文件被替换；切分/分类提示词/模型版本变 |
| 读画面字幕 | `workspace/video_scripts.json` | asset_id + 源片内容哈希（`CACHE_VERSION` 一起） | 换源片内容；OCR 口径版本变 |
| 画面打标（原片空镜→分类） | `workspace/scene_labels_cache.json` | 打标提示词/模型版本 + **本项目分类清单指纹** + 每段文字内容哈希 | 某项目改分类说明只作废**这个项目**的条目；别的项目条目保留 |
| 文案理解（每段说谁/说什么） | `workspace/copy_readings.json` | asset_id + 源片内容哈希 + **项目 id + 分类说明指纹** | 本片内容变、本项目分类说明变 |
| 逐段配镜（模型挑素材） | `workspace/matching_picks_cache.json` | 文案 + 候选素材画像（本项目 20 条）+ 已用素材 + 指导语 + 模型/提示词版本（内容寻址） | 这段话/候选/指导变化才重问；别段/别片不影响 |
| 素材画像（读懂画面） | `workspace/materials_profile.json` | 素材内容哈希 | 提示词/抽帧方式版本变；同一内容只问一次（复制到两个项目也共用） |
| 字幕样式量测 | `workspace/cache/style_probe/<sha>.json` | 源片路径 + mtime + size + 样本文字 + 量测版本 | 换源片/换样本/版本变 |
| 成片（出片复用） | `workspace/projects/<id>/project.json` 的 `output` | 工程内的 `timeline_hash`（时间轴内容指纹）+ 角标 `render_key`/设置 + 渲染流水线版本 | 时间轴内容变、角标开关变、渲染流水线版本变；**别的工程出片不动它** |
| 出片/分析任务 | 进程内存（服务重启就没了） | job_id | 服务重启；计划/检测缓存兜底，重跑通常秒回 |

## 二、从成熟方案借来的四条原则（对应到本仓库）

成功案例：Bazel/Buck 的 action cache、ccache、Docker layer cache、Nix、Turbo/Nx 的 task hash、
DVC/MLflow 的 stage cache、剪映/达芬奇的代理与渲染缓存、ComfyUI 的节点缓存。

1. **key = 输入闭包的指纹，而不是"版本号"或"全局状态"**
   - Bazel/Turbo：key 由输入文件内容 + 命令 + 环境变量算出，输入没变就命中。
   - 本仓库：计划缓存曾经用"整个 projects.json + 整个 materials_profile.json 的哈希"，
     等于把**全库**塞进每片子的输入闭包 → 任何项目加素材，所有片子作废。
     现在 `api/match_cache_key.py` 只收本片源片 + 本项目配置 + 本项目素材（见 4.6），
     检测切分版本也进 key（检测缓存作废时计划一起作废）。
2. **按内容哈希，不按路径/时间戳**
   - Docker/Nix/Git 都是内容寻址；ccache 对预处理后的源码哈希。
   - 本仓库：源片用 sha256；素材画像按内容哈希（复制到两个项目只问一次）。
     检测缓存还留着"路径 + mtime + size"（历史原因，见"可优化"）。
3. **"元数据快速校验"和"昂贵计算"分开**
   - Turbo 用文件清单哈希先判断不跑任务；NLE 用代理/缓存标记先判断不重渲。
   - 本仓库：出片复用先比 `timeline_hash` + `render_key`，不相等才渲染；
     计划缓存命中前先读按片缓存的检测/字幕（便宜），避免重新调模型。
4. **版本化 + 原子写 + 可实现的人工失效**
   - 提示词/模型/算法版本一律进 key（改了就自动作废）；写盘先写 `.tmp` 再替换。
   - 留一个人工出口：分析页「重新分析」、出片页「重新出片」可以无视缓存。

## 三、出片复用的新规则（2026-11-06）

以前只看 `output.version === project.version`：重新分析/套用方案会让版本 +1，
哪怕时间轴内容一个字没变也会重渲一遍。现在后端在工程详情里给出 `timeline_hash`
（时间轴内容的 sha256，键顺序无关），出片元数据里也记一份：

- 两边都有 `timeline_hash` → 比较内容指纹；
- 老成片没有 → 退回版本号比较，不会因为加了这个字段就不能复用；
- 角标设置（`render_key` / `settings`）和渲染流水线版本（`r10`）照旧必须一致。

改名不影响 `timeline_hash`，所以重命名工程不会让成片重渲。

## 四、还能优化什么（按性价比排序，尚未做）

1. **检测缓存按内容哈希**：现在是"路径 + mtime + size"，同尺寸文件被极快覆盖时理论上
   可能撞 key（2026-11-06 修了一个同款测试偶发）。可以改成内容哈希，同时保留旧 key
   做一次迁移读取，避免让现有片子重跑检测。
2. ✅ **缓存回收（GC）**（2026-11-13 已做）：`scripts/prune_caches.py` 默认只干跑，
   `--apply` 才删；分析缓存按"没工程引用 + 超过 N 天"标记-清除（`plan_cache` /
   `detection_cache`），媒体缓存（`cache/preview_proxy` / `cache/effect` / `cache/huazi`）
   按"预算 + 年龄 + 保护期 + LRU + 档位优先"回收，做法见第七节。
   `matching_picks_cache` / `scene_labels_cache` / `copy_readings.json` 仍是聚合文件、
   只增不减，动它得先想清楚会不会连累别的工程，留给后续。
3. **命中率统计**：每次分析/出片记一行"命中哪层、省了多少秒"，出个
   `/api/system/cache-stats` 或设置页小面板。现在"为什么又重跑了"只能靠人猜。
4. **两段式计划缓存（快速路径）**：现在命中计划缓存前要先读检测/字幕缓存；
   如果检测缓存被清掉而计划还在，会先花一次检测/OCR 的钱。可以存一份轻量
   "片子 → 项目 + 输入指纹" 的索引，先判计划是否还有效，再决定要不要检测。
   （计划 key 里已经加了检测切分版本，至少不会出现"检测作废了还在用旧计划"。）
5. **出片输入闭包再扩一层**：`timeline_hash` 只覆盖时间轴内容。源片/空镜素材文件
   被**同名覆盖**时成片不会失效（和旧逻辑一样）。可以把用到的素材内容哈希也记进
   出片元数据，比较时一起看；代价是每次打开出片页要多读一遍素材索引（有缓存，便宜）。
6. **多机共享缓存**：如果以后团队多台机器一起用，可以把 `workspace/*cache*` 放到共享盘
   或做一层远程缓存（Bazel remote cache 的思路）。现在单机/共享目录已经够用。

## 五、不要动的地方（踩过的坑）

- **不要把整个 `projects.json` / `materials_profile.json` 的文件哈希塞进计划 key**：
  会让"别的项目加一条素材 = 所有片子重新分析"，用户 2026-11-06 明确反馈过。
- **不要把项目分类指纹放进打标缓存的整份 `version`**：A/B 项目交替跑会互相作废，
  改放每条记录的 key 里（见 `scene_label_cache.py`）。
- **别用版本号单独判断成片能否复用**：版本号会被"重新分析/套方案"顶上去，内容可能没变。
- **换缓存 key 口径必须同时升 `VERSION`**，否则旧文件会被当成新格式读。

## 六、草稿文件夹与按引用回收（2026-11-07 方案 C）

- 每个工程一个草稿文件夹：`workspace/projects/<工程 id>/`，里面有 `project.json`、
  `manifest.json`、`history/`、`output/`。整包可拷贝/备份。
- `manifest.json` 记这个工程引用了哪些缓存对象（`plan_cache/<key>.json`、
  `detection_cache/<hash>.json`）、源片、空镜素材、成片指纹。
- 删工程：删草稿文件夹 + 它的 `last_plans` 快照，然后按 manifest 做"标记-清除"：
  **只删它独占的缓存对象**，别的工程还在用的保留。
- 定期回收：`scripts/prune_caches.py`（默认 dry-run，`--apply` 才删），
  清"超过 N 天 + 没有任何工程引用"的缓存。
- 只回收"一个对象一个文件"的缓存目录；`video_scripts.json` 等聚合文件不动。

## 七、媒体/渲染缓存的预算回收（2026-11-13）

三档画质（540/720/1080）上线后，预览代理和整行特效/花字烘焙会按档位多份并存；
不给上限就会无界增长。现在由 `scripts/prune_caches.py` + `infra/project/cache_budget.py`
按预算回收，**默认只出计划，`--apply` 才删**。

| 目录 | 默认预算 | 上限年龄 | 保护期 | 条目单位 | 删除顺序 |
| --- | --- | --- | --- | --- | --- |
| `cache/preview_proxy` | 1024MB | 30 天 | 3 天 | 顶层 mp4 | 先 1080p-fallback → 720p → 540p，同档最旧先删 |
| `cache/effect` | 2048MB | 30 天 | 3 天 | 顶层 key 目录（整目录计大小） | 最旧先删 |
| `cache/huazi` | 1024MB | 30 天 | 3 天 | 顶层 png + `baked/<key>/`、`chars/*.png`、`gl/<key>/` 等子条目 | 最旧先删 |

- 规则：先删超龄的；仍超预算就在保护期外的条目里按上面的顺序删到预算内。
  **保护期（默认最近 3 天）内一律不动**；`--keep <路径>` 保护的条目（同路径、祖先/后代）也不动，
  出片/预览正在用的代理和 key 由调用方传进来。
- 档位识别：代理文件名是 sha1，看不出档位；回收时读 mp4 头的 `tkhd` 高度
  （540/720/更高），不依赖 ffprobe（脚本要在没装 ffmpeg 的机器上也能跑）。
- 危险路径防护：只认 `cache/preview_proxy`、`cache/effect`、`cache/huazi` 三个白名单目录，
  命令行没有自由目录参数；解析后必须严格在 workspace 内，符号链接/Windows 联接点一律跳过，
  删每条之前再校验一次；`workspace/projects`、`workspace/library`、成片目录永远不在白名单里。
- 开发调参垃圾：`cache` 顶层**除产品白名单（`huazi`/`effect`/`preview_proxy`/`style_probe`）
  以外的目录全部当候选**，报告里分「调参残留」（`huazi_bake*`、`probe*`、`thumb_probe`、
  其它 `huazi_*`）和「未知」两类，带大小和代码引用检查；只有 `--apply --dev-junk` 才删，
  删前会查 `apps/` + `scripts/` 里有没有代码把这些目录名当缓存路径用（`HuaziBaker` 之类
  类名/模块名不算），有引用的拒绝删。「未知」类要人确认后再删。
- ⚠️ `cache/style_probe` 名字像调试目录，其实是**产品缓存**（`infra/subtitle/measure_cache.py`
  的字幕样式量测结果），只在报告里提示，永不删。
- 命令：
  ```bat
  .venv\Scripts\python.exe scripts\prune_caches.py                    :: 全部干跑
  .venv\Scripts\python.exe scripts\prune_caches.py --apply            :: 真删缓存
  .venv\Scripts\python.exe scripts\prune_caches.py --apply --dev-junk :: 连开发垃圾一起删
  .venv\Scripts\python.exe scripts\prune_caches.py --no-media --days 7 :: 只清没人引用的分析 json
  ```
  可用 `--budget-mb` / `--max-age-days` / `--protect-days` 临时覆盖默认值。
