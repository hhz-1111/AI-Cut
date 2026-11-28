# 自动剪辑工具 技术方案（TECH DESIGN）

> ⚠️ **本文档是 v1.0 基线。以下内容已被 `docs/MASTER_BLUEPRINT.md`（v2.0 融合版）取代，请以蓝图为准：**
> - **技术选型**（渲染引擎 / 时间轴 UI / ASR / 数据库 / 进程模型）→ 蓝图第二部分
> - **自研与复用边界** → 蓝图第三部分
> - **前后端页面与服务划分、代码目录结构** → 蓝图第四、五部分
> - **数据模型的三处新增字段** → 蓝图第七部分
> - **构建顺序与工期** → 蓝图第八部分
>
> **本文档仍然有效的部分**：§4 帧级时间模型、§5 检测算法信号设计、§6 语义配镜与检索、§7 FFmpeg 渲染实现（滤镜图/ASS/音频链，细节最全）、§9 API 清单、§14 踩坑清单。**这些是蓝图的具体实现依据，不要丢。**

> 配套文档：`docs/PRD.md`（产品需求）、`docs/TASKS.md`（任务拆解）、**`docs/MASTER_BLUEPRINT.md`（v2.0 架构总纲）**、**`docs/ADDENDUM.md`（v1.1 修正）**
> 本文档回答一个问题：**PRD 里的功能，具体怎么实现（细节层）。**

---

## 1. 设计约束与关键技术决策

### 1.1 硬约束（来自 PRD 的决策）

| 约束 | 技术含义 |
| --- | --- |
| 覆盖式替换，总时长不变 | 渲染采用 `overlay` 覆盖而非 `concat` 拼接；**时间轴是绝对帧号的集合，不重排** |
| 帧级精度 | 内部统一用帧号 `int`；一切时间换算走 `frame = round(seconds * fps)`；**禁止在业务层用 float 秒累加** |
| 先本地，后上云 | 分析/渲染服务必须**无状态化 + 可容器化**；存储访问走适配器抽象 |
| 竖屏 1080×1920 优先 | 安全区、默认字号、默认合成模式都按 9:16 设计 |
| AI 只出建议 | 检测/分类结果必须与"用户决策"分离存储，任何自动结果都可整体回滚 |

### 1.2 五个关键技术决策（含理由）

| # | 决策 | 备选方案 | 选择理由 |
| --- | --- | --- | --- |
| D-1 | **时间轴用纯 JSON 声明式描述，渲染时翻译成 FFmpeg filter_complex** | ① 用 MoviePy 逐帧合成 ② 用浏览器端 Canvas 逐帧渲染导出 | FFmpeg 一次编解码，速度是逐帧合成的 10–50 倍；MoviePy 出片质量与时序控制都不如原生 filter graph；浏览器端导出无法处理 4K 长视频 |
| D-2 | **字幕用 libass + ASS 格式烧录** | ① drawtext 逐条画 ② 自绘 Canvas 逐帧 | ASS 原生支持描边/阴影/定位/卡拉OK动画/字体回退，`drawtext` 做不到这些；自绘等于重写 libass |
| D-3 | **语义对齐用"文案+音频强制对齐"，而非纯 ASR** | 纯 ASR 转写后模糊匹配 | 用户手上有逐字稿（标准答案），强制对齐只求时间 → 零幻觉、专有名词 100% 正确。ASR 只作为兜底 |
| D-4 | **预览用浏览器端实时合成 + 低清代理** | ① 服务端渲染预览片段 ② 不预览直接导出 | 剪辑体验的生死线是"拖拽跟手"。浏览器端 Canvas/WebGL 合成能做到 <80ms 反馈，服务端渲染做不到 |
| D-5 | **SQLite + 本地文件系统（一期）→ PostgreSQL + 对象存储（二期）** | 一期直接上 PostgreSQL | 一期单人本地，SQLite 零运维；但**所有数据访问走 Repository 层**，二期换驱动不改业务代码 |

---

## 2. 系统架构

### 2.1 一期（本地桌面形态）

```
┌────────────────────────────────────────────────────────────────────────┐
│  前端（浏览器 / 内嵌 WebView）                                          │
│  React + TypeScript + Vite                                             │
│  ┌──────────────┬────────────────┬──────────────┬───────────────────┐  │
│  │ 时间轴编辑器  │ 预览播放器      │ 素材面板      │ 方案卡片流         │  │
│  │ (Canvas 2D)  │ (Video+Canvas  │ (虚拟滚动网格) │ (键盘审核)         │  │
│  │              │  +WebVTT 字幕)  │              │                   │  │
│  └──────────────┴────────────────┴──────────────┴───────────────────┘  │
│         │  HTTP/JSON (REST)        │  WebSocket (任务进度)              │
└─────────┼──────────────────────────┼───────────────────────────────────┘
          ▼                          ▼
┌────────────────────────────────────────────────────────────────────────┐
│  后端（本地 Python 进程，FastAPI + Uvicorn）                             │
│                                                                        │
│  ┌────────────────┐  ┌────────────────┐  ┌──────────────────────────┐  │
│  │ API 层          │  │ 任务编排层      │  │ 领域服务层                │  │
│  │ /projects      │  │ JobQueue       │  │ TimelineService          │  │
│  │ /assets        │─▶│ (进程池+进度    │─▶│ AlignmentService         │  │
│  │ /timeline      │  │  上报+取消)     │  │ DetectionService         │  │
│  │ /analyze       │  │                │  │ SemanticService          │  │
│  │ /render        │  │                │  │ SubtitleService          │  │
│  │ /jobs          │  │                │  │ RenderService            │  │
│  └────────────────┘  └────────────────┘  └──────────────────────────┘  │
│           │                   │                      │                │
│  ┌────────▼───────────────────▼──────────────────────▼─────────────┐  │
│  │ 基础设施层                                                       │  │
│  │  MediaProbe(ffprobe) │ FrameExtractor │ FfmpegRunner │ AssWriter │  │
│  │  AsrEngine(faster-whisper) │ Aligner │ Detectors(YOLO/InsightFace│  │
│  │  /MediaPipe) │ Embedder(CLIP) │ LLMClient │ HWAccelProbe          │  │
│  │  Repository(SQLite) │ StorageAdapter(本地盘) │ CacheService       │  │
│  └──────────────────────────────────────────────────────────────────┘  │
│                                                                        │
│  外部二进制依赖：ffmpeg / ffprobe（必需）、可选 CUDA Runtime             │
└────────────────────────────────────────────────────────────────────────┘
          │
          ▼
  工作目录（可配置）
  ├─ workspace/<project_id>/
  │    ├─ source/        源视频（Base）
  │    ├─ proxy/         540×960 代理（预览用）
  │    ├─ thumbs/        缩略图 / 抽帧
  │    ├─ cache/         分析中间结果（帧特征、ASR 结果、检测结果）
  │    ├─ segments/      局部重渲染片段
  │    └─ export/        成片输出
  ├─ library/
  │    ├─ assets/        素材原文件（按哈希分目录）
  │    ├─ proxy/         素材代理
  │    └─ thumbs/        素材缩略图
  ├─ fonts/              上传的自定义字体
  └─ cut.db              SQLite 数据库
```

### 2.2 二期（云端团队形态）

```
                       ┌──────────────┐
        浏览器 ───────▶│  Nginx / LB  │
        (团队成员)      └──────┬───────┘
                              ▼
                    ┌──────────────────┐
                    │  API 服务 (N×)    │  ← 无状态，可水平扩容
                    │  鉴权 / 租户隔离   │
                    └────────┬─────────┘
                             │
              ┌──────────────┼──────────────┐
              ▼              ▼              ▼
      ┌─────────────┐ ┌───────────┐ ┌──────────────┐
      │ PostgreSQL  │ │  Redis    │ │ 对象存储      │
      │ 元数据/工程  │ │ 队列/缓存  │ │ 素材/成片     │
      └─────────────┘ └─────┬─────┘ └──────────────┘
                            │
        ┌───────────────────┼────────────────────┐
        ▼                   ▼                    ▼
┌───────────────┐  ┌───────────────┐  ┌──────────────────┐
│ 分析 Worker    │  │ 语义 Worker   │  │ 渲染 Worker (GPU) │
│ (CPU/GPU 池)   │  │ (LLM/CLIP)    │  │ (NVENC, 可扩缩)   │
│ 场景/人脸/嘴动  │  │ 分类/检索      │  │ 分段并行渲染       │
└───────────────┘  └───────────────┘  └──────────────────┘
```

**一期就为二期做的准备**（成本极低，收益极大）：

