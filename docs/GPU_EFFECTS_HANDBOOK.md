# GPU 能力与结论手册（2026-11-13）

> **本册定位**：GPU 相关能力的**唯一现状入口**。凡"现在到底开不开、快多少、质量过不过、开关叫什么、
> 数字从哪来、坑在哪"，先看这里；逐项推导和当时的过程记录在 §10 指到的 archive/专项文档里。
>
> **最后核对**：2026-11-13，对照工作区 `HEAD=d43eeae`（数字未重跑，来源逐条标注）。
> **数字来源约定**：`文档:行` / `workspace/reports/...` 产物 / 代码行，三者之一；没有来源的标 **需复测**。
> **不要**拿本册当"复跑说明书"以外的用途：本册不重跑大 bench，也不复制长篇推导。

---

## 0. 一页看懂：能力矩阵

三句话：**gold 出片已默认走 GPU 批处理（更快且过门禁）；snow/花字出片保持 CPU（GPU 不划算）；
预览的 snow/动画花字已默认走 WebGL2（auto，不可用回 2D）。**

| # | 能力 | 默认 | 开关 | 回退 | 结论（一句话） | 证据 |
| ---: | --- | --- | --- | --- | --- | --- |
| 1 | **gold 出片 · 整段批处理** | **开** | `CUT_GPU_GOLD_BATCH=0/false/off` 关 | 产 0 帧 → CPU；**不回退逐帧 GPU** | 更快（1080p 空闲 0.544×、真工程 −28%）且过 H7 | §2 |
| 2 | gold 出片 · 逐帧 GPU | **不路由**（只留调试） | 无产品开关 | — | 每帧 4 次固定开销 → **慢 15×**，no-go | §3 |
| 3 | snow 出片 · 逐帧 GPU | **关** | `CUT_GPU_EFFECTS=1` 才开 | 失败/不可用 → CPU（`api/app.py:128-139`） | 慢 18~20× 且 IoU 0.94~0.95 不过 0.98 → 保持 CPU | §4.1 |
| 4 | snow 出片 · 整段批处理 | 无 | 未接（spike no-go） | — | 0.94~1.06×；"GPU 零成本"天花板 ≈1.0× | §4.2 |
| 5 | **snow 预览 · WebGL2** | **auto**（默认开） | URL `?gpuEffects=` > localStorage > auto；`off` 强制 2D | fatal→整层 2D；单行材料失败→该行 2D | 材质+粒子 MAE 0.062、IoU 0.9868；切帧亚毫秒 | §5 |
| 6 | **动画花字预览 · WebGL2** | **auto**（随 `gpuEffects`） | 同上 | 同上；静态/末帧/定格归 2D | fade 0.152/0.9935、shrink 0.212/0.9993 | §5.2 |
| 7 | 花字出片 · GPU | **不做** | 无开关（no-go） | — | 成本 93.5~98% 是母版，GPU 最多省 ≤3.6% 墙钟 | §6 |
| 8 | 特效行并行烘焙 | **不做**（已回退） | 无开关（`CUT_EFFECT_ROW_PARALLEL` 已删） | 已回退到串行 | 整片仅 1.167×、RSS +970MB | §7 |
| 9 | 1080p 预览直通（非 GPU） | — | `/api/media/{id}/file?profile=1080p` | H.264 8bit 直通原文件 | **0 落盘**；别把低层 `proxy_of` 转码当缺陷 | §5.4 |

> 提示：`CUT_GPU_EFFECTS`（snow 逐帧）和 `CUT_GPU_GOLD_BATCH`（gold 批处理）**互相独立**，
> 不能合并——合并会把仍比 CPU 慢的 snow GPU 一起打开（`api/app.py:130-132`、`archive/gpu/GPU_GOLD_BATCH.md:75`）。

---

## 1. 判定口径（H7 与本册的统一说法）

### 1.1 H7 原文与缺口

`docs/UPGRADE_MASTER_PLAN_2026-11.md:401`（H7）：**整帧 mean abs diff ≤2/255、alpha IoU ≥0.98、1080p 单帧 ≤30ms**。

