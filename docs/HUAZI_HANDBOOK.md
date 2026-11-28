# 花字手册（现状 + 施工 + 参数 + GPU no-go）

> 花字（剪映"花字"）这一块的单一入口。旧文档 Lead 会移进 `docs/archive/huazi/`，本文只写指针（见 §7）。
> 数字都有出处（代码/配置/已有报告）；没实测过的明确标「需复测」。本文只描述现状，不改产品代码。

## 1. 能力矩阵

| 能力 | 状态 | 默认 | 开关/入口 | 证据 |
| --- | --- | --- | --- | --- |
| 5 套花字样式 | ✅ 可用 | 无默认（行里不写 `huazi` 就是普通字幕） | 字幕行 `"huazi": {"style": "<id>"}` | `config/huazi_styles.json`（§2.1） |
| 逐字动画 / 入场动画 | ✅ 可用 | 无动画（静态整行图） | 同一行再写 `"animation": {"preset": "...", "frames": N}` | `domain/render/huazi_animation`、`infra/render/huazi_bake` |
| 预览 GL（WebGL2） | ✅ 可用（auto） | 有 WebGL2 就用，否则 2D | 后端 `?gl=1` 才给材料；前端 `?gpuEffects=` / localStorage `gpuEffects` / auto | `huazi_gl_material.py`、`apps/web/src/preview/gl/flags.ts` |
| 出片（CPU 烘焙） | ✅ 默认路径 | 常开 | 无开关；栅格器不可用则整行退回 ASS + 中文提醒 | `huazi_bake.py`、`huazi.py` |
| 出片 GPU | ❌ **no-go** | 不做 | 无开关（评估结论） | §1.1、`docs/archive/huazi/HUAZI_EXPORT_GPU.md` |
| 花字面板缩略图 | ✅ | — | `GET /api/huazi/styles` 带 `preview_url` | `api/routes_huazi.py:22-34` |
| 贴图素材（裂纹/高光） | ✅ 有就画 | 缺了也能出图 | 放 `workspace/assets/jianying_textures/huazi/` | `scripts/huazi/check_assets.py` 自检、`service._warn_missing_textures` |

### 1.1 出片 GPU 为什么 no-go（只记结论，细节见 `archive/huazi/HUAZI_EXPORT_GPU.md`）

在同一台机器上实测（`scripts/bench/bench_huazi_export_cost.py`，产物 `workspace/reports/huazi_export_cost/metrics.json`）：

| 口径 | 数字 | 出处 |
| --- | --- | --- |
| 真实工程（57.8s、2 行独立花字）冷导出 | 墙钟 38.1s，花字 5.58s = **14.65%**（母版占 97.8%）；同一工程再导花字 **0s** | `archive/huazi/HUAZI_EXPORT_GPU.md` §2 |
| 5 分钟 20 行花字压测工程 | 墙钟 90.0s，花字 49.58s = **55.09%**；其中母版 **93.5%**，GPU 合成能省的只有 **3.22s = 3.58% 墙钟** | 同上 §3 |
| 单行冷成本 | 静态 0.79s/行、带 15 帧动画 2.58s/行（对照：snow 7.5s/行、gold 6.4s/行） | 同上 §3 |
| GPU 固定开销 | 一次 libplacebo 调用 **1.136s**（跟像素无关） | `docs/archive/gpu/GPU_GOLD_1080P_BENCH.md` |
| 结论 | 花字冷成本 93.5~98% 是 SDF 母版生成（每字一次 ffmpeg drawtext + distanceTransform），GPU 合成省不掉；单行合成 0.02~0.25s **低于** GPU 固定开销 → GPU 更慢 | 同上 §4/§6 |

翻案条件：母版常驻缓存后合成本身占墙钟 >20%，或单行合成涨到 ≥1.14s/行，或出片端已有离屏 GPU 光栅器。

## 2. 数据与参数

### 2.1 样式表 `config/huazi_styles.json`

结构：`{"version", "note", "styles": [...]}`；每个样式 `{id, name, kind, font, sdf|textstyle, note}`：