| 准备 | 做法 |
| --- | --- |
| 存储抽象 | `StorageAdapter` 接口：`get_path(key) / put(key, file) / url(key)`。本地盘实现直接返回路径；二期实现返回 S3 预签名 URL |
| 服务无状态 | 所有状态进 DB 和存储，进程内不缓存工程状态；任务参数全部序列化进队列消息 |
| 任务队列抽象 | `JobQueue.submit(job) / status(id) / cancel(id)`。一期用进程池实现，二期换 Redis+Celery 实现，调用方代码不变 |
| 多租户字段 | 所有表都带 `owner_id`，一期固定为 `"local"`，二期直接启用 |
| 配置外置 | 阈值、路径、模型名、API Key 全走 `config.yaml` + 环境变量 |

---

## 3. 核心数据模型

### 3.1 时间轴（Timeline）— 系统的唯一真相源

时间轴的完整定义如下。**这是整个项目最重要的数据结构，先定死它再写代码。**

```jsonc
{
  "schema_version": "1.0",
  "project_id": "prj_01HXYZ",
  "fps": 30,                       // 恒定帧率(CFR)，转码后保证
  "duration_frames": 5400,         // = 180.0 秒 × 30
  "canvas": { "w": 1080, "h": 1920, "sar": "1:1", "bg": "#000000" },

  // ---- BASE：源视频（口播原片）。音轨唯一来源 ----
  "base": {
    "asset_id": "ast_base_001",
    "path": "source/base.mp4",
    "in_frame": 0,                 // 若只取源视频的一段
    "out_frame": 5400,
    "video_enabled": true,         // 可用于"整段静音只留音频"的场景
    "audio": {
      "gain_db": 0.0,
      "loudnorm": { "enabled": true, "i": -14.0, "tp": -1.5 },
      "denoise": { "enabled": false, "strength": 0.3 },
      "silence_suppress": { "enabled": false, "threshold_db": -45, "min_ms": 400 }
    }
  },

  // ---- 空镜覆盖轨：覆盖式替换的执行体 ----
  // 约束：区间不重叠；start < end；end <= duration_frames
  "brolls": [
    {
      "id": "br_001",
      "start_frame": 375,          // 含
      "end_frame": 540,            // 不含（半开区间，避免边界重复）
      "locked": false,             // 锁定后批量操作不动它
      "status": "confirmed",       // suggested | confirmed | rejected | manual
      "confidence": 0.92,          // 来自自动建议时记录

      // 语义属性（驱动素材检索与文案绑定）
      "semantics": {
        "category": "利益点",
        "keywords_hit": ["便宜", "立减"],
        "source": "rule",          // rule | llm | manual
        "reason": "命中关键词「立减」",
        "script_sentence_id": "sent_014"
      },

      // 素材与适配
      "asset": {
        "asset_id": "ast_broll_778",
        "src_in_frame": 45,        // 素材入点（源素材帧号）
        "take_mode": "middle",     // middle | head | tail | manual
        "speed": 1.0,              // 变速（空镜通常静音，无需 atempo）
        "mute": true               // 空镜原声是否保留（默认静音）
      },

      // 画面适配（比例不匹配时的处理）
      "fit": {
        "mode": "cover_crop",      // cover_crop | contain_letterbox | blur_bg | solid_bg | split_screen
        "bg": "#000000",
        "offset": { "x": 0.0, "y": 0.0 },   // 归一化 -1..1，微调取景
        "scale": 1.0,
        "ken_burns": { "enabled": false, "from": 1.0, "to": 1.08 }
      },

      // 过渡：影响该区间**进入**时的效果
      "transition_in":  { "type": "none", "frames": 0 },  // none|fade|slide_l|slide_r|wipe|zoom
      "transition_out": { "type": "none", "frames": 0 },

      // 叠加在空镜之上的内容（如价格牌）
      "overlays": [
        {
          "id": "ov_001",
          "type": "image",
          "asset_id": "ast_img_012",
          "rect": { "x": 0.10, "y": 0.62, "w": 0.80, "h": 0.20 },  // 归一化
          "rotation": 0, "opacity": 1.0, "radius_px": 16,
          "anim_in":  { "type": "slide_up", "frames": 12, "easing": "ease_out" },
          "anim_out": { "type": "fade_out", "frames": 10 },
          "rel": { "start_offset": 6, "end_offset": -6 }  // 相对区间起止帧的偏移
        }
      ]
    }
  ],

  // ---- 字幕 ----
  "subtitles": {
    "enabled": true,
    "content_source": "forced_alignment",   // forced_alignment|asr|imported|manual
    "style_ref": "substyle_brand_v2",       // 引用样式模板
    "style_override": null,                 // 项目级覆盖（局部改样式）
    "legacy_cover": {                       // 旧字幕处理（PRD F5.2）
      "mode": "band",                       // none|band|smart_ocr
      "rect": { "x": 0.0, "y": 0.80, "w": 1.0, "h": 0.20 },
      "fill": { "type": "blur", "radius": 18 },
      // type: blur | solid | gradient
      "solid_color": "#000000CC",
      "feather_px": 12
    },
    "lines": [
      {
        "id": "sub_001",
        "start_frame": 375, "end_frame": 400,
        "text": "今天这个价格真的很划算",
        "sentence_id": "sent_014",
        "char_times": [                    // 字级时间（卡拉OK动画用）
          { "ch": "今", "f": 375 }, { "ch": "天", "f": 378 }
        ],
        "highlight": [ { "text": "划算", "color": "#FFD400", "scale": 1.1 } ],
        "pos_override": null,              // {x, y, align} 覆盖模板位置
        "style_override": null,
        "locked": false
      }
    ]
  },

  // ---- 音频叠加轨 ----
  "audio_tracks": [
    {
      "id": "bgm_001",
      "kind": "bgm",                       // bgm | sfx | vo
      "asset_id": "ast_audio_033",
      "start_frame": 0, "end_frame": 5400,
      "gain_db": -18.0,
      "loop": true,
      "loop_crossfade_ms": 400,
      "fade_in_frames": 45, "fade_out_frames": 60,
      "ducking": {                         // 自动闪避
        "enabled": true,
        "sidechain": "base_voice",         // 触发源：口播人声
        "threshold": 0.05, "ratio": 8.0, "attack_ms": 20, "release_ms": 320,
        "target_gain_db": -20.0
      },
      "segments": [                        // 可选：分段音量包络
        { "start_frame": 0, "end_frame": 900, "gain_db": -20.0 }
      ]
    }
  ],

  // ---- 全局图片/贴图轨（独立于空镜的叠加层） ----
  "image_overlays": [
    {
      "id": "img_ov_001",
      "asset_id": "ast_img_logo",
      "start_frame": 0, "end_frame": 5400,
      "rect": { "x": 0.72, "y": 0.06, "w": 0.20, "h": 0.06 },
      "opacity": 0.85,
      "anim_in": { "type": "fade_in", "frames": 20 },
      "anim_out": { "type": "none", "frames": 0 }
    }
  ],

  // ---- 渲染与导出 ----
  "output": {
    "w": 1080, "h": 1920, "fps": 30,
    "vcodec": "h264_nvenc",              // 自动探测后写入
    "vbitrate": "12M", "pix_fmt": "yuv420p", "preset": "p5", "cq": 21,
    "acodec": "aac", "abitrate": "192k", "ar": 48000,
    "faststart": true,
    "safe_area_check": true
  },

  // ---- 元信息 ----
  "meta": {
    "created_at": "2026-02-14T10:00:00Z",
    "updated_at": "2026-02-14T11:30:00Z",
    "type": "edit_existing",             // edit_existing | script_to_video（二期）
    "tags": ["女装", "春季"],
    "schema_notes": "..."
  }
}
```

**设计要点说明**：

1. **半开区间 `[start, end)`**：相邻区间可以首尾相接而不重叠，避免"边界帧归谁"的歧义。
2. **所有时间为帧号整数**：杜绝浮点漂移。
3. **`fit` / `transition` / `ducking` 都是显式配置**：不做隐式默认，导出的工程文件是自解释的。
4. **`semantics` 记录推荐理由**：满足 PRD"所有推荐必须给理由"的要求，也为后续训练留数据。
5. **`style_ref` 引用样式模板而非内联**：改一次模板，所有引用它的工程跟着变（品牌一致性）。

### 3.2 数据库表（SQLite，一期）