- 前两条在所有现行路径上已达标（见 §2/§3/§5 数字）。
- **"1080p 单帧 ≤30ms" 从未达成**：逐帧 GPU 5.466s/帧（`archive/gpu/GPU_GOLD_1080P_BENCH.md:41-42`）、
  批处理每帧边际 0.20s（`archive/gpu/GPU_GOLD_BATCH.md:104-106`）。此条视为**战略目标**，不是门禁。

### 1.2 本册统一口径（旧文档不一致，以此为准）

| 指标 | 本册用法 | 说明 |
| --- | --- | --- |
| 整帧 MAE | **最差帧** ≤2/255 判过 | 动画段任何一帧超线都不算过 |
| alpha IoU | **均值** ≥0.98 判过 | 另报最差帧作**可见性证据**，不单独判死 |
| 空间 | 预乘/合成到黑底（`rgb×alpha`） | 不比"直通 RGB"（alpha≈0 区域是无意义值，`archive/preview/WEBGL2_PREVIEW_PLAN.md:114-116,170-171`） |
| 量化 | PNG 截断 vs RGBA8 四舍五入要区分 | 同一份 CPU float，截断帧 vs 四舍五入 IoU 只有 0.92~0.935（`archive/preview/WEBGL2_PREVIEW_PLAN.md:353-359`） |

**旧文档的三处口径冲突（已在本册消除）**：

1. `archive/gpu/GPU_EFFECTS_PLAN.md:62-66` 写"整帧 ≤3/255、1080p 单帧 ≤30ms"——早于 H7，**作废**；
2. `archive/gpu/GPU_GOLD_1080P_BENCH.md:91-95` 用 alpha IoU **均值** 0.9836 判过，同表最差 0.9369；
   产物 `workspace/reports/gpu_gold_1080p_batch/report.md` 又把"最差 0.9369（H7 线≥0.98）"和结论 go 写在一起，
   **容易被读成"最差不达标还判过"**。按 §1.2：0.9369 只是第 5 帧的可见性证据（动画刚开始、辉光只有几十像素，
   1px 轮廓差就会掉），门禁看均值；
3. `archive/gpu/GPU_EFFECTS_STATUS.md:12-16` 的 snow 精度只报 MAE（<2/<5），**没量 IoU**；真实行 IoU 实际不过（§4.1）。

---

## 2. gold 出片：整段批处理（默认开）

### 2.1 是什么（一句话）

把整行特效的 4 条链（inner/outer × RGB/alpha）塞进**一条 ffmpeg + 一个 libplacebo 实例**：
输入按帧拼成竖堆图（4 块 + 末行 float32 metadata 存 radius/intensity），shader 一次跑 37 个 pass
（1 降采样 + 7 级×(gamma/模糊X/模糊Y/反 gamma) + 7 上采样 + 1 屏合），输出 rawvideo 后 CPU 合成粒子/画布，
失败则**一帧不产**（`archive/gpu/GPU_GOLD_BATCH.md:48-66`）。

### 2.2 默认 / 开关 / 回退

| 项 | 值 | 来源 |
| --- | --- | --- |
| 默认 | **开**（`AppConfig.gpu_gold_batch: bool = True`） | `apps/server/infra/config.py:95-98` |
| 显式关 | `CUT_GPU_GOLD_BATCH=0/false/off` | `config.py:173` |
| 装配 | `AutoEffectRenderer(gpu_gold_batch=GpuGoldBatchRenderer(...))` | `apps/server/api/app.py:133-139` |
| 失败语义 | 批处理 0 帧 → CPU；**不回退逐帧 gold GPU** | `apps/server/infra/render/gpu_gold.py`（`AutoEffectRenderer.frames`） |
| 无 GPU 启动 | 构造 `GpuGoldBatchRenderer` 只存引用，不探测/不初始化 Vulkan（测试锁住） | `archive/gpu/GPU_GOLD_BATCH.md:76` |
| 与 `CUT_GPU_EFFECTS` | 相互独立（见 §0 提示） | `archive/gpu/GPU_GOLD_BATCH.md:75` |
| 预览侧 | 纯字幕行→子进程 CPU；花字+整行特效行→线程里**强制 CPU baker** | `archive/gpu/GPU_GOLD_BATCH.md:78-79,121-137`；`effect_preview_queue.py:157` |