| id | 名称 | kind | 层数/内容 | 贴图（相对 `texture_root`） |
| --- | --- | --- | --- | --- |
| `blue_red` | 蓝底红底 | sdf | 4 层纯色（白字/红体/蓝影/黑偏移阴影） | 无 |
| `yellow` | 黄底金 | **textstyle** | `huazi_textstyle` 那套（填充+描边+多阴影+内阴影） | 无 |
| `red3d` | 土酷红色立体渐变 | sdf | 4 层、3 个渐变 | `huazi/huazi_red3d_gloss.png` |
| `orange_crack` | 橙黄渐变裂纹 | sdf | 2 层、2 个渐变 | `huazi/huazi_orange_crack.png` |
| `crack` | 综艺-裂缝 | sdf | 2 层、2 个渐变 | `huazi/huazi_crack_scratch.png` |

- `unit_ratio` / `offset_ratio` 是"参数单位 → 像素"的换算比（1 个 SDF 距离单位 = 字号 × unit_ratio 像素）；
  y 轴在剪映里朝上，渲染时取反 —— 换算说明写在 `config/huazi_styles.json` 各套的 `sdf.note`，
  字段校验在 `domain/subtitle/huazi_style_io.py`（读错字段会中文报错）。
- 参数**不是调出来的**：蓝底/黄底取自剪映效果包 `effect.prefab` / `effectStyle.json`；三套新花字由
  `scripts/huazi/build_style_config.py --write` 从效果包生成（标定项集中在脚本 `CALIBRATION`，重跑不丢）。
- 读表报错是中文逐字段（`domain/subtitle/huazi_style_io.py`）；样式表为空 = 不加花字（老工程画面不变）。
- 贴图不进 git，安装包随 `workspace` 种子带那 3 张（`packaging/stage_content.ps1:69-71`）；缺贴图仍能出图，
  但裂纹/光斑消失并给中文提醒（`domain/render/service.py:_warn_missing_textures`）。

### 2.2 金粉/冰雪参数档案 vs 生产（花字只借用它们的"整行特效"行）

- 参数档案：`docs/reference/ANIM_GOLD_PACK.md`、`docs/reference/ANIM_SNOW_PACK.md`（每字段标出处）；
  生产配置 `config/text_effects.json` 由 `scripts/anim/build_effect_config.py --write` 生成、
  `verify_effect_config.py` 逐字段校验；现有文档**没有记录过 gold 的手调偏离**（参数即包值）。
- **唯一已知的生产偏离：snow `text.sweep.scale_start` 档案原值 `1.6` → 生产 `1.0`**。
  档案只记包的原值（`ANIM_SNOW_PACK.md:924,975`，原文 `length(maskUv1 * 1.6)`）；
  11-12 按参考片校准成 1.0：动画整帧 MAE 1.819→**1.694**/255、最差 SSIM 0.9504→**0.9543**
  （46 帧口径，`docs/archive/huazi/ANIM_PARITY_2026-11-12.md` 摘要）；18 个采样帧口径是 1.908→1.776（同文档 §4 表）。
  选值依据是扫光半径 = 文字框高 / scale_start（f74 右端亮度 29→54/255，参考 83.6），只改参数没改公式。
- 已知观感偏差单列在 `archive/huazi/ANIM_EFFECT_LAYER.md` §5（如雪外圈雾偏亮 +10~23% 未修、雪花层盖在字上方、竖排不支持）；
  这些是"效果层"的账，不是花字的账。

## 3. 施工/调试入口

### 3.1 一帧花字怎么出来的（数据流）

```
字幕行 lines[].huazi
  → 领域：subtitle_huazi.huazi_of() 解析样式；huazi_layout 算位置/字高（预览和出片共用）
  → 预览：preview_subtitles 返回 huazi 图地址（静态整行 PNG；动画面板另给帧序列/GL 材料）
  → 出片：service._prepare_huazi()
       无动画 → HuaziOverlayFactory(overlay) 整行 PNG
       有动画 → HuaziBaker.bake()：逐字图 + 逐帧合成 → frames/*.png + still.png + seq.mov(qtrle argb)
  → 滤镜图：graph/overlays 用 overlay 的 between(n,a,b-1) + eof_action=repeat 叠 PNG/mov
```