```sql
-- 工程
CREATE TABLE projects (
  id            TEXT PRIMARY KEY,
  name          TEXT NOT NULL,
  type          TEXT NOT NULL DEFAULT 'edit_existing',
  owner_id      TEXT NOT NULL DEFAULT 'local',      -- 二期多租户
  timeline_json TEXT NOT NULL,                       -- 时间轴（见 3.1）
  base_asset_id TEXT,
  script_text   TEXT,
  status        TEXT NOT NULL DEFAULT 'draft',       -- draft|ready|rendering|done|failed
  created_at    TEXT NOT NULL, updated_at TEXT NOT NULL
);

-- 工程版本快照（撤销/回滚/客户审核版）
CREATE TABLE project_versions (
  id          TEXT PRIMARY KEY,
  project_id  TEXT NOT NULL REFERENCES projects(id) ON DELETE CASCADE,
  label       TEXT,                                  -- "客户审核版"
  timeline_json TEXT NOT NULL,
  created_at  TEXT NOT NULL
);

-- 素材库
CREATE TABLE libraries (
  id TEXT PRIMARY KEY, name TEXT NOT NULL,
  owner_id TEXT NOT NULL DEFAULT 'local',
  created_at TEXT NOT NULL
);
CREATE TABLE categories (
  id TEXT PRIMARY KEY,
  library_id TEXT NOT NULL REFERENCES libraries(id) ON DELETE CASCADE,
  parent_id TEXT REFERENCES categories(id),           -- 两级
  name TEXT NOT NULL, color TEXT, sort_order INTEGER DEFAULT 0,
  keywords TEXT                                       -- JSON: 该分类的触发关键词
);

-- 素材
CREATE TABLE assets (
  id            TEXT PRIMARY KEY,
  library_id    TEXT REFERENCES libraries(id),
  category_id   TEXT REFERENCES categories(id),
  kind          TEXT NOT NULL,                        -- video|image|audio
  orig_name     TEXT NOT NULL,
  rel_path      TEXT NOT NULL,                        -- 相对 library 根，便于迁移
  content_hash  TEXT NOT NULL,                        -- sha256 完全相同去重
  phash         TEXT,                                 -- 感知哈希近似去重
  bytes         INTEGER,
  duration_ms   INTEGER,                              -- video/audio
  fps           REAL, width INTEGER, height INTEGER,
  vcodec TEXT, acodec TEXT,
  has_audio     INTEGER DEFAULT 0,
  thumb_path    TEXT, proxy_path TEXT,
  quality_score REAL,                                 -- 0-1，模糊/抖动/水印评估
  auto_tags     TEXT,                                 -- JSON: 模型自动标签
  manual_tags   TEXT,                                 -- JSON: 人工标签
  description   TEXT,
  source        TEXT,                                 -- 来源说明
  license       TEXT,                                 -- own|purchased|web|unknown
  license_expire TEXT,
  commercial_ok INTEGER DEFAULT 1,
  disabled      INTEGER DEFAULT 0,
  created_at    TEXT NOT NULL
);
CREATE UNIQUE INDEX ux_assets_hash ON assets(content_hash);
CREATE INDEX ix_assets_cat ON assets(category_id, disabled);

-- 素材使用记录（驱动"新鲜度"排序与统计）
CREATE TABLE asset_usage (
  id INTEGER PRIMARY KEY AUTOINCREMENT,
  asset_id TEXT NOT NULL REFERENCES assets(id) ON DELETE CASCADE,
  project_id TEXT NOT NULL,
  start_frame INTEGER, end_frame INTEGER,
  accepted INTEGER,                                   -- 1=人工采纳 0=被换掉
  used_at TEXT NOT NULL
);
CREATE INDEX ix_usage_asset ON asset_usage(asset_id, used_at);

-- 字幕样式模板
CREATE TABLE substyle_templates (
  id TEXT PRIMARY KEY, name TEXT NOT NULL,
  owner_id TEXT NOT NULL DEFAULT 'local',
  spec_json TEXT NOT NULL,                            -- 完整样式 spec
  is_default INTEGER DEFAULT 0,
  created_at TEXT NOT NULL
);

-- 文案句子与对齐结果（缓存，重算不用重跑 ASR）
CREATE TABLE script_sentences (
  id TEXT PRIMARY KEY,
  project_id TEXT NOT NULL REFERENCES projects(id) ON DELETE CASCADE,
  idx INTEGER NOT NULL,
  text TEXT NOT NULL,
  start_frame INTEGER, end_frame INTEGER,
  category TEXT, keywords TEXT,                       -- 语义分析结果
  confidence REAL, analyzer TEXT
);

-- 空镜区间检测候选（保留原始建议，便于"恢复到自动方案"）
CREATE TABLE boundary_candidates (
  id TEXT PRIMARY KEY,
  project_id TEXT NOT NULL REFERENCES projects(id) ON DELETE CASCADE,
  start_frame INTEGER NOT NULL, end_frame INTEGER NOT NULL,
  label TEXT NOT NULL,                                -- talking_head|broll
  score REAL NOT NULL,
  signals TEXT NOT NULL,                              -- JSON: 各信号分项
  detector_version TEXT,
  created_at TEXT NOT NULL
);

-- 任务
CREATE TABLE jobs (
  id TEXT PRIMARY KEY,
  project_id TEXT, kind TEXT NOT NULL,                -- probe|proxy|asr|align|detect|semantic|render|export
  status TEXT NOT NULL,                               -- queued|running|done|failed|canceled
  progress REAL DEFAULT 0, stage TEXT,
  params_json TEXT, result_json TEXT, error TEXT,
  created_at TEXT NOT NULL, started_at TEXT, finished_at TEXT
);

-- 检测反馈（用户采纳/否决自动建议 → 改进数据）
CREATE TABLE detection_feedback (
  id INTEGER PRIMARY KEY AUTOINCREMENT,
  project_id TEXT NOT NULL,
  candidate_id TEXT, action TEXT NOT NULL,            -- accept|reject|adjust
  adjusted_start INTEGER, adjusted_end INTEGER,
  created_at TEXT NOT NULL
);
```

---

## 4. 帧级时间模型（先说清，否则全是坑）

### 4.1 帧号 ↔ 秒 的唯一换算规则

```python
# 全项目只允许通过这两个函数换算，禁止散落各处手写乘法
def frame_to_sec(f: int, fps: Fraction) -> Fraction:
    return Fraction(f, 1) / fps

def sec_to_frame(s, fps: Fraction) -> int:
    return int((Fraction(s) * fps).__round__())   # 四舍五入，不是截断
```

**规则**：
- `fps` 内部用 `Fraction`（如 `30000/1001` 表示 29.97），不用 float。
- 用户输入 `12.5` 秒 → `sec_to_frame(12.5, 30) = 375`；输出展示 `frame_to_sec(375) = 12.5` → `00:00:12:15`。
- 显示格式 `HH:MM:SS:FF` 中的 `FF` 是该秒内的帧序号（0..fps-1）。

### 4.2 VFR（可变帧率）处理 — 必须做，否则全盘错误

手机录制的视频常见 VFR，一旦不处理：
- 源文件 `nb_frames` 与实际解码帧数不一致；
- "第 375 帧"在 FFmpeg 里对应的时间点与前端计算的不同 → **音画不同步**。

**处理流程**：
```
1. ffprobe 检测：
   - r_frame_rate vs avg_frame_rate 不一致 → 疑似 VFR
   - 用 `-vf showinfo` 或 `ffprobe -show_frames` 抽样检查 pkt_pts_time 间隔是否均匀
2. 判定 VFR 后，导入阶段强制转 CFR：
   ffmpeg -i in.mp4 -vsync cfr -r 30 -c:v libx264 -crf 16 -preset fast \
          -c:a copy -movflags +faststart base_cfr.mp4
3. 校验：|nb_frames - (duration * fps)| <= 1 帧，否则重试或报错
4. 后续一切以 base_cfr.mp4 为准，原始文件只作备份
```

### 4.3 区间约束校验（导出前必跑）

```python
def validate_timeline(tl) -> list[str]:
    errs = []
    brs = sorted(tl["brolls"], key=lambda b: b["start_frame"])
    for b in brs:
        if b["start_frame"] >= b["end_frame"]: errs.append(f"{b['id']} 起点晚于终点")
        if b["end_frame"] > tl["duration_frames"]: errs.append(f"{b['id']} 超出视频时长")
        if b["end_frame"] - b["start_frame"] < MIN_FRAMES: errs.append(f"{b['id']} 区间过短")
        if b["asset"]["asset_id"] not in existing_asset_ids: errs.append(f"{b['id']} 素材缺失")
    for a, b in zip(brs, brs[1:]):
        if a["end_frame"] > b["start_frame"]: errs.append(f"{a['id']} 与 {b['id']} 重叠")
    # 素材时长是否够（考虑变速）
    ...
    return errs
```