### 2.3 数字

| 指标 | 值 | 来源 |
| --- | --- | --- |
| 1080p 91 帧（空闲，2026-11-11） | CPU **32.78s** / GPU **17.83s** = **0.544×（快 1.84×）** | `archive/gpu/GPU_GOLD_BATCH.md:94-97` |
| 同 bench 2026-11-13（有背景负载，只作相对参考） | CPU 52.42s / GPU 26.47s = 0.505× | `archive/gpu/GPU_GOLD_BATCH.md:98-102`；`reports/gpu_gold_1080p_batch/report.md` |
| 1080p 成本拆解（91 帧） | 拼输入 4.42s + ffmpeg 2.93s + 合出 10.81s = 18.16s（0.20s/帧） | `reports/gpu_gold_1080p_batch/phase_timing.json` |
| 真工程 720×1280 段 `[400,900)` | **15.28s vs CPU 21.14s（−28%）**；金粉行 13.12 vs 18.72s | `archive/gpu/GPU_GOLD_BATCH.md:83-90`；`reports/gold_batch_default/report.md` |
| 质量（真工程金粉行 59 帧） | 整帧 MAE 均 **0.0609** / 最差 0.1227；IoU 均 **0.9953** / 最差 0.9868 → **过 H7** | 同上 + `archive/gpu/GPU_GOLD_BATCH.md:110-116` |
| 质量（1080p 91 帧） | 整帧 MAE 均 0.0586 / 最差 0.1276；IoU 均 0.9831 / 最差 0.9369（可见性证据） | `archive/gpu/GPU_GOLD_BATCH.md:159-165` |
| 回退 | 模拟 GPU 不可用 → 与纯 CPU 帧**逐字节相等**（MAE 0、IoU 1.0） | `reports/gold_batch_default/report.md` |
| 批处理 vs 逐帧 GPU 等价性 | 合成域单像素最大差 1.98/255、均值 0.0038/255；`progress=1.0` 逐字节相等 | `reports/gpu_gold_1080p_batch/metrics.json`（`batch_equivalence`） |

> **roundEven 修正（2026-11-13，真工程验收发现）**：抽头取整从 `floor(x+0.5)` 改 `roundEven`（对齐 Python
> `round()` 五取偶）。修前真工程整帧 MAE 1.10 / IoU 0.9776（不过），修后 0.0609 / 0.9953。
> 720×1280 画布 `step=0.5` 才会暴露；1080p（`step=0.75`）数字不变。见 `archive/gpu/GPU_GOLD_BATCH.md:139-158`。

### 2.4 限制（用之前先看）

1. **临时盘 3.2GB/行**（1080p 输入/输出各 1.58GB；720×1280 约 0.6GB），跑完自动删；多行并行会叠加，现在单行串行。
2. **显存 +0.83GB/行**（1080p 峰值 2151MiB）；**可用显存 <4GB 的机器建议 `CUT_GPU_GOLD_BATCH=0`**。
3. **单行一次性时长**：一行在一条 ffmpeg 里跑完，行内不能中断/流式出帧。
4. **粒子/遮罩/画布合成仍 CPU**：1080p 合出段 10.81s 是最大头，GPU 只替了 7 级辉光。
5. 逐帧参数在 shader 里运行时算，和逐帧路径仍有 1 LSB 浮点尾差（合成域 ≤2/255）。

（出处：`archive/gpu/GPU_GOLD_BATCH.md:190-199`。）

### 2.5 复现与产物

```powershell
.venv\Scripts\python.exe scripts\bench\bench_gpu_gold_1080p.py --batch        # 1080p 合成 bench
.venv\Scripts\python.exe scripts\bench\bench_gold_project_accept.py           # 真工程验收（约 2 分钟）
.venv\Scripts\python.exe scripts\bench\bench_gold_preview_cost.py             # 预览成本复核（约 10 秒）
```
产物：`workspace/reports/gold_batch_default/`（segment_{batch,cpu,fallback}.mp4、compare_*.mp4、
`report.md/json`）、`workspace/reports/gpu_gold_1080p_batch/`（`metrics.json`、`report.md`、`contact.png`、导出 mp4）。