关键实现文件：`infra/render/huazi.py`（整行栅格工厂）、`huazi_chars.py`（逐字图 + 拼回整行）、
`huazi_sdf.py`（距离场/覆盖率/分层着色）、`huazi_stages.py`（逐层合成：渐变/描边/贴图/内阴影/模糊）、
`huazi_textstyle.py`（textstyle 类算法）、`huazi_bake.py`（动画烘焙）。

### 3.2 预览 GL

- 后端：`infra/render/huazi_gl_material.py` 状态机 `new → running(子进程) → done/failed`；
  材料落 `workspace/cache/huazi/gl/<baked key>/{motions.json, manifest.json}`，manifest 最后写 = 就绪；
  `MATERIAL_REVISION = "hg2"`（代码为准）；单飞、60s 超时、失败**该行永久回退 2D**。
- 子进程：`huazi_gl_worker.py` 用**生产同一套几何**（`HuaziCharFactory` + `huazi_animation.motions`）产出
  每帧 quad 列表（x/y/w/h/rotate/alpha）——**只生成前 frames-1 帧**，最后一帧/定格图仍由 2D 层画整行图。
- 接口：`GET /api/subtitles/huazi/gl/{key}/motions.json`、`GET /api/subtitles/huazi/char/{name}`、
  `GET /api/subtitles/huazi/frames/{key}/{index}.png`、`.../still.png`；预览 `?gl=1` 才附带，默认不带。
- 前端：`apps/web/src/preview/gl/huaziGlRenderer.ts` + `huaziGlShaders.ts`；开关唯一真源
  `preview/gl/flags.ts`（URL `?gpuEffects=` > localStorage > auto=WebGL2 探测），上下文丢失由图层 glDead 回退 2D。

### 3.3 出片 CPU 与缓存 key

| 缓存 | 位置 | key 里有什么 | 失效条件 |
| --- | --- | --- | --- |
| 整行 PNG | `workspace/cache/huazi/<key>.png` | `HUAZI_REVISION`（现 **h25**）+ 样式 id/文字/字高/中心/画布/字体/横向缩放/字距 + **贴图指纹** | 算法升版本、改了任一参数或贴图 |
| 逐字图 | `workspace/cache/huazi/chars/<key>-l<n>.png` | 同上 + 单字 + 字框/行框/图尺寸 | `HUAZI_REVISION` 或样式/贴图/几何变 |
| 动画烘焙 | `workspace/cache/huazi/baked/<baked key>/{frames,still.png,seq.mov,region.json}` | `HuaziBaker.key_of`：factory.revision + 样式/文字/字高/位置/画布/字体/动画预设/帧数/fps/横缩/字距/贴图指纹 | 同上任一变化 |
| GL 材料 | `workspace/cache/huazi/gl/<baked key>/` | 直接用 baked key + `MATERIAL_REVISION` | 版本不符/失败/超时 |

- 成片复用指纹 `RENDER_REVISION = "r10"`（`api/export_support.py:49`、前端 `lib/renderRevision.ts` 同步）。
- 版本常量现值：`HUAZI_REVISION=h25`、`huazi_gl_material.MATERIAL_REVISION = "hg2"`（逐帧路径在 `huazi.py`，各管各的）、`EFFECT_REVISION=fx6`（`effect_bake.py:30`）、
  整行特效 GL 材料 `MATERIAL_REVISION=gl2`。**以代码为准**，旧文档写的不一致时按本表。
- 预算：花字缓存 1024MB / 最长 30 天 / 保护 3 天 / `unit_level=2`（`infra/project/cache_budget.py:48-53`）；
  实测当前 277MB（`baked` 252.6MB、`chars` 12.7MB、根层 268 张整行 PNG）。
- 清理：`scripts/prune_caches.py`（默认干跑，`--apply` 才删）。老的 `scripts/prune_huazi_cache.py` 自带另一套
  天数/上限、写死 `workspace/cache/huazi`，**已被 `prune_caches.py` 覆盖**，只作历史入口（审计 E9）。
  注意：**没有自动 GC**（审计 E10），预算要人跑脚本才生效。