---

## 5. 空镜区间检测算法（F2.2）

### 5.1 总体思路

不是"训练一个分类器"（数据不够），而是**多路弱信号加权 + 双阈值滞回 + 人工确认**。

```
源视频
  │
  ├─▶ [1] 镜头切分 (PySceneDetect)  ──▶ 候选镜头边界（content detector）
  │
  ├─▶ [2] 抽帧 @ 5fps → 人脸检测 + 人体姿态 ──▶ 有无人物、脸框大小、躯干朝向
  │
  ├─▶ [3] 抽帧 @ 10fps → 嘴部区域帧间差分/光流 ──▶ 嘴部活跃度时间序列
  │
  ├─▶ [4] 抽帧 @ 5fps → 全帧光流强度 + 直方图差异 ──▶ 背景是否持续变化
  │
  └─▶ [5] 抽帧 @ 2fps → OCR（可选）──▶ 是否存在字幕文本及其位置
                │
                ▼
        按镜头聚合打分 ──▶ score(镜头) ∈ [0,1]
                │
                ▼
        双阈值滞回 + 最小时长过滤 ──▶ 候选区间列表（含置信度与分项分）
                │
                ▼
        前端色带展示 ──▶ 人工增删改 ──▶【锁定】
```

### 5.2 各信号的具体算法

| 信号 | 实现 | 判据 | 权重（初始值，可调） |
| --- | --- | --- | --- |
| **S1 无人脸/无人** | InsightFace（人脸检测）或 YOLOv8n-pose（人体关键点）。每帧取最大人脸框面积占比 `face_ratio` | `face_ratio < 0.005` 且无人体框 → 强烈提示空镜 | 0.35 |
| **S2 嘴部不活跃** | ROIPooling 出嘴部区域（由关键点 48–67 或人脸框下半部推算）→ 相邻帧灰度差分均值 `mouth_diff` | 说话时 `mouth_diff` 明显高于静止。阈值从本片前 10 秒的**自适应中位数**推算，而非固定值 | 0.30 |
| **S3 人物位置/大小异常** | 人脸框中心偏离常规位置、面积突变（如突然只剩一只手） | 口播人像位置通常稳定；突变提示镜头已切走 | 0.15 |
| **S4 背景变化** | 全帧 Farneback 光流强度均值 `flow_mag`；相邻帧 HSV 直方图相关性 | `flow_mag` 高 + 直方图差异大 → 空镜（多为移动镜头或快切） | 0.20 |

**镜头级打分**（对镜头内所有采样帧的分数取**中位数**，抗异常帧）：

```python
def shot_score(frames) -> float:
    s1 = median([1.0 if (f.face_ratio < 0.005 and not f.has_person) else 0.0 for f in frames])
    s2 = median([1.0 if f.mouth_diff < f.mouth_threshold else 0.0 for f in frames])
    s3 = median([1.0 if f.person_pos_anomaly else 0.0 for f in frames])
    s4 = median([1.0 if (f.flow_mag > FLOW_HI and f.hist_diff > HIST_HI) else 0.0 for f in frames])
    return 0.35*s1 + 0.30*s2 + 0.15*s3 + 0.20*s4
```

### 5.3 双阈值滞回（避免边界抖动）

```
进入空镜态：score >= T_HIGH (默认 0.65)
退出空镜态：score <= T_LOW  (默认 0.35)
中间区间：保持当前状态（不切换）
+
最小时长：< 8 帧的候选直接丢弃
+ 片头片尾保护：默认忽略前 3 秒（Logo/片头）和后 3 秒（引导关注）
+ 边界微调：候选区间边界自动吸附到最近的镜头切分点（更符合人眼直觉）
```

### 5.4 输出与反馈闭环

- 输出写入 `boundary_candidates` 表，前端按置信度用不同透明度渲染色带。
- 用户采纳/否决/调整 → 写 `detection_feedback` 表。
- 二期用这些数据做**在线阈值调优**（按视频类型分别拟合 `T_HIGH/T_LOW`），或训练轻量分类器替换规则打分。

### 5.5 性能预算

| 步骤 | 3 分钟 1080×1920 视频 | 备注 |
| --- | --- | --- |
| 抽帧 @5fps | ~900 帧，8 秒 | 用 `ffmpeg -vf fps=5` 一次导出 JPEG |
| 人脸/姿态检测 | ~900 帧，GPU 12 秒 / CPU 90 秒 | YOLOv8n-pose 可批处理 |
| 嘴部光流 | 5 秒 | 只在 ROI 上算 |
| 镜头切分 | 3 秒 | PySceneDetect |
| **合计** | **GPU ≈ 30 秒，CPU ≈ 2 分钟** | 可接受，且有进度条 |

> 检测作为**后台任务**执行，不阻塞用户；用户可以在等待时先手工打点。

---

## 6. 文案语义对齐与素材检索（F3）

### 6.1 强制对齐（Forced Alignment）实现路径

这是本项目**性价比最高的技术选择**：用户有逐字稿 → 不需要 ASR 猜内容，只需要知道"每个字在什么时间"。

**方案 A（推荐，先做）：Whisper + 文案约束解码**
```
1. faster-whisper 转写音频，开启 word_timestamps=True
   → 得到带时间戳的识别文本（可能有错别字，但时间轴是对的）
2. 把识别文本与用户文案做序列对齐（difflib.SequenceMatcher / 编辑距离）
   → 建立"识别词 ↔ 文案词"的映射
3. 对映射上的文案词，直接继承对应识别词的时间戳
   → 得到文案的逐字时间戳（零幻觉：文字 100% 是用户的文案）
4. 用相邻时间戳插值补齐未映射的字
```

**方案 B（更准，后做）：专用强制对齐工具**
- `WhisperX`（带 wav2vec2 对齐，字级精度更好）
- `FunASR` 的 `fa`（中文强制对齐，工业级）
- `Montreal Forced Aligner`（需词典，精度最高但配置重）

**方案 C（云）：** 阿里云/腾讯云的"录音文件识别 + 文本对齐"接口。

**选型建议**：一期用 A（依赖少、装得动），二期评估 B 的 FunASR 中文对齐。

### 6.2 断句与分类

```python
# 断句：优先用文案本身的标点；文案没有标点则按 ASR 的 segment 边界
SENT_END = "。！？；…!?;\n"
MAX_SENT_CHARS = 40      # 超长句按逗号二次切分，避免一条字幕太长

# 分类引擎（双引擎，可独立开关）
def classify(sentence, analyzer_cfg) -> Category:
    # 引擎1：规则 + 词典（可解释、零成本、可自定义）
    hits = {cat: [kw for kw in kws if kw in sentence.text]
            for cat, kws in analyzer_cfg.keyword_dict.items()}
    rule_cat = max(hits, key=lambda c: len(hits[c])) if any(hits.values()) else None

    # 引擎2：LLM（覆盖规则的漏网之鱼）
    if analyzer_cfg.llm_enabled:
        llm_cat = llm_classify(sentence.text, schema=CATEGORY_ENUM)
    else:
        llm_cat = None

    if rule_cat and llm_cat and rule_cat != llm_cat:
        return Category(rule_cat, source="rule", reason=f"规则命中{hits[rule_cat]}，LLM判断为{llm_cat}（需人工确认）", confidence=0.55)
    if rule_cat: return Category(rule_cat, source="rule", reason=f"命中关键词{hits[rule_cat]}", confidence=0.85)
    if llm_cat:  return Category(llm_cat,  source="llm",  reason=f"LLM语义判断", confidence=0.75)
    return Category("其他", source="none", reason="无明确分类", confidence=0.3)
```

**LLM 提示词设计要点**：
- 输出严格 JSON（用 JSON Schema / function calling 约束），字段：`index, category, emotion, need_broll, broll_query, confidence`。
- 一次投喂全部句子（带序号），而不是逐句调用（省 token、有上下文）。
- 要求 `reason` 字段用中文一句话说明，直接展示给剪辑师。
- 分类枚举固定，不允许模型自创分类（否则素材库检索会失效）。
- 缓存：以 `(文案哈希, 提示词版本, 模型名)` 为 key 缓存结果。

### 6.3 素材检索与排序