---

## 3. gold 出片：逐帧 GPU（只留调试，不路由）

**结论：速度 no-go、质量 OK；`AutoEffectRenderer` 不路由到它。**

- **测因**：一次 libplacebo 调用固定开销 **1.136s/实例**（32×32 小图同值，与像素无关），每帧 4 次
  = 4.55s（占 GPU 单帧 83%）；91 帧 CPU 中位 33.29s vs GPU 中位 510.35s = **15.3×**
  （`archive/gpu/GPU_GOLD_1080P_BENCH.md:5-13,44-66`）。对照批处理每帧边际 0.006s → 要省只能批处理，不是放弃 GPU。
- **定格帧 bug（已修）**：`progress=1.0` 时 identity hook 返回源图、外面又屏合一次 → 亮 13.8%；
  `_layer` 在 `radius<=0/intensity<=0` 直接返回源层（`gpu_gold.py:183-184`）。
- **质量（修复后）**：01031 12 帧整帧 MAE 最差 **0.0747**、alpha IoU 最差 **0.9823** → 过 H7
  （`reports/effect_golden_01031/metrics.json → gpu.gate` 两项 true；`GOLDEN_01031.md` §6）。
- **三个"单帧耗时"别混**：逐帧整帧 9.74/9.58s（`archive/gpu/GPU_EFFECTS_STATUS.md:51`）/ 逐帧 ROI 5.466/5.361s
  （`archive/gpu/GPU_GOLD_1080P_BENCH.md:41-42`）/ 批处理每帧边际 ≈0.20s（`archive/gpu/GPU_GOLD_BATCH.md:104-106`）。
- **复现**：`bench_gpu_gold_1080p.py`（不加 `--batch`）、`golden_01031_gold.py`（不 `--skip-gpu`）；
  产物 `reports/gpu_gold_1080p/`、`reports/effect_golden_01031/`。

---

## 4. snow：出片保持 CPU（逐帧、批处理都 no-go）

### 4.1 逐帧 GPU（`CUT_GPU_EFFECTS=1` 才走）

真实工程 3 条 snow 行（`archive/gpu/GPU_SNOW_BATCH.md:9-16`）：

| 行 | 帧数 | CPU 冷烘 | 逐帧 GPU 冷烘 | 倍数 |
| --- | ---: | ---: | ---: | ---: |
| `fx_527_1` | 39 | 6.53s | 118.8s | 18.2× |
| `fx_892_2` | 39 | 6.02s | 118.3s | 19.6× |
| `fx_955_3` | 21 | 3.59s | 64.8s | 18.0× |

- 逐帧 GPU ≈3.0s/帧（2 个 libplacebo 实例 × ~1.15s）。
- **质量也不够**：真实行 alpha IoU 均 0.94~0.95、最差 0.87，**过不了 0.98**；
  旧文档只量过 MAE（均值 0.44，<2，确实在 2 以内）→ 别再用"MAE 过"当 snow GPU 可用。
- 结论：**保持 CPU**；`CUT_GPU_EFFECTS` 只作调试开关（默认关）。

### 4.2 整段批处理 spike（no-go）

- 39 帧行的账：批处理原型 ≈6.5s vs CPU 6.14~6.53s → **0.94~1.06×**；21 帧短行 ≈4.7s → **0.76×（更慢）**。
- **天花板**（identity shader = GPU 计算完全免费）也只有 ≈6.6s ≈ 1.0×：
  snow 的 CPU 侧（文字层/分离/模糊/粒子/画布合成）占 ~75%，GPU 只能替 7 级辉光（单帧 0.066s / 总 0.26s）。
- 资源：临时盘峰值 328.9MB/行、显存 +404MiB（原型）。
- 若将来复活：方向 A（把分离/模糊也搬 GPU，上限 ~1.1~1.2×）/ B（跨行批处理，估 ~1.3~1.6×，改动大）/
  C（常驻 GPU 进程，架构级）。判据与推导见 `archive/gpu/GPU_SNOW_BATCH.md:84-94`。

**复现状态**：该 spike 的批处理原型**未入库、临时产物已删**，数字只能引用文档 → 标 **"不可复现，需复测"**。