### 3.4 `scripts/huazi/*` 工具 vs 一次性

| 脚本 | 性质 | 用途 |
| --- | --- | --- |
| `build_style_config.py` | **工具**（`--write` 才落盘） | 从剪映效果包读参数 → 写 `config/huazi_styles.json` 的 SDF 条目（含标定表 `CALIBRATION`） |
| `check_assets.py` | **工具** | 打包/部署前自检：样式表引用的贴图在不在（缺了退出码 1） |
| `verify_new_styles.py` | **工具**（需要参考帧） | 对用户导出的参考帧逐层/逐色 IoU + 边界区 MAE；参考帧放 `workspace/reports/huazi/exports/new/`（**本机当前没有，需用户重新导出**） |
| `tune_new_styles.py` | **工具**（标定） | 用基准帧网格搜索"贴图变换"（缩放/旋转），`--write` 写回样式表 |
| `pack_inventory.py` | 一次性（生成文档） | 生成三套新花字的完整参数清单 → 旧的 `archive/huazi/HUAZI_NEW_STYLES.md` |
| `dump_effect_pack.py` | 一次性（取证） | 把剪映 `%SerializedFormat%@` 效果包解成 JSON，核对参数 |
| `amg_serialized.py` | 库 | 效果包容器读取（被上面几个 import） |

### 3.5 加一套新花字（步骤）

1. **纯 textstyle 型（最省事）**：在 `config/huazi_styles.json` 加 `{id,name,kind:"textstyle",font,textstyle:{...}}`；
   校验 `huazi_style_io.py` 会逐字段报错；面板/缩略图/出片自动生效（`catalog.list_options()`、`huazi.py` textstyle 分支）。
2. **SDF 型**：`{kind:"sdf", sdf:{unit_ratio,offset_ratio,gradient_span,gradient_offset,layers:[...]}}`；
   贴图放 `workspace/assets/jianying_textures/huazi/`，跑 `check_assets.py`；参数若来自剪映包，用
   `build_style_config.py --write` 生成、`tune_new_styles.py` 标定贴图变换，**别手抄**。
3. **版本**：只加样式/换贴图**不用**升 `HUAZI_REVISION`（key 里有样式和贴图指纹）；只有改算法（合成顺序/公式）才升。
4. **验证**：`pytest tests/test_huazi_stages.py tests/test_render_huazi.py -q` + `check_assets.py`；
   有参考帧再跑 `verify_new_styles.py`（逐层 IoU）。真烧片用例要 `-m render`。
5. **打包**：新贴图要同步进 `packaging/stage_content.ps1` 的 workspace 种子清单（现在写死 3 张），否则安装版丢图。
6. **预览**：静态样式不用改前端；要让逐字动画走 GL，确认 `huazi_gl_worker` 的几何仍与 `huazi_bake` 一致（有对拍测试）。

## 4. 质量门禁/判据

### 4.1 H7（"GPU 能不能替 CPU"的统一口径）

`docs/plans/UPGRADE_MASTER_PLAN_2026-11.md:401`：黄金帧 **mean abs diff ≤2/255、alpha IoU ≥0.98、1080p 单帧 ≤30ms**。
实现里判定按**抽样帧最差帧**：`scripts/bench/golden_01031_gold.py:gate_flags`（MAE 取 max、IoU 取 min）。
花字当前**没有 GPU 出片**，所以 H7 只作为"将来若做 GPU"的门槛；已用它量过金粉
（GPU 整帧 MAE 最差 0.1457、alpha IoU 最差 0.9823，过线；见 `workspace/reports/effect_golden_01031/metrics.json`）。

### 4.2 花字自己的对拍基线（CPU 路径）