```python
# 硬过滤
cand = assets.filter(
    category == target_category,
    disabled == False,
    duration_frames * (1/speed) >= slot_frames * 0.7,   # 至少能填 70%，否则优先排除
    id not in used_in_this_project,
    license_ok(commercial_ok, license_expire),
)

# 排序打分（各因子归一化后加权）
score = (
    W1 * duration_fit(asset, slot)      # 时长贴合度：1 - |slot-asset|/max(slot,asset)
  + W2 * freshness(asset)               # 近 30 天未用 = 1.0，用得越多越低
  + W3 * asset.quality_score            # 画质分
  + W4 * acceptance_rate(asset)         # 历史人工采纳率
  + W5 * random_jitter()                # 小扰动，便于出多版本
)
# 初始权重建议：W1=0.35, W2=0.25, W3=0.15, W4=0.20, W5=0.05
```

**向量检索（P3）**：用 CLIP（`ViT-B/32` 或 `SigLIP`）离线给每个素材抽 3–5 帧取平均，存 FAISS 索引；文本查询时用同模型的文本编码器 → 余弦相似度 topK。这让"有人在健身房举哑铃"这类语义查询成为可能。

---

## 7. 渲染引擎（最核心的实现）

### 7.1 整体策略

```
时间轴 JSON
   │
   ▼
┌──────────────────────────────────────────────────────────────┐
│ FfmpegGraphBuilder                                            │
│  1. split base 为 N+1 段（按空镜区间切）                        │
│  2. 每段 base 片段 → scale/pad 到画布                          │
│  3. 每个空镜素材 → trim → scale/crop/pad（按 fit.mode）→ 变帧率  │
│  4. 用 overlay + enable='between(t,a,b)' 覆盖                  │
│  5. 文本/图片叠加层 → overlay                                  │
│  6. 旧字幕遮挡带 → boxblur/drawbox                             │
│  7. 字幕 → ass 滤镜（libass）                                  │
│  8. 音频 → amix + sidechaincompress（闪避）→ loudnorm          │
│  9. 编码（NVENC/libx264）→ mp4                                 │
└──────────────────────────────────────────────────────────────┘
```

**为什么用 `overlay + enable=between()` 而不是切段拼接？**
- 一次解码、一次编码，速度快；
- 不会在拼接点产生关键帧/PTS 问题；
- 天然保持总时长不变（覆盖式的本质）。

**风险与规避**：区间多时 filter graph 会变得很长（30 个空镜 → 30 个 overlay 链）。FFmpeg 能扛住（几百个都没问题），但**调试困难**。
→ **对策**：GraphBuilder 必须能输出 `graph.txt` 供人阅读，且支持 `--only-segment N` 只渲染某个区间做验证。

### 7.2 完整可运行的 FFmpeg 命令模板

以"2 个空镜覆盖"为例（真实生成时由 GraphBuilder 拼接）：

```bash
ffmpeg -y \
  -i base_cfr.mp4 \
  -i broll_01.mp4 \
  -i broll_02.mp4 \
  -i bgm.mp3 \
  -i overlay_price.png \
  -filter_complex "
    [0:v]fps=30,scale=1080:1920:force_original_aspect_ratio=decrease,\
         pad=1080:1920:(ow-iw)/2:(oh-ih)/2:color=black,setsar=1[base];

    [1:v]trim=start_frame=45:end_frame=210,setpts=PTS-STARTPTS,fps=30,\
        scale=1080:1920:force_original_aspect_ratio=increase,\
         crop=1080:1920,setsar=1[b1];
    [2:v]trim=start_frame=0:end_frame=300,setpts=PTS-STARTPTS,fps=30,\
         scale=1080:1920:force_original_aspect_ratio=increase,\
         crop=1080:1920,setsar=1[b2];

    [base][b1]overlay=0:0:enable='between(t,12.5,18.0)':eof_action=pass[o1];
    [o1][b2]overlay=0:0:enable='between(t,24.0,34.0)':eof_action=pass[o2];

    [o2]boxblur=18:2:enable='between(t,0,9999)'[masked];

    [4:v]scale=800:-1[png];
    [masked][png]overlay=x=100:y=1180:enable='between(t,13.0,17.5)'[withpng];

    [withpng]ass=subs.ass:fontsdir=fonts[vout];

    [0:a]loudnorm=I=-14:TP=-1.5:LRA=11,asplit=2[voice][sc];
    [3:a]volume=-18dB,afade=t=in:st=0:d=1.5,afade=t=out:st=178.5:d=1.5[bgm];
    [bgm][sc]sidechaincompress=threshold=0.05:ratio=8:attack=20:release=320[bgmduck];
    [voice][bgmduck]amix=inputs=2:duration=first:dropout_transition=0:normalize=0[aout]
  " \
  -map "[vout]" -map "[aout]" \
  -c:v h264_nvenc -preset p5 -rc vbr -cq 21 -b:v 12M -maxrate 16M -bufsize 24M \
  -pix_fmt yuv420p -r 30 -g 60 \
  -c:a aac -b:a 192k -ar 48000 -ac 2 \
  -movflags +faststart \
  export/final.mp4
```

**关键细节解释**（这些是实际会踩的坑）：

| 位置 | 细节 | 为什么 |
| --- | --- | --- |
| `fps=30` 在空镜链上 | 素材可能是 25/60fps | **不统一帧率会导致 overlay 时序漂移**，越到后面越偏。这是头号坑 |
| `setpts=PTS-STARTPTS` | trim 后必须重置时间戳 | 否则 overlay 的 `enable` 时间轴会错乱 |
| `setsar=1` | 统一像素宽高比 | 素材 SAR 不为 1 时画面会被拉变形 |
| `eof_action=pass` | 素材播完后继续透出底层 | 防止素材比区间短时画面变黑/冻结 |
| `enable='between(t,a,b)'` | 用**秒**（过滤器的 t 是秒） | 注意：这里必须是 `frame/fps` 换算出的秒，**用 Fraction 精确计算** |
| `asplit=2` + `sidechaincompress` | 用口播人声做旁链触发 BGM 闪避 | 这是"自动闪避"的标准做法，无需手工调包络 |
| `normalize=0` 在 amix | 关掉自动归一化 | FFmpeg 的 amix 默认会把音量除以输入数，导致成品音量莫名变小 |
| `loudnorm` 放人声链 | 统一到 -14 LUFS | 平台推荐响度 |
| `-g 60` | 关键帧间隔 2 秒 | 便于平台快速拖动预览 |
| 空镜素材**不加音轨** | 只用 `[1:v]` 不用 `[1:a]` | 空镜默认静音（PRD 默认 `mute: true`） |

### 7.3 比例不匹配的 5 种合成模式（`fit.mode`）

| 模式 | 滤镜 | 效果 | 适用 |
| --- | --- | --- | --- |
| `cover_crop` | `scale=...:force_original_aspect_ratio=increase,crop=1080:1920` | 填满，裁掉多余部分 | **默认**，最常用 |
| `contain_letterbox` | `scale=...:decrease,pad=1080:1920:(ow-iw)/2:(oh-ih)/2:black` | 完整显示，上下留黑边 | 横屏素材含重要信息不能裁 |
| `blur_bg` | 底层放大模糊 + 上层 contain | 上下是素材自身的模糊背景 | 观感最好的横屏适配方式 |
| `solid_bg` | 底层纯色 + 上层 contain | 品牌色底 | 需要统一视觉风格 |
| `split_screen` | 上下/左右分屏，口播与空镜并存 | 口播小窗 + 空镜 | 需要保留主播表情时 |

`blur_bg` 的滤镜写法：
```
[b]split=2[bgbg][fg];
[bgbg]scale=1080:1920:force_original_aspect_ratio=increase,crop=1080:1920,
      gblur=sigma=32,eq=brightness=-0.08[bgblur];
[fg]scale=1080:-1[fgs];
[bgblur][fgs]overlay=(W-w)/2:(H-h)/2
```

### 7.4 字幕渲染（libass + ASS）

**为什么必须用 ASS 而不是 drawtext**：描边、阴影、圆角底衬、定位、卡拉OK逐字动画，`drawtext` 都做不好或做不到，ASS 一句话搞定。

**ASS 生成器（`AssWriter`）关键实现**：