---

## 5. 预览：WebGL2（默认 auto）

### 5.1 默认 / 优先级 / 回退

- **默认 `auto`**：有 WebGL2 就请求 GL（请求带 `gl=1`、建 GL canvas），没有就完全走 2D
  （`archive/preview/WEBGL2_PREVIEW_PLAN.md:367-400`；唯一真源 `apps/web/src/preview/gl/flags.ts`）。
- 优先级：**URL `?gpuEffects=` > localStorage `gpuEffects` > auto**；URL 覆盖**不写** localStorage；
  取值大小写不敏感，非法值当没写继续下一级。
- 强制 2D：`?gpuEffects=off`（或 localStorage `off`）；强制 GL：`?gpuEffects=on`；恢复默认：清 localStorage 或设 `auto`。
- **两层回退**（别改成一套）：fatal（上下文创建失败/`webglcontextlost`）→ **整层**回 2D；
  单行材料失败（图 404/尺寸不符/粒子图 404/motions 404）→ **该行**回 2D，其它行继续 GL；
  同一行永远只走一边。`webgl2Available()` **只缓存成功**（失败下轮重试）。

### 5.2 实测数字（全部对 CPU 基准；口径见 §1.2）

| 阶段 | 内容 | MAE/255 | alpha IoU | 延迟 | 来源 |
| --- | --- | ---: | ---: | --- | --- |
| Phase 1 | snow 材质（3 个 progress） | 0.054 / 0.056 / 0.001 | 0.9930 / 0.9948 / 0.9996 | 1.1/1.3/1.0ms（含 readPixels） | `archive/preview/WEBGL2_PREVIEW_PLAN.md:124-144` |
| Phase 2 | snow 材质接进预览（202×360） | 0.060 | 0.9868 | 参数覆盖中位 0.70ms / 最差 1.70ms | `:232-250` |
| Phase 2.5 | 材质+粒子（门禁口径） | 0.062 | 0.9868 | 切帧中位 0.70ms / 最差 2.0ms | `:341-365` |
| Phase 3 | 动画花字 fade / shrink | 0.152 / 0.212 | 0.9935 / 0.9993 | 切帧中位 0.30ms / 最差 1.30ms | `:296-311` |
| 默认 auto | 三脚本“不带参数”全 PASS | 最差 0.062 | 最差 0.9868 | — | `:380-401` |

> Phase 1 的 3 个 progress：0.15 / 0.5 / 0.85。Phase 2.5 的“粒子前景并集”另一口径 MAE 0.090（`archive/preview/WEBGL2_PREVIEW_PLAN.md:348-350`）。

### 5.3 材料 / 缓存 / worker

- 材料（文字层图 + 每帧标量 / 花字 motions）由**子进程**生成，不抢 GIL：
  `infra/render/effect_gl_worker.py`、`huazi_gl_worker.py`；父进程队列单飞、60s 超时、失败永久回退 2D。
- 缓存目录与 2D 烘焙共用 key：`cache/effect/<key>/gl/...`、`cache/huazi/gl/<key>/`；
  `MATERIAL_REVISION` 当前 **`gl2`**（effect）/ **`hg2`**（huazi），旧格式自动失效重生成
  （`effect_gl_material.py:26`、`huazi_gl_material.py:27`）。
- **粒子仍 CPU**：材料子进程额外产出“只有粒子”的整画布 PNG（和出片 `render_snow` 同一次调用），
  前端 GL 里做一次 alpha 复合（`archive/preview/WEBGL2_PREVIEW_PLAN.md:321-339`）。**静态花字**仍走整画布 PNG（没有 `gl` 块）；
  **动画花字的最后一帧 + 定格图归 2D**（CPU `huazi_bake` 用整行栅格图裁切，GL 只画前面的动画帧）。

### 5.4 边界

- **1080p 预览直通**（不是 GPU）：产品路由对 H.264 8bit 源直通原文件、**0 新缓存文件**；
  低层 `proxy_of(profile=1080p)` 会转码，那是内部函数行为，别当产品缺陷（`LONGFILM_10MIN.md:69-75`）。