| 验收项 | 数字 | 出处 |
| --- | --- | --- |
| 逐字拼回 vs 整行渲染（墨迹区平均色差） | 0.055~0.094/255（修完前缀宽度后 0.063/255） | `archive/huazi/HUAZI_ANIMATION.md` §5 |
| 定格帧 / 定格段 vs 整行渲染 | 逐像素一致（容差 2/255，测试钉住） | `tests/test_render_huazi.py` |
| 蓝底红底逐层 IoU（严格 / 1px） | 白字 0.9408/0.9997、红体 0.8479/0.9558、蓝影 0.8711/0.9970、黑阴影 0.7978/0.9565 | `archive/huazi/HUAZI_HANDOFF.md` §3 |
| 黄底金 | 填充 0.9999、描边 0.9990、深红影 0.9868、白发光 0.9646（1px）；全图 MAE 0.747、文字窗 7.575（门槛 ≤1.0/≤8.0） | 同上 |
| 三套新花字（对用户导出帧，1px IoU） | 红3D：白边 0.9451/填充 0.9493；橙黄：黑层 0.9541/白边 0.9627/填充 0.9819；裂缝：白 0.9724/黑 0.9469 | 同上 |
| 预览 GL 几何 vs 烘焙 region | 对拍测试（worker 算的 region 必须等于真实烘焙 `region.json`） | `tests/test_api_preview_huazi_gl.py` |

严格 IoU 偏低的原因已记录：参考帧是 H.264 压过的，细阴影 2~13px 会被压糊，1px 容差才是可用口径；
红3D/裂缝的贴图是**每字随机偏移**（引擎 `texcoord3/4`），只能近似标定。

### 4.3 测试与基准清单

- 测试（8 个文件，共 68 条）：`test_huazi_style_io`(10)、`test_huazi_layout`(5)、`test_plan_huazi`(5)、
  `test_huazi_graph`(7)、`test_huazi_stages`(9)、`test_huazi_animation`(4)、`test_render_huazi`(13，真烧片)、
  `test_api_preview_huazi_gl`(15)。
- 基准：`scripts/bench/bench_huazi_export_cost.py`（A 真实工程 / B 20 行压测，产物 `workspace/reports/huazi_export_cost/metrics.json`）；
  `scripts/bench/gl_preview_huazi_check.mjs` + `gl_preview_huazi_page.js/fixtures.py`（预览 GL 真跑）；
  `scripts/bench/golden_01031_gold.py`（金粉 H7，花字不参与）。

## 5. 坑

1. **SDF 母版生成贵**：每个字要一次"前缀母版"（ffmpeg `drawtext` + 2 次 `cv2.distanceTransform`，
   `huazi_sdf._draw_alpha/master_distance`），实测 ≈**0.28s/字**（3 字 0.84s、6 字 2.26s、8 字文字层 3.28s，
   `archive/huazi/HUAZI_EXPORT_GPU.md` §2）。母版按 `(文字, 字体)` 缓存在工厂实例内存里，冷启动/换字才重算。
2. **27 字超长行撑爆逐字缓存（需复测花字侧量级）**：`EffectTextRenderer` 逐字缓存预算 300MB
   （`infra/render/effect_text.py:67-69`），27 字×约 14.7MB≈397MB 被 LRU 逐出 → 每帧重栅格，
   压测里 snow 行从 ~7s/行涨到 **82.5s/行**（`docs/LONGFILM_10MIN.md` §3.2/§5）。这是**整行特效行**的数字；
   花字的逐字图是**小图落盘**（`chars/`），机制不同，**花字侧未实测，需复测**（预估同量级风险较低，但别当结论）。
3. **最后一帧/定格段必须用整行图**：`huazi_bake` 明确"加不加动画定下来长得一样"——动画最后一帧和定格图都取自
   整行渲染图裁切，逐字合成复现不了；预览 GL 也只出前 frames-1 帧（`MATERIAL_REVISION hg2` 起）。
4. **花字行 + 整行特效行不能重复叠**：走 snow/gold 的行，花字只当"特效文字层"（`effect_layout`/`huazi_overlay_of`），
   不再单独叠一张，否则重影（`huazi_layout.huazi_placements` 跳过特效行）。
5. **缓存只增不减 + 无自动 GC**：整行 PNG、逐字图、baked 帧序列都靠 key 命中；预算 1024MB 要人跑
   `prune_caches.py` 才生效（审计 E10）。改算法升 `HUAZI_REVISION`，改贴图不用升（指纹进 key）。