```python
# 画布 1080×1920
# ASS 坐标系原点在左上角，PlayResX/Y 设为画布尺寸
HEADER = """[Script Info]
ScriptType: v4.00+
PlayResX: {w}
PlayResY: {h}
WrapStyle: 2          ; 2 = 不自动换行，由我们控制换行（更可控）
ScaledBorderAndShadow: yes
YCbCr Matrix: TV.709

[V4+ Styles]
Format: Name,Fontname,Fontsize,PrimaryColour,SecondaryColour,OutlineColour,BackColour,Bold,Italic,Underline,StrikeOut,ScaleX,ScaleY,Spacing,Angle,BorderStyle,Outline,Shadow,Alignment,MarginL,MarginR,MarginV,Encoding
Style: Main,{font},{size},&H00FFFFFF,&H000000FF,&H00000000,&H80000000,{bold},0,0,0,100,100,{spacing},0,1,{outline},{shadow},2,{ml},{mr},{mv},1

[Events]
Format: Layer,Start,End,Style,Name,MarginL,MarginR,MarginV,Effect,Text
"""
# Alignment=2 表示底部居中；若放在中部偏上，用 Alignment=5(中上) 或 Alignment=2 + 较大 MarginV

# 时间格式：H:MM:SS.cc（百分秒，不是帧！）
def ass_time(frame, fps):
    total_cs = round(frame * 100 / fps)     # 转百分秒
    cs = total_cs % 100; s = total_cs // 100 % 60
    m = total_cs // 6000 % 60; h = total_cs // 360000
    return f"{h}:{m:02d}:{s:02d}.{cs:02d}"

# 一条普通字幕
# {\an2\pos(540,1420)}今天这个价格{\c&H00D4FF&\b1}真的很划算{\r}
# 注意：ASS 颜色是 BGR 的 &HAABBGGRR 格式！白色是 &H00FFFFFF 而非 &H00FFFFFF(巧合相同)，
#      品牌黄 #FFD400 → BGR = 00D4FF → &H0000D4FF

# 卡拉OK逐字（\k 单位是百分秒）
# {\an2\k20}今{\k18}天{\k22}这{\k20}个{\k25}价{\k20}格

# 入场动画（缩放弹出，\t 做插值）
# {\an2\fscx80\fscy80\t(0,120,\fscx100\fscy100)}文字
```

**字体处理**：
- 用 `ass=subs.ass:fontsdir=./fonts` 指定字体目录，不依赖系统字体安装；
- 生成 ASS 前**校验字体是否存在**，缺失则回退到回退链的下一个，并在 UI 告警；
- 中文字体建议内置 2–3 款开源商用字体（思源黑体/阿里巴巴普惠体/OPPO Sans），避免版权问题。

**安全区校验**（导出前）：
```python
SAFE = {"top": 0.08, "bottom": 0.20, "left": 0.05, "right": 0.15}  # 9:16 竖屏
def check_subtitle_safe(lines, canvas):
    for ln in lines:
        box = measure_text_box(ln)   # 用字体度量计算，不能估算
        if box.y + box.h > canvas.h * (1 - SAFE["bottom"]):
            warn(f"字幕「{ln.text[:10]}…」超出底部安全区")
        if box.x + box.w > canvas.w * (1 - SAFE["right"]):
            warn("字幕超出右侧安全区")
```

### 7.5 旧字幕遮挡（F5.2）

| 模式 | 实现 |
| --- | --- |
| `band`（默认） | 对 `legacy_cover.rect` 区域叠加 `boxblur`（模糊）或 `drawbox`（纯色/半透明），可选羽化：先用 `geq`/`alphaextract` 做边缘渐变，或简单地用两层不同强度的 boxblur 叠加。**推荐直接做半透明色块 + 微模糊，观感最稳** |
| `smart_ocr`（P3） | 抽帧 OCR 得到文本框 → 取时间轴上的稳定并集 → 保守外扩 → 生成逐帧变化的 `drawbox`（用 `enable` + 表达式）或预生成一张 alpha 遮罩视频 → `overlay` 上去做局部模糊 |
| `none` | 不遮挡（旧字幕样式可接受时） |

**"省事方案"的实现**：如果新字幕的位置落在旧字幕的包围盒内且字号更大，直接不遮挡即可。建议在 UI 里提供**A/B 试渲染**：渲染旧字幕位置处 3 秒的两种效果对比，让用户点选。

### 7.6 音频链

```
口播人声：
  [0:a] → (可选)afftdn降噪 → (可选)silenceremove压缩静音 → loudnorm I=-14 → asplit → [voice][sidechain_src]

BGM：
  [3:a] → (可选)aloop 无缝循环 → volume → afade in/out → [bgm]

自动闪避：
  [bgm][sidechain_src] sidechaincompress=threshold=0.05:ratio=8:attack=20:release=320 → [bgm_ducked]

混合：
  [voice][bgm_ducked] amix=inputs=2:duration=first:normalize=0 → [aout]
```

**要点**：
- `sidechaincompress` 的 `threshold` 需要按实际人声电平调，建议先在分析阶段测出人声 RMS，自动设定阈值。
- `duration=first` 保证输出时长等于口播音轨长度（覆盖式：总时长不变）。
- `normalize=0` 必须加，否则 BGM 会把整体音量拉低。
- 若口播本身有背景音乐（原片自带），"闪避"依然有效，但观感可能糊 → 提供"原片 BGM 抑制"选项（简单的 `highpass` + `lowpass` 中频保留，或 AI 人声分离，P4）。

### 7.7 渲染性能优化

| 手段 | 收益 | 实现 |
| --- | --- | --- |
| **硬件编码** | 3–8× | 启动探测：`ffmpeg -encoders \| grep nvenc` → 试跑一小段验证；不可用回落 libx264。UI 显示当前编码器 |
| **代理预览** | 体验决定性 | 540×960 低码率代理，只用于预览，不影响导出 |
| **局部重渲染** | 改动后秒级反馈 | 只重渲染 `[start-1s, end+1s]`，用 `-ss`/`-t` 精确 seek（放关键帧前再 seek，精度用 `-ss` 在 `-i` 之后） |
| **分段并行** | 2–4×（多核/多GPU） | 按空镜区间切成 N 段并行渲染，再 concat。**拼接点必须选在画面稳定的空镜中间帧**，避免接缝闪帧 |
| **只渲染变化层** | 极大 | 若只有字幕变了，复用已渲染的画面层（把画面层先渲染成中间文件，加字幕单独做一遍）→ 支持"换字幕不重渲画面" |
| **滤镜图精简** | 10–30% | 合并连续的同类型滤镜；无变化区间不切片 |
| **preview 缓存** | 交互流畅 | 已渲染的区间结果缓存，拖动时间轴时不重算 |

**预估性能**（3 分钟 1080×1920 30fps，30 个空镜，RTX 3060）：

| 阶段 | 耗时 |
| --- | --- |
| 解码 + 滤镜 + 编码（NVENC） | 60–90 秒 |
| 字幕 ASS 烧录 | 包含在上面（libass 开销小） |
| 音频处理 | 3–5 秒 |
| **合计** | **约 70–100 秒** |

libx264 纯 CPU 约 5–8 分钟（取决于 CPU）。

---

## 8. 前端技术方案

### 8.1 技术栈

| 层 | 选型 | 理由 |
| --- | --- | --- |
| 框架 | React 18 + TypeScript + Vite | 生态成熟，类型安全 |
| 状态管理 | Zustand（工程状态）+ TanStack Query（服务端数据） | 时间轴状态需要细粒度订阅，Redux 太重 |
| 时间轴 UI | **Canvas 2D 自绘**（非 DOM） | 几百个剪辑块 + 60fps 拖拽，DOM 会卡；Canvas 一次重绘 |
| 预览合成 | `<video>`（Base）+ `<canvas>`（空镜/图片）+ DOM 层（字幕）+ WebAudio（音频） | 分层合成，各司其职；字幕用 DOM 便于实时改样式 |
| 视频播放 | 原生 `<video>` + 自定义 seek 逻辑；必要时 `mpegts.js`/`hls.js` 做服务端切片流 | 本地文件用原生即可 |
| 虚拟滚动 | TanStack Virtual | 1 万条素材网格不卡 |
| 表单/校验 | zod（时间轴 schema 校验，与后端共用一份 schema） | 前后端共享 schema，避免不一致 |
| 样式 | Tailwind CSS + 深色主题 | 快速迭代 |

### 8.2 预览的帧级精确性（关键难点）

浏览器的 `<video>.currentTime` 精度受限于解码关键帧，**精确 seek 到任意帧不可靠**。

**解决策略（分层）**：

| 场景 | 方案 | 精度 |
| --- | --- | --- |
| 播放中（拖动播放头） | 直接 `currentTime = t`，接受 ±1 关键帧的偏差，画面快速跟随 | 视觉可接受 |
| 暂停后**逐帧步进** | 后端提供 `/api/frames?asset=base&frame=N&size=proxy` 返回单帧 JPEG；前端把它画进 canvas 顶替 video | **精确到帧** |
| 精确预览某区间 | 后端渲染 2–5 秒高清片段（带完整滤镜与字幕）返回 mp4，前端播放 | 与成片完全一致 |
| 字幕/图片/空镜位置调整 | 不需要 seek，直接在当前帧上叠加渲染（canvas / DOM） | 实时 |