- 预览音频只承诺源片原声，BGM/闪避/响度不进预览（`archive/preview/PREVIEW_AUDIO.md`）。
- 真实"手感/不闪不卡"必须人工手测（无头验不了）：`archive/preview/WEBGL2_PREVIEW_PLAN.md:417-431`。

### 5.5 复现

```powershell
node scripts/bench/gl_preview_check.mjs        # Phase 1（材质）
node scripts/bench/gl_preview_api_check.mjs    # Phase 2/2.5（材质+粒子）
node scripts/bench/gl_preview_huazi_check.mjs  # Phase 3（动画花字）
node scripts/bench/gl_debug_check.mjs          # 调试页滑块/rAF（信息项）
```
需要 headless Edge + 后端 8000；各约 5 秒。产物：`workspace/reports/gl_preview/`（metrics/contact/report）。

---

## 6. 花字

### 6.1 预览（动画段走 GL，静态走 2D）

接法与数字见 §5.2 Phase 3：`motions.json`（每字每层小图 + 每帧 quad 列表，Python 用生产
`huazi_animation.motions`/`huazi_bake` 同款几何算好）+ 前端只画四边形；缩放用面积加权（对齐 `cv2.INTER_AREA`）、
旋转按 `warpAffine` 口径（`archive/preview/WEBGL2_PREVIEW_PLAN.md:270-295`）。

### 6.2 出片端 GPU：**no-go**（三条独立理由，任一条都够）

| 场景 | 数字 | 来源 |
| --- | --- | --- |
| 真实工程（57.8s，2 行独立花字）冷导出 | 墙钟 38.1s，花字 5.58s（**14.65%**），其中**母版 5.46s = 97.8%** | `archive/huazi/HUAZI_EXPORT_GPU.md:26-40` |
| 5 分钟 / 20 行花字压测 | 带花字 90.0s vs 去掉 33.2s（**+56.8s**）；花字计时 49.58s=55.09%，**母版 46.36s=93.5%** | `archive/huazi/HUAZI_EXPORT_GPU.md:41-63` |
| GPU 最多能省的部分 | 合成+逐帧+编码 **3.22s = 3.58% 墙钟**（真实工程 ≤2.6%） | 同上 |
| 固定开销对比 | 一次 libplacebo = **1.136s**，而它要取代的 CPU 合成只要 **0.02s（静态）~0.25s（15 帧动画）/行** → 贵 5~50 倍 | `archive/huazi/HUAZI_EXPORT_GPU.md:65-74` |

**翻案判据**（满足再立项）：母版不再是冷成本（缓存命中 >80% 或预处理成常量资源）**且**合成占墙钟 >20%；
或单行合成 ≥1.14s/行；或出片进程里已有可复用 GPU 光栅器（`archive/huazi/HUAZI_EXPORT_GPU.md:94-109`）。

**更划算的替代方向**（同一份数据直接指向，优先级更高）：母版/逐字图缓存复用、母版并行（短命子进程，内存压力小）。

### 6.3 复现

```powershell
.venv\Scripts\python.exe scripts\bench\bench_huazi_export_cost.py             # A+B 全跑（约 3 分钟）
.venv\Scripts\python.exe scripts\bench\bench_huazi_export_cost.py --phases real
.venv\Scripts\python.exe scripts\bench\bench_huazi_export_cost.py --phases synth
```
产物：`workspace/reports/huazi_export_cost/metrics.json`。

---

## 7. 特效行并行烘焙：no-go（已回退）

| 指标（10 分钟工程冷缓存整片） | 串行 | 并行 3 worker | 判定 |
| --- | ---: | ---: | --- |
| 墙钟 | 367.6s | 315.0s（**1.167×**） | <1.2× ❌ |
| RSS 峰值 | 1334.1MB | 2304.0MB（**+970MB**） | 失控 ❌ |
| 烘焙帧 / 成片抽帧 | 基准 | **1380/1380 帧逐字节一致、MAE 0** | 质量 OK |

- spike（隔离 30 行）本身有 **1.34×**，但整片还有 ~150s 编码固定成本，58% 的瓶颈压到 ~43% 只换 1.167×；
  代价 +970MB，按 Lead 条件回退（`archive/gpu/EFFECT_ROW_PARALLEL.md:6-25`）。