6. **字体缺文件会静默回落**：花字跟随行字体（`overlay.font`）；打包只带思源两份+OPPO H，而 UI 放开 OPPO 五档
   （审计 E3，**已知不一致、待定**）——安装版选 L/R/M/B 会退回默认字体且不报错。
7. **预览 GL 是 opt-in**：预览接口不传 `gl=1` 就没有材料；材料失败一次该行就永久 2D（重启才重试）。
   前端 `gpuEffects=off` 时永远 2D（排障/对比用）。

## 6. 常见命令速查

```powershell
# 代码级 + 真烧片
.venv\Scripts\python.exe -m pytest tests\test_huazi_stages.py tests\test_render_huazi.py -q
# 贴图/字体自检（缺了退出码 1）
.venv\Scripts\python.exe scripts\huazi\check_assets.py
# 对导出帧逐层 IoU（需要参考帧）
.venv\Scripts\python.exe scripts\huazi\verify_new_styles.py
# 参数重生成 / 贴图标定（会改配置，--write 才落盘）
.venv\Scripts\python.exe scripts\huazi\build_style_config.py --write
.venv\Scripts\python.exe scripts\huazi\tune_new_styles.py <id> --write
# 缓存预算（默认干跑）
.venv\Scripts\python.exe scripts\prune_caches.py
# 花字出片成本评估（A+B，约 3 分钟）
.venv\Scripts\python.exe scripts\bench\bench_huazi_export_cost.py
```

## 7. 历史文档指针（Lead 正在归档；未移动前先用原路径）

| 旧文档 | 归档后位置（待生效） | 内容 |
| --- | --- | --- |
| `docs/archive/huazi/HUAZI_ANIMATION.md` | `docs/archive/huazi/` | 花字+逐字动画的落地过程、逐字栅格/前缀宽度坑 |
| `docs/archive/huazi/HUAZI_HANDOFF.md` | `docs/archive/huazi/` | 五套样式参数来源、逐层 IoU 验收、代码地图 |
| `docs/archive/huazi/HUAZI_NEW_STYLES.md` | `docs/archive/huazi/` | 三套新花字的完整参数清单（`pack_inventory.py` 生成） |
| `docs/archive/huazi/ANIMATION_HUAZI_PLAYBOOK.md` | `docs/archive/huazi/` | 字幕动画+花字施工手册（注册点、加新样式清单、复用清单） |
| `docs/archive/huazi/ANIM_EFFECT_LAYER.md` | `docs/archive/huazi/` | 金粉/冰雪整行特效层实现与已知偏差 |
| `docs/archive/huazi/ANIM_PARITY_2026-11-12.md` | `docs/archive/huazi/` | 金粉/冰雪 1:1 复刻门禁 + scale_start 标定 |
| `docs/archive/huazi/HUAZI_EXPORT_GPU.md` | `docs/archive/huazi/` | 出片 GPU 评估（数据、复杂度、no-go） |

另外：旧文档引用的 `SDF_ACCEPTANCE.md` / `TEXTSTYLE_ACCEPTANCE.md`（蓝底/黄底逐层验收细节）**已不在仓库**；
`workspace/agent/huazi_verify_app.py`、`huazi_verify_yellow.py` 是本机的一次性验收脚本（不进 git，可能被清理）。

## 8. 维护约定

- **改算法**（合成顺序/公式/几何）：升 `HUAZI_REVISION`，同步查 `RENDER_REVISION` 是否也要升，跑 §4.3 测试。
- **加/改样式或贴图**：只改 `config/huazi_styles.json` + 贴图目录，不需要升版本；跑 `check_assets.py`。
- **改预览 GL 材料格式**：升 `huazi_gl_material.MATERIAL_REVISION`，旧材料自动失效；跑
  `tests/test_api_preview_huazi_gl.py`（含 region 对拍）。
- 新增数字进本文时标出处（报告/命令）；没有复跑的就写「需复测」，别把旧数字当现状。