**帧对象缓存**：逐帧步进时预取前后各 10 帧，体验流畅。

### 8.3 预览合成管线（浏览器端）

```
预览每一帧的合成顺序（与后端 FFmpeg 链严格对应）：
  1. 画 base 当前帧（video 元素 → 或精确帧 JPEG → canvas）
  2. 若当前帧落在某空镜区间内 → 画该空镜素材的对应帧（另一个 video/canvas）
     · 按 fit.mode 做变换（cover_crop/letterbox/blur_bg...）
     · 应用 transition 的透明度/位移插值
  3. 画 image_overlays（当前帧在时间范围内的）
  4. 画字幕（DOM 层，样式与 ASS 生成器共用同一份 spec 渲染逻辑）
  5. 画安全区参考线 / 旧字幕遮挡预览（编辑器辅助显示，导出时不含）
  6. 音频：WebAudio 混音（原声 + BGM，简易闪避用 GainNode 跟随人声包络）
```

> ⚠️ **一致性风险**：浏览器预览与 FFmpeg 成片必然有细微差异（滤镜实现不同）。
> **对策**：① 预览只保证"构图/时序/字幕内容"一致，画质不做承诺；② 提供"精确预览"按钮渲染真实片段；③ 导出前生成"抽帧对比"（对 5 个关键帧同时输出预览图和成片图，供人眼确认）。

### 8.4 关键交互实现要点

| 交互 | 实现 |
| --- | --- |
| 打点 | 播放中按 `I`/`O` → 取 `Math.round(video.currentTime * fps)` 作为帧号 |
| 拖拽区间 | Canvas 命中检测（区间矩形）→ 拖动时吸附到：其他区间边界、镜头切分点、整秒、播放头（阈值 6px） |
| 帧号显示 | `HH:MM:SS:FF`，用 Fraction 计算，不用浮点累加 |
| 撤销重做 | **命令模式**：每个操作是一个 Command（`AddBroll`/`MoveBroll`/`ChangeSubtitleStyle`…），存 undo/redo 双栈；复杂操作合并为一个 Command |
| 自动保存 | 每 30 秒或每 20 个操作序列化时间轴 → 后端；断网/崩溃后恢复 |
| 长任务进度 | WebSocket 推送 `{job_id, progress, stage, eta}`；UI 显示在底部任务条，可折叠继续干活 |
| 批量审核 | 方案卡片流支持纯键盘：`J/K` 上下、`Enter` 通过、`R` 换一个、`X` 否决、`U` 撤销上一步 |

---

## 9. 后端 API 设计

### 9.1 主要接口

```
# 工程
POST   /api/projects                       创建工程（上传 base + 文案）
GET    /api/projects                       列表
GET    /api/projects/{id}                  详情（含时间轴）
PATCH  /api/projects/{id}/timeline         保存时间轴（整体替换，带乐观锁 version）
POST   /api/projects/{id}/versions         创建版本快照
GET    /api/projects/{id}/versions         版本列表
POST   /api/projects/{id}/versions/{v}/restore   回滚

# 分析（都是异步任务，返回 job_id）
POST   /api/projects/{id}/analyze/probe        ffprobe + VFR 检测 + 代理生成
POST   /api/projects/{id}/analyze/asr          ASR 转写
POST   /api/projects/{id}/analyze/align        文案强制对齐
POST   /api/projects/{id}/analyze/detect       空镜区间自动检测
POST   /api/projects/{id}/analyze/semantic     文案语义分类
POST   /api/projects/{id}/plan/brolls          生成空镜方案（检索 + 排序 + Top3）

# 素材库
POST   /api/libraries                      创建库
GET    /api/libraries/{id}/categories      分类树
POST   /api/categories                     增删改分类
POST   /api/assets/upload                  批量上传（multipart，返回 asset_id 列表）
POST   /api/assets/scan                    扫描目录批量入库
GET    /api/assets                         检索（分类/标签/时长/关键词/分页）
PATCH  /api/assets/{id}                    修改标注
POST   /api/assets/batch-tag               批量标注
GET    /api/assets/{id}/stream             视频流（支持 Range，预览用）
GET    /api/assets/{id}/thumb              缩略图
POST   /api/assets/search/semantic         语义搜索（CLIP，P3）
DELETE /api/assets/{id}                    删除（进回收站）

# 帧与预览
GET    /api/projects/{id}/frame?frame=N&quality=proxy    精确抽帧
POST   /api/projects/{id}/preview-segment                渲染 2-5 秒精确预览片段
GET    /api/projects/{id}/proxy                          代理视频流

# 样式模板
GET    /api/substyles                      样式模板列表
POST   /api/substyles                      保存模板
POST   /api/substyles/{id}/set-default     设为默认

# 渲染与任务
POST   /api/projects/{id}/render           提交渲染（返回 job_id）
POST   /api/projects/{id}/render/batch     批量渲染（多版本）
GET    /api/jobs                           任务列表
GET    /api/jobs/{id}                      任务详情（进度/日志/错误）
POST   /api/jobs/{id}/cancel               取消任务
WS     /ws/jobs                            任务进度推送

# 系统
GET    /api/system/capabilities            硬件能力（GPU/编码器/模型是否可用）
GET    /api/system/fonts                   系统字体列表
POST   /api/system/fonts/upload            上传自定义字体
GET    /api/system/config                  配置读取
```

### 9.2 关键接口约定

**时间轴保存（并发安全）**
```http
PATCH /api/projects/{id}/timeline
{ "version": 12, "timeline": { ... } }
→ 200 { "version": 13 }
→ 409 { "error": "版本冲突", "server_version": 14 }   # 前端提示"已被其他窗口修改"
```

**渲染任务提交**
```http
POST /api/projects/{id}/render
{ "output": {...}, "segments": null }    # segments 非空则只渲染指定区间
→ 202 { "job_id": "job_abc", "eta_seconds": 85, "encoder": "h264_nvenc" }
```

**任务进度推送（WebSocket）**
```json
{ "job_id": "job_abc", "kind": "render", "status": "running",
  "progress": 0.42, "stage": "正在合成第 12/30 个空镜", "eta_seconds": 48 }
```

---

## 10. 依赖与环境

### 10.1 外部二进制

| 依赖 | 版本 | 用途 | 安装 |
| --- | --- | --- | --- |
| **ffmpeg / ffprobe** | 6.x 或 7.x（**必须带 libass**） | 全部媒体处理 | `winget install Gyan.FFmpeg` 或下载 full build |
| Python | 3.11+ | 后端 | — |
| Node.js | 20+ | 前端构建 | — |

> ⚠️ **FFmpeg 必须包含 `--enable-libass`**。Windows 上推荐用 `gyan.dev` 的 full build 或 `BtbN` 的 builds。启动时自检：`ffmpeg -filters | findstr ass`，缺失则明确报错而不是静默出问题。

### 10.2 Python 依赖（分层，按需安装）

```
# 基础（必需，纯 CPU 可跑）
fastapi uvicorn[standard] pydantic sqlalchemy watchdog
python-multipart pillow numpy opencv-python-headless

# 分析（M3 需要）
faster-whisper            # ASR + 时间戳
scenedetect               # 镜头切分
mediapipe                 # 人脸/姿态（CPU 可跑，轻量）
onnxruntime               # 或 onnxruntime-gpu

# 智能（可选）
openai                    # 或任何 OpenAI 兼容 API（DeepSeek/Qwen）
sentence-transformers     # 或 open_clip_torch + faiss-cpu  语义检索

# 质量评估（可选）
imagehash                 # 感知哈希去重
paddleocr                 # 旧字幕 OCR 遮挡（P3）
```

**依赖隔离策略**：把"重依赖"（faster-whisper、torch）做成**可选安装组**。一期 MVP 不需要 ASR 也能跑（用户有文案 + 手工打点），降低首次上手门槛。

### 10.3 硬件要求

| 项 | 最低 | 推荐 |
| --- | --- | --- |
| CPU | 6 核 | 12 核+ |
| 内存 | 16GB | 32GB |
| GPU | 无（libx264 慢但能跑） | NVIDIA RTX 3060 12G+（NVENC + 模型推理） |
| 磁盘 | 100GB 可用 | 1TB SSD（素材库很吃空间） |

---

## 11. 测试策略