- **回退事实**：产品代码已还原、`effect_row_pool.py` 与 `tests/test_effect_row_parallel.py` 已删、
  **没有新增开关**（`config.py` 无 `effect_row_parallel`）。
- 未来条件：整片编码/IO 被优化，或烘焙放进后台常驻进程。证据：
  `workspace/reports/effect_row_parallel/{acceptance.json,report.md}`。

---

## 8. bench 方法与产物索引

| 目的 | 脚本 | 产物 | 备注 |
| --- | --- | --- | --- |
| gold 1080p（逐帧/批处理同 bench） | `bench_gpu_gold_1080p.py`（`--batch` 切批处理） | `reports/gpu_gold_1080p*/` | 3 次冷烘取中位；`--frames 6 --runs 1` 可冒烟 |
| gold 批处理真工程验收 | `bench_gold_project_accept.py` | `reports/gold_batch_default/` | 2 次独立进程 + 回退模拟 + 对比视频；约 2 分钟 |
| 预览强制 CPU 成本 | `bench_gold_preview_cost.py` | `reports/gold_batch_default/preview_cost.*` | 约 10 秒 |
| gold 帧源/等价性 helper | `bench_gold_sources.py` | — | 被上面两个 bench 复用 |
| 01031 黄金帧（含 GPU 12 帧） | `golden_01031_gold.py` | `reports/effect_golden_01031/` | 不加 `--skip-gpu` 时跑 GPU；约 5 分钟 |
| WebGL2 预览三阶段 | `gl_preview_check.mjs` / `gl_preview_api_check.mjs` / `gl_preview_huazi_check.mjs` | `reports/gl_preview/` | 需 headless Edge + 后端 8000 |
| 花字出片 GPU 成本 | `bench_huazi_export_cost.py` | `reports/huazi_export_cost/` | 约 3 分钟 |
| 特效行并行验收 | `bench_effect_row_parallel.py` | `reports/effect_row_parallel/` | spike ~16 分钟、验收 ~13 分钟 |
| snow 批处理对照 | **无（原型未入库）** | **无（临时产物已删）** | 引 `archive/gpu/GPU_SNOW_BATCH.md`；**需复测/不可复现** |

**已清理/失效的旧引用**（不要再照抄）：`.scratch/gold_proto.py` 等原型脚本、`.scratch/perf/`、
`workspace/reports/perf-preview/`（已不存在）。**需复测**清单见 §8 最后一行 + §2.3 的 11-11 空闲基准
（要复核必须让机器空闲再跑 3 次）。

---

## 9. 坑与决策（一条一句，出处）

1. **libplacebo 多 pass block 之间必须空行**，否则解析错（`archive/gpu/GPU_EFFECTS_STATUS.md:99`）。
2. **必须关 libplacebo 默认 dithering**（`dithering=none`），否则纯黑偏 0.5/255（`:103`）。
3. **半透明纹理采样和 CPU 预乘 alpha 不一致**：必须 RGB/alpha 分离（`gpu_rgba.py`，`:100`）。
4. **7 级辉光的 gamma 域 pow 不能省**：省掉辉光范围和强度涨 2~3 倍（`archive/preview/WEBGL2_PREVIEW_PLAN.md:160-161`）。
5. **抽头取整用 `roundEven`**（对齐 Python `round()` 五取偶）；`floor(x+0.5)` 在 `step=0.5` 会整条辉光偏（`archive/gpu/GPU_GOLD_BATCH.md:139-158`）。
6. **缩小/放大都用面积加权**（`cv2.INTER_AREA` 语义）；最近邻会在 ROI 小图放大时系统性低 ~1/255，IoU 0.9868→0.9676（`archive/preview/WEBGL2_PREVIEW_PLAN.md:164-169`）。
7. **批处理失败必须"一帧不产"**：半段当成功会写坏缓存；0 帧 → `AutoEffectRenderer` 回 CPU（`archive/gpu/GPU_GOLD_BATCH.md:65-66`；`gpu_gold.py` `AutoEffectRenderer`）。
8. **预览线程分支必须强制 CPU baker**：花字+特效行走父进程线程，用出片 `AutoEffectRenderer` 会比 CPU 慢 2 倍多（`archive/gpu/GPU_GOLD_BATCH.md:121-137`；`effect_preview_queue.py:157`）。
9. **PNG 截断 vs RGBA8 四舍五入**：生产烘焙帧是截断（`write_png`），GL 回读是四舍五入，直接比 IoU 天花板只有 0.92~0.935；门禁基准要用"生产 `render_snow` 同一次调用 + 四舍五入"（`archive/preview/WEBGL2_PREVIEW_PLAN.md:353-359`）。
10. **keep-light 允许 RGB>alpha**：gold 不能套 snow 的夹取逻辑（`archive/gpu/GPU_EFFECTS_STATUS.md:102`）。
11. **`CUT_GPU_EFFECTS` 与 `CUT_GPU_GOLD_BATCH` 独立**：合并会把慢的 snow GPU 一起开（`api/app.py:130-132`）。
12. **无 GPU 机器出片不能失败**：探测 `gpu.py` 失败/`libplacebo` 缺失 → 自动 CPU；gold batch 构造不初始化 Vulkan（`archive/gpu/GPU_GOLD_BATCH.md:76`）。
13. **低显存/小临时盘**：<4GB 可用显存建议关 gold batch（§2.4）。
14. **预览参数滑块只重算标量**、不重建纹理/RT，才可能 ≤100ms（`archive/preview/WEBGL2_PREVIEW_PLAN.md:158-159,227-228`）。