| 层级 | 内容 | 工具 |
| --- | --- | --- |
| **单元测试** | 帧号换算（含 29.97）、区间校验、ASS 时间格式、滤镜图生成、排序打分 | pytest |
| **黄金用例测试** | 用固定的输入素材 + 手工写好的时间轴 → 渲染 → 与"黄金成片"比对（抽帧比 PSNR/SSIM，帧号必须严格对应） | pytest + ffmpeg |
| **属性测试** | 随机生成 1000 个时间轴（随机区间），断言：不重叠、不变时长、渲染不报错 | hypothesis |
| **ASR/对齐评测** | 20 条人工标注样本，算句边界误差分布 | 自建评测脚本 |
| **检测评测** | 30 条视频人工标注空镜区间，算召回率/误报率；**每次改算法都要跑，防止回退** | 自建评测脚本 |
| **回归集** | 建立"问题视频库"（VFR 的、HDR 的、竖屏+横屏混的、超长素材、无音轨的、含 BGM 的），每次发布必跑 | 脚本 |
| **性能基准** | 记录渲染耗时基线，超过 20% 退化则告警 | 脚本 |

**必须建立的回归样本（踩坑预防）**：
1. iPhone 直出 VFR 视频
2. 源视频无音轨
3. 空镜素材无音轨
4. 空镜素材比区间短 50%
5. 空镜素材是横屏（要被裁）
6. 空镜区间首尾相接（0 帧间隔）
7. 空镜区间覆盖全片
8. 时间轴为空（不插任何空镜）→ 应等价于只加字幕+BGM
9. 文案为空（只有 ASR） 
10. 中文标点与 emoji 混排字幕

---

## 12. 部署与打包

### 12.1 一期（本地）

**目标**：双击一个 `.exe` 就能用，不要求用户装 Python/Node/FFmpeg。

| 方案 | 说明 | 推荐 |
| --- | --- | --- |
| **PyInstaller + 内嵌前端 + 打包 FFmpeg** | 后端打包成单文件 exe，前端静态文件内嵌，FFmpeg 二进制随包分发 | ✅ 一期首选 |
| Electron/Tauri 壳 + 上述后端 | 有原生窗口与文件对话框，体验更像桌面软件 | ✅ 备选（Tauri 体积小） |
| Docker | 便于开发，Windows 用户体验差 | 开发环境用 |

**打包必须注意**：
- FFmpeg 用 **LGPL 构建** 或确认 GPL 合规性（商用分发需注意 `libx264` 是 GPL）；
- 模型文件（whisper、yolo）体积大 → 首次运行时按需下载，不要塞进安装包；
- 路径全部用相对/可配置，不要把绝对路径写进工程文件。

### 12.2 二期（云端）

```
docker-compose（单机版，适合 5-10 人团队）
  ├─ api            (FastAPI, 2 副本)
  ├─ worker-cpu     (分析任务)
  ├─ worker-gpu     (渲染任务, nvidia runtime)
  ├─ redis          (队列 + 缓存)
  ├─ postgres       (元数据)
  └─ minio          (对象存储, S3 兼容)

K8s（更大规模）
  ├─ HPA 按队列长度自动扩缩 worker
  ├─ 渲染 Worker 绑定 GPU 节点池
  └─ 素材走对象存储 + CDN
```

**多租户与权限（二期）**：
| 角色 | 权限 |
| --- | --- |
| 管理员 | 全部 + 用户管理 + 配额 |
| 剪辑师 | 自己的工程 + 可读团队素材库 |
| 素材运营 | 素材库 CRUD + 标注 |
| 审核者 | 只读 + 批注 + 批准 |

**配额与限流**：每用户并发渲染数、每日渲染时长、存储配额；排队优先级按角色。

---

## 13. 实施顺序（避免返工的关键顺序）

**必须按这个顺序做，因为每一步都依赖前一步的正确性：**

```
1. 时间轴 Schema + 帧换算工具 + 校验器        ← 地基，必须先做且做对
        ▼
2. FFmpeg GraphBuilder（先只支持 cover_crop）  ← 核心能力，用命令行验证
        ▼
3. 端到端最小渲染管线（时间轴 JSON → mp4）      ← 打通，此时可以用手写 JSON 出片
        ▼
4. 前端时间轴编辑器 + 代理预览                 ← 人工可控
        ▼
5. 字幕 ASS 生成 + 样式面板                    ← 立刻可用的价值
        ▼
6. 音频链（BGM + 自动闪避）                    ← 立刻可用的价值
        ▼
   ── 到这里 M1 完成，剪辑师可以真的用它干活 ──
        ▼
7. 素材库（入库/去重/检索）                    ← 支撑智能配镜的前提
        ▼
8. ASR + 强制对齐                              ← 语义与字幕的基础
        ▼
9. 自动检测区间 + 前端建议审核                  ← 核心卖点
        ▼
10. 语义分类 + 检索排序 + 方案卡片流            ← 核心卖点
        ▼
11. 图片/贴图 + 样式模板 + 局部重渲染           ← 体验完善
        ▼
   ── 到这里 M3 完成，形成完整闭环 ──
```

> **反直觉但重要**：**不要先做 AI**。先把"手写时间轴 → 渲染出正确成片"这条管线做对做稳，否则 AI 给出的结果你连验证都验证不了。很多此类项目失败的原因就是先做 AI 后做地基，最后发现 AI 输出接不进渲染管线。

---

## 14. 已知技术风险与缓解

| 风险 | 技术本质 | 缓解 |
| --- | --- | --- |
| 音画不同步 | VFR 或浮点秒累加 | CFR 强制转换 + Fraction 帧换算 + 黄金用例测试 |
| 空镜时序漂移 | 素材帧率≠输出帧率 | **每个空镜链强制 `fps=输出fps`**（已在 7.2 体现） |
| filter graph 过长难调 | 30+ overlay 链 | 支持导出 graph.txt、单区间渲染调试、分段渲染 |
| 浏览器预览与成片不一致 | 两套渲染实现 | 预览只承诺构图/时序/字幕；提供精确预览与抽帧对比 |
| amix 音量异常 | FFmpeg 默认 normalize | 显式 `normalize=0` + loudnorm 统一响度 |
| 字幕烧录字体缺失 | 系统无该字体 | 内置字体 + fontsdir + 缺字回退 + 导出前校验 |
| ASS 颜色搞错 | ASS 是 `&HAABBGGRR`（BGR！） | 封装 `rgb_to_ass_hex()` 单一入口 + 单元测试（红色 `#FF0000` → `&H000000FF`） |
| 检测误报导致剪辑师不信任 | 算法本质限制 | 定位为建议 + 置信度可视化 + 一键回滚 + 收集反馈数据 |
| 素材移动导致工程打不开 | 相对路径 + 硬链接 | 相对路径 + 哈希校验 + 重新链接引导 UI |
| 长任务期间程序崩溃 | 无断点恢复 | 任务状态持久化 + 中间产物落盘 + 重启续跑 |
| 素材库占用磁盘爆炸 | 代理 + 缩略图 + 成片 | 代理分辨率/码率可配；中间产物定期清理；磁盘用量监控 |

---

## 15. 附录

### 15.1 常用 ffmpeg 命令速查（开发调试用）

```bash
# 探测
ffprobe -v error -show_format -show_streams -of json in.mp4

# VFR 检测（间隔是否均匀）
ffprobe -v error -select_streams v -show_entries frame=pkt_pts_time -of csv in.mp4

# 转 CFR
ffmpeg -i in.mp4 -vsync cfr -r 30 -c:v libx264 -crf 16 -c:a copy out.mp4

# 生成代理
ffmpeg -i in.mp4 -vf scale=540:-2 -c:v libx264 -crf 28 -preset veryfast -an proxy.mp4

# 抽帧
ffmpeg -i in.mp4 -vf fps=5,scale=320:-2 thumbs/%06d.jpg

# 精确抽单帧（放在 -i 之后保证精确）
ffmpeg -i in.mp4 -vf "select='eq(n\,375)'" -vframes 1 -f image2 frame_375.jpg

# 提取音频（ASR 用，16k 单声道 wav 最合适）
ffmpeg -i in.mp4 -vn -ac 1 -ar 16000 -c:a pcm_s16le audio.wav

# 检测 NVENC 可用性
ffmpeg -hide_banner -encoders | findstr nvenc

# 验证 libass 可用
ffmpeg -hide_banner -filters | findstr ass
```

### 15.2 时间码换算示例（30fps）

| 帧号 | 秒 | 时间码 |
| --- | --- | --- |
| 0 | 0.000 | 00:00:00:00 |
| 375 | 12.500 | 00:00:12:15 |
| 540 | 18.000 | 00:00:18:00 |
| 5400 | 180.000 | 00:03:00:00 |

### 15.3 相关文档
- `docs/PRD.md` — 产品需求
- `docs/TASKS.md` — 任务拆解与排期