---

## 10. 历史文档指针（归档由 Lead 负责；本册不复制推导）

> 旧文档当前仍在 `docs/`；Lead 会把下面这些移到 `docs/archive/gpu/`。**本册只写替代关系，不改旧文件。**

| 旧文档 | 它讲什么 | 本册替代 | 归档后怎么用 |
| --- | --- | --- | --- |
| `archive/gpu/GPU_EFFECTS_PLAN.md` | snow/gold/花字 GPU 路线图（计划） | §0/§1 | 只看历史路线，不要再引用它的验收线 |
| `archive/gpu/GPU_EFFECTS_STATUS.md` | 早期能力/精度/坑汇总 | §0/§2/§9 | 坑清单仍可查；默认值以本册为准 |
| `archive/gpu/GPU_GOLD_1080P_BENCH.md` | 逐帧 gold 15× 的测因 | §3 | 固定开销推导（1.136s/实例）原文 |
| `archive/gpu/GPU_GOLD_BATCH.md` | 整段批处理实现/验收/数字 | §2（本册已收录核心） | 需要逐项过程/成本拆解时查原文 |
| `archive/gpu/GPU_SNOW_BATCH.md` | snow 批处理 no-go 推导 | §4.2 | 唯一记录（原型未入库） |
| `archive/huazi/HUAZI_EXPORT_GPU.md` | 花字出片 GPU no-go 推导 | §6.2 | 成本三组数据原文 |
| `archive/gpu/EFFECT_ROW_PARALLEL.md` | 并行烘焙 spike/验收/回退 | §7 | 回退细节与 spike 表 |
| `archive/preview/WEBGL2_PREVIEW_PLAN.md` | WebGL2 预览方案 + Phase1~3 实测 | §5（数字/口径） | 需要接法细节/调试页时查原文（**注意它仍有效，不必当历史**） |
| `GOLDEN_01031.md` / `archive/huazi/ANIM_PARITY_2026-11-12.md` | 01031/01023 质量证据 | 被本册引用，不归档 | 质量门禁的原始记录 |

---

## 11. 维护规则

1. **最后核对日期/HEAD** 写在本页顶部；数字或默认值一变，同步改 §0 矩阵、对应章节、§8 索引。
2. 新写 GPU 结论**必须**给"文档/产物/代码"来源；没有来源就标 **需复测**，不要写进 §0。
3. 同一指标只在 §1.2 定义一次；其它章节只引用，不重复解释口径。
4. 旧文档只通过 §10 指针引用；归档后在指针里保留一行"替代关系"即可，不在本册复制长推导。
5. 新增/删除 bench 脚本时更新 §8；脚本不存在但文档还提的，一律标"已清理"。
