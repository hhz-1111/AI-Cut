# 口播自动剪辑 + 对话式改片：调研与落地方案

> 日期：2026-10-24
> 调研对象：openfilm（本地克隆 0.2.1 / commit 7192264）、agent-motion（GitHub）
> 顺带核实：erduo-broll-loop-engineering、auto-editor、FunASR
> 只回答「能不能做、借什么、怎么排」，本文**没有改任何代码**。

---

## 0. 先说结论

| 问题 | 结论 |
| --- | --- |
| 能不能加「自动剪老师口播 + 字幕 + 空镜」？ | **能**。但它不是现在模式 A 的补丁，而是补上一直没做的**模式 B（纯口播加镜）+ 粗剪**。现有时间轴、渲染、字幕、素材库、配镜能复用大半，真正缺两块：**带词级时间戳的转写**和**剪辑决策（cut list）**。 |
| openfilm 能借什么？ | **借规则和提示词，不借渲染**。MIT 可商用；字幕断句算法、口播剪辑的验收标准、ops/历史的设计都能用。它是 Node + Chromium 一套运行时，搬进来等于给 Cut 再养一套渲染器。 |
| agent-motion 能借什么？ | **代码不能碰**。它是「口播动效包装」，明确保留原时序、不做粗剪、不做空镜替换；许可证是**非商用**（Motion Craft Community License 1.0），商用要书面授权，改名/翻译也甩不掉。只能借工作流和验收思路。 |
| 对话式改片能不能做？ | **能，而且 Cut 的结构比 openfilm 更适合做「可控版」**。时间轴 JSON + 版本快照 + 乐观锁 + 窄接口都在；缺的是一层「自然语言 → 结构化编辑指令」和聊天入口。**不要让模型直接改 JSON 或写代码**。 |
| 只能本地部署是不是硬伤？ | **不是**。openfilm 和 agent-motion 也都是本地跑。Cut 现在确实只能本地（本地文件、本地 FFmpeg、单进程），但这不挡新能力；要云化是另一个工程，缺存储抽象、任务队列、鉴权、多人隔离。 |

一句话：**这两个仓库都不是「自动剪口播」的现成轮子。openfilm 给的是方法和格式，agent-motion 给的是设计思路（且不能商用）。真正的轮子是 ASR（FunASR/剪映 SRT）和静音检测（FFmpeg 自带），Cut 自己缺的那块是「粗剪决策 + 模式 B 编排」，量不大。**

---

## 1. OpenFilm 到底是什么

**一句话**：让编程 agent 把片子写成网页 `film.html`，本地 Studio 里人和 agent 一起改，浏览器逐帧渲染成 MP4。MIT。

| 项 | 事实 | 证据 |
| --- | --- | --- |
| 数据模型 | **不是 JSON**，`film.html` 本身就是剪辑：`<section>` 是轨道，`<video>/<iframe>/<img>/<audio>` 是片段，`#t=in,out` 裁源片 | `workspace/agent/openfilm/packages/openfilm/SPEC.md` |
| 对话式改片 | 桌面版聊天 + 编码 agent **直接改文件**；没有 MCP；没有逐步确认，靠编辑器 undo + git 历史 | `apps/desktop/src/agent-prompt.md`、`studio/server/history.mjs` |
| 口播粗剪 | **没有**。全仓没有静音检测/去口误/自动按语义切段的代码 | `skills/long-to-short/SKILL.md`、`presenter-pip/SKILL.md` 只有提示词 |
| 字幕 | **很强**。词级 ASR → VTT → 断句 cue → 样式/预览/导出共用一份 spec | `studio/server/subtitle-segments.mjs`、`captions.mjs`、`film-subtitle.mjs` |
| 空镜/B-roll | **没有检索和匹配**。只有图片/视频搜索与生成，agent 自己挑、自己摆 | `studio/server/get.mjs`、`providers/pexels.mjs` |
| 渲染 | Node + Playwright/Chromium 逐帧截图 → FFmpeg；一次渲染最多 4 个浏览器，一个约 1.5GB | `src/render.mjs` |
| 许可 | 代码 MIT；**名字和 Logo 是商标，不在 MIT 里** | `LICENSE`、`TRADEMARK.md` |

### 值得借（都能落到 Cut）

1. **口播剪辑的验收标准**（`long-to-short` / `presenter-pip`）：
   切点必须落在停顿里、语义要完整、每条独立成立、口误只在用户要求时删、每个词可核对。
   这几条直接就是 Cut 粗剪的提示词和人工审核清单。
2. **字幕断句/时间规则**（`subtitle-segments.mjs`）：
   每行 16 个全角格、停顿 ≥500ms 硬断、最短 700ms / 最长 7000ms、间隔 <150ms 闭合防闪、
   中文行尾去 `，。、；：` 保留 `？！…`、cue 从台词派生（part/from/to + 词级 marks）。
   Cut 已经借过一轮（见 [`OPENFILM_SUBTITLE_BORROW.md`](OPENFILM_SUBTITLE_BORROW.md)），这次补的是**词级时间**和**口播长句的阅读节奏**。
3. **词级 ASR 的接入方式**（`providers/*.mjs`）：
   OpenAI/Groq/豆包/ElevenLabs 的 `words` 字段怎么解析、怎么写成带词级标签的 VTT。
   注意：**它自己没有本地 ASR，全走云 API**。
4. **ops + 历史的设计**（`studio/server/ops.mjs`、`history.mjs`）：
   编辑操作是纯函数 `applyOps(value, ops)`，UI 和服务端共用同一套；撤销是文件快照/版本，不是命令重放。
   这正是 Cut 做对话式改片该抄的结构。
5. **agent 的「先看画面再交付」**（`openfilm look`）：
   不靠"渲染成功"当验收，靠抽帧看真实画面。Cut 的黄金用例思路一致，可以补一条"对话改完必须预览"。

### 不要借

- **Chromium/film.html 渲染链**：和 FFmpeg/ASS 完全重复，更慢更重，还要多背 100MB 浏览器和 Node 运行时。
- **Studio 的 React 时间线和属性面板**（数万行）、Electron/ACP 桌面壳：Cut 有自己的编辑 UI，搬过来等于换产品。
- **它的默认 `contain` 留边**：AGENTS 已定案模式 A 强制 `cover_crop`，别把它的默认值抄过来。

---

## 2. agent-motion 到底是什么（限制已核实）

**一句话**：`口播原片 + 完整 SRT + 要求 → Three.js 动效片`。它把口播**包装**成设计感画面，**保留原语音顺序和时间**，不做粗剪、不做 ASR、不做真实空镜素材替换。

| 项 | 事实 |
| --- | --- |
| 形态 | Agent Skill 工作区（`AGENTS.md` + 两个 Skill + Node 脚本 + 本地预览服务器），不是 app、没有 API/SDK |
| 技术栈 | Node 22 + Three.js + Playwright/Chromium + Python（人物抠像）+ FFmpeg，**只能本地** |
| 字幕 | 不做生成，**要求你提供完整 SRT**；字幕在它那是排版元素，不是字幕轨 |
| 空镜 | 不是素材替换路线，靠程序化造画面 + 可选生图 |
| 动效 | 连续动作编排、空间/相机层次、排版动画；渲染是 Chromium 逐帧截图 → H.264 |

### 限制核实结果：**是许可证限制，不是访问限制**

仓库公开、269 个文件可读、无 release。许可证是自写的 **Motion Craft Community License 1.0**（基于 Apache-2.0 加非商用条款，GitHub 识别为 `Other / NOASSERTION`）：

> §10(a) 所有授权以 **Noncommercial Use** 为条件，**本公开许可不授予任何商业权限**。
> §10(b) 商业使用包括付费客户制作、商业广告/推广、**付费软件或内容产品**、**商业托管服务**。
> §10(d) **改名、翻译、重新打包、修改都不能去掉这个条件**。
> §10(e) 你产出的成片归你，但**商用这个工具本身仍要授权**。

会员（¥199）也不等于商用授权；demo 素材/肖像/声音另有第三方权利。**结论：Cut 如果要对外卖或接付费客户，不能把它的代码/Skill 文件集成进来；纯自用、非商业研究可以读、可以改。**

### 值得借（只有思路）

- **五阶段工作流**：先分析完整字幕 → 素材/人物层 → 排版与空间 → 连续动效 → 混音/验收。
- **人物分层**：口播做人物抠像层，背景替换/小窗才自然；Cut 以后要做「老师小窗 + 空镜铺满」会用到。
- **分页读取 + 强制读完再动手**：`read-stage.mjs` 每页 ≤2200 字、带 `NEXT_READ`，防止模型读半页就开干。接 LLM 时可以直接照抄这个机制。
- **先做最难段再扩展**：先做开场 + 最难关系段，确认后再铺整片；禁止整片统一淡入/滑入。
- **确定性帧契约**：同一 `t` 必须画出同一帧。Cut 已经是帧号 + `Fraction`，可以当渲染回归的断言。

### 不要借

- ❌ 代码/Skill 文件（非商用许可，商用必须书面授权）。
- ❌ 它的 Three.js 渲染链（和 Cut 的 FFmpeg 路线重复，且它不做真实素材）。
- ❌ 它的「无逐步审批」流程。Cut 的对话式改片必须「改前 diff、改后可回滚」。

### 顺带发现：作者另一个 MIT 仓库更对口，但不能直接用

[`erduo1998-cell/erduo-broll-loop-engineering`](https://github.com/erduo1998-cell/erduo-broll-loop-engineering)：
MIT、SRT 驱动 B-roll、Director/Creator/Reviewer 三角色、152 张 Shotcraft 镜头卡、HyperFrames/Remotion 双后端。

- **能借思路**：按语义分镜（不按一句字幕配一个镜头）、独立导演定方向、新上下文分段创作、独立 Reviewer 看真实画面。
- **不能直接用**：macOS 验证、Windows unverified、Node/HyperFrames 一套重环境，和 Cut 的 Python/FFmpeg 路线不兼容。
- 如果只是想找「配空镜的验收标准/镜头类型」，它比 agent-motion 更值得读。

---

## 3. Cut 现在有什么、缺什么

### 3.1 能直接复用的

| 能力 | 现状 | 对模式 B 的价值 |
| --- | --- | --- |
| 时间轴内核 | `apps/server/domain/timeline/models.py`：帧号 int、`Fraction`、半开区间、校验 | 直接用 |
| 渲染 | 空镜 cover_crop、字幕烧录、原声/BGM/闪避、NVENC | 直接用（粗剪后当成新源片） |
| 字幕 | ASS 生成、样式 spec、断句重排、SRT 导入导出、MiMo 校对 | 大部分直接用；模式 B 要整轨字幕，新入口 |
| 素材库/配镜 | 项目/分类、画像、预筛、选素材、铺满、跨片去重 | 组件复用；模式 B 要换「排位置」逻辑 |
| 文案理解 | `domain/video/copy_reading.py`：说谁/说什么/推荐分类 | 可直接用来判断哪句该配哪类空镜 |
| 任务/历史 | match/detect 的 job + 进度；时间轴历史快照 + 乐观锁 | 渲染异步化、对话改片的 undo 都能用 |
| 测试 | 黄金用例、架构守卫、1000+ 用例 | 新功能照着补 |

### 3.2 真正缺的四块

| 缺口 | 为什么是硬缺口 | 现在在哪 |
| --- | --- | --- |
| **带词级时间戳的转写** | 没有词级时间，就不知道每个字什么时候说，停顿/口误/重复都无从下手 | `infra/asr/mimo.py` 明确「只回文字、没有时间戳」；`infra/video/script_reader.py` 靠读**画面烧进去的字幕**，纯口播没有 |
| **粗剪决策（cut list）** | 要决定删哪几段、保留哪几段，还要保证语义完整、切在停顿 | 完全没有 |
| **模式 B 的入口和编排** | 现有入口假设源片已有旧空镜/烧字幕；纯口播没有旧字幕，不能套模式 A 的字幕逻辑 | 项目没有 mode 选择，`Timeline.mode` 字段存了但代码没分支 |
| **异步渲染** | 30~60 分钟口播同步渲染会卡死页面；现有 `/render` 是同步请求 | 只有 match/detect 是后台任务 |

### 3.3 两个必须先说清的架构冲突

**冲突 1：粗剪会改变总时长，现在的 base 只支持「一段连续源片」。**

`plan_from_timeline._base_spec()` 只取 `in_frame` / `out_frame`，渲染图里 base 是**一个输入、一段连续画面**（`apps/server/domain/render/plan_from_timeline.py:164`）。
粗剪要把源片切成若干保留段再拼接，这和「总时长不变」的现有假设不兼容。

**冲突 2：模式 B 没有「旧烧字幕」，不能套 `apply_subtitles` / `broll-intervals` 的字幕逻辑。**

现在的逻辑是「只给被空镜盖住的段补新字幕，没被盖的地方原片字幕还在」（`domain/video/subtitle_plan.py:49`、`api/apply_subtitles.py:21`）。
纯口播原片根本没有烧字幕，整条时间轴都要新字幕；如果直接调 `broll-intervals`，落在空镜区间外的字幕行会被 `keep` 逻辑丢掉。

> 这两条不是"实现细节"，是**模式 B 必须先定的边界**。建议一期用「先出粗剪源片，再当新源片走现有管线」绕开冲突 1；字幕走独立入口，绕开冲突 2。

---

## 4. 推荐路线：三期，先把「粗剪闭环」做出来

### 一期：停顿粗剪 + 整轨字幕 + 复用空镜（建议先做，约 1~2 周）

**输入**：老师原始口播（无字幕）+ 剪映识别后导出的 SRT（或老师给的文案）。

**为什么先要 SRT**：这是零新依赖的路径。剪映本来就能识别字幕并导出 SRT，Cut 也已经有 SRT 导入；比一上来装本地 ASR 模型稳。全自动转写放二期。

**步骤**：

1. **静音检测**：用 FFmpeg 自带的 `silencedetect`（已装，零新依赖），得到停顿区间。
2. **规则粗剪**：去掉超过阈值（建议 0.8~1.2 秒）的停顿，前后各留 100~200ms；可选去掉语气词/重复句（用 SRT 的句子时间和文本）。
3. **cut list 预览**：时间码 + 原因（"停顿 1.4 秒" / "重复句"）+ 可勾选/恢复。复用现有手动精修页的时间条和区间块。
4. **出粗剪源片**：新增一个小模块，用 `trim` + `concat` 把保留段拼起来；统一 CFR、保留原音轨、同 fps、NVENC 重编码。产出物当成**新源片**。
5. **整轨字幕**：SRT → 时间轴 `subtitles.lines`（独立入口，不走 `apply_subtitles`），复用现有断句/样式/ASS。
6. **空镜**：按文案句/段判断"这句该配哪类画面"（复用 `copy_reading` + 素材库 + 预筛 + 选素材），写到时间轴；渲染复用现成的 `cover_crop` 整段替换。
7. **出片**：短片先同步；长片接现有 job 框架做异步 + 进度。

**验收（可复现）**：

- 一条 10 分钟口播 → 停顿删干净、句子不截断、字幕和声音对得上、空镜边界不越界；
- 粗剪前后时长差 = 删掉的停顿总和（逐段核对）；
- 抽 5 个切点看前后各 3 帧，确认没有切在字中间；
- 出片后字幕位置/层序仍过现有黄金用例。

### 二期：语义粗剪 + 全自动转写（约 2~3 周）

- **本地词级 ASR**：FunASR（MIT，中文、带时间戳/标点/VAD）或 faster-whisper。**要加依赖，先问用户**。包装成 `AsrProvider`，和 MiMo 并存。
- **口误/重复/跑题**：规则优先（重复句相似度、语气词表、句子不完整），LLM 只给建议；**保留原顺序，人工确认后再删**。
- **专有名词词表**：老师的人名/体式/术语，ASR 必错；复用 SRT 校对和词表机制。
- **异步渲染 + 取消/进度**；可选代理预览。
- **老师小窗（PiP）**：需要新渲染链（人物层 + 空镜铺满 + 小窗），不是一期范围。

### 三期：对话式改片（约 2~4 周）

见第 5 节。先做只读问答，再做空镜/字幕修改，最后才做"改刀口"。

---

## 5. 对话式改片怎么落地

### 5.1 为什么 Cut 适合做「可控版」

openfilm 的做法是 agent 直接改 `film.html`，自由但不可控；agent-motion 是 agent 直接写 Three.js 工程。
Cut 不一样：**时间轴 JSON 是唯一真相源**，已经有版本快照（`workspace/history/`）、乐观锁、历史恢复、窄接口。
这正好适合「模型只输出结构化指令，服务端校验后落盘」的模式。

### 5.2 分层

```
聊天面板（前端）
  → 意图解析（规则优先，LLM 兜底；输出 ops，不输出整份时间轴）
  → 编辑服务（schema 校验 + dry-run + diff）
  → 时间轴仓库（版本 + 历史快照）
  → 可选预览渲染（低清/抽帧）
```

### 5.3 操作白名单（宁窄勿宽）

| op | 参数 | 说明 | 现有可复用 |
| --- | --- | --- | --- |
| `timeline.read` | 工程/区间 | 只读问答、解释为什么选这段 | Timeline.from_dict |
| `broll.add` | start/end/素材/分类 | 加一段空镜 | `broll-intervals` |
| `broll.remove` / `move` | id / 新边界 | 删/挪空镜 | 区间编辑纯函数 |
| `broll.swap_material` | id / 新素材 | 换素材 | 素材校验 + 去重 |
| `subtitle.set_text` / `retime` / `style` | id / 值 | 改字幕 | PATCH timeline / 字幕接口 |
| `cut.add` / `remove` | 源片区间 | 改粗剪保留段（二期） | 新 cut list |
| `render.preview` / `render.final` | 工程 | 预览/出片 | 现有 render |
| `history.restore` | version | 回滚 | 现有历史接口 |

**禁止**：整份 timeline 覆盖、直接改工程文件、任意代码执行、删除未锁定的全部内容。

### 5.4 一次对话的完整流程

1. 用户说：「第 2 段空镜换咖啡那条，字幕再大一点」。
2. 解析成 ops：`broll.swap_material(br_2, ast_coffee_03)` + `subtitle.set_style(size=+10%)`。
3. 服务端 **dry-run**：校验素材存在、同项目、不循环超限、字幕不越界；算出 diff。
4. 前端显示：「将改 2 处：第 2 段空镜 A→B；全局字幕 72→79px」。用户点「应用」。
5. 事务写时间轴（一次版本 + 历史快照），可选低清预览。
6. 不满意：一键回滚到上一个版本（已有历史恢复）。

**只读问答**（"为什么第 3 段配这个？"）不需要确认，直接回答；这也是最安全的起步功能。

### 5.5 防幻觉的硬规则

- 模型**只输出 ops**，不输出整份 JSON；ops 有 schema、有范围、有引用校验。
- 批量删除、单次改动超过 30% 时长、删掉唯一一条字幕 → 必须二次确认。
- `locked` 字段一律不碰；手动改过的字幕默认不覆盖。
- 解析失败/校验失败 → 返回"哪一段、哪个字段、为什么"，让人话可读，不静默重试。
- 每次应用都记「谁改的、改前/改后」，为以后审计留痕。

### 5.6 和两个参考仓库的差别

| | openfilm | agent-motion | Cut 建议 |
| --- | --- | --- | --- |
| 模型改什么 | 直接改 film.html | 直接写 Three.js 代码 | 只输出 ops |
| 可回滚 | undo + git 历史 | 无强制审批 | 版本快照 + diff 确认 |
| 适合谁 | 创意型、开放结尾 | 设计型口播包装 | 固定模板的口播/课程片 |

---

## 6. 部署：本地不是问题，云化是另一个项目

**现状**：FastAPI 本地起服务，前端由后端伺服；工程/素材/成片都在本地目录；单进程、单工作线程、无鉴权。
技术上可以绑 `0.0.0.0` 让局域网访问，但没有多人隔离，不适合直接给团队用。

**两个参考项目也都是本地**：openfilm 的 Studio 是本地 Node 服务 + 本地 Chromium；agent-motion 是本地 Node/Python/Chromium/FFmpeg。
所以「只能本地安装」不是 Cut 的短板，这类工具目前都这样。

**要云化，至少补四样**（都不在今天范围）：

1. 存储适配器：工程/素材/成片从本地路径改成对象存储（现有 `AssetResolver` / `ProjectRepository` 接口可以接）；
2. 任务队列：渲染/转写从进程内线程改成持久队列 + worker + 进度/取消；
3. 鉴权与隔离：账号、项目权限、素材库隔离；
4. 渲染 worker：GPU 机器 + 任务分发，或接受云端 CPU 慢渲染。

**对话式改片的隐私边界**：本地跑，聊天只把"时间轴摘要 + 相关字幕/段落"发给模型，不传原片；如果要传画面做理解，要单独说明。现有 MiMo key 已经在用，但**不能写进任何文件**（沿用 HANDOFF 的约定）。

---

## 7. 风险清单

| 风险 | 后果 | 怎么防 |
| --- | --- | --- |
| 语义删错 | 把"不""如果""某些情况"删掉，意思反了 | 保留原顺序；切点只在停顿；人工确认；禁止跨段拼接成新句子 |
| ASR 术语错 | 人名/体式/品牌名全错 | 词表 + SRT 校对 + 关键句人工过一遍 |
| 时间漂移 | 音画不同步、越到后面越偏 | 帧号 int + `Fraction`；粗剪后用 `setpts/asetpts` 统一时基；CFR 检查；黄金用例抽帧验 |
| 字幕丢行 | 模式 B 套了模式 A 的 `keep` 逻辑 | 模式 B 走独立字幕入口；加一条"整轨字幕不被 broll 改动清空"的测试 |
| 空镜盖太久 | 老师消失太长、像换了个片子 | 覆盖比例上限（已有 `covered_ratio` 思路）+ 按句控制 2~6 秒 |
| LLM 幻觉 | 改错段、改不存在的 id | ops 白名单 + schema + dry-run + diff 确认 + 回滚 |
| 两套运行时 | 装 Node/Chromium、两套真相源 | 不嵌 openfilm；只借算法/提示词 |
| 许可 | 商用踩 agent-motion 非商用条款 | 代码不碰；要商用走书面授权或换 MIT 方案 |
| FFmpeg GPL | 对外分发产品有传染性 | 已有约定：本地自用没事，分发前单独评估 |

---

## 8. 需要你拍板的 6 件事

1. **自用还是商用？** 决定 agent-motion 能不能碰（非商用许可）。如果只是内部/个人用，读它的思路没问题；要卖或接客户，只借思路、不碰代码。
2. **粗剪范围到哪？** 只去停顿（最安全）／也去"嗯、啊、那个"／还去口误和重复句／还是按语义重排（不建议）。建议一期只做前两项。
3. **字幕从哪来？** 老师能提供剪映导出的 SRT 吗？能 → 一期零新依赖；不能 → 要同意装本地 ASR（FunASR/faster-whisper，模型和依赖都不小）。
4. **空镜是整段盖住老师，还是老师小窗（PiP）？** 整段盖住能直接复用现有渲染；PiP 要新渲染链，放二期。
5. **允不允许接外部 LLM API 做粗剪建议/对话改片？** 现在只有 MiMo（视觉/ASR 用），对话改片需要稳定的结构化输出；本地小模型还是云 API，要定。
6. **片子多长、量多大？** 10 分钟单条和 60 分钟批量，对异步渲染、队列、预览策略的要求完全不同。

---

## 9. 「不重复造轮子」清单

| 要做的事 | 别再自己写 | 用什么 | 备注 |
| --- | --- | --- | --- |
| 静音/停顿检测 | ❌ | FFmpeg `silencedetect` | 已装，零新依赖；要更细可看 auto-editor（Unlicense） |
| 中文词级转写 | ❌ | FunASR（MIT）或 faster-whisper | 需加依赖，先问；也可先用剪映 SRT |
| 字幕断句/阅读节奏 | ❌ | openfilm `subtitle-segments.mjs` 的规则 | MIT，转成 Python 纯函数 |
| 词级 ASR 响应解析 | ❌ | openfilm `providers/*.mjs` | 照字段接进 `AsrProvider` |
| 编辑 ops + 撤销 | ❌ | openfilm `ops.mjs` / `history.mjs` 的结构 | 借结构，不搬代码 |
| 空镜匹配/素材画像 | ✅ 已有 | Cut 的 `retrieval.py` / `match.py` / 素材库 | 模式 B 只换"排位置" |
| 粗剪决策 | ⚠️ 没有现成 | 自己写规则 + LLM 建议 | 这是唯一必须自己做的核心 |
| 渲染/字幕/时间轴 | ✅ 已有 | Cut 现有管线 | 不要换成 Chromium |

---

## 10. 最小验证（建议先做这个，不写产品代码）

拿一条真实口播 + 剪映导出的 SRT，做一个**一次性脚本**：

1. 读 SRT，得到每句的起止时间；
2. 用 `silencedetect` 得到停顿；
3. 输出一份 `cut_list.json`（保留段 / 删除段 / 原因）；
4. 人工核对 20 个切点，统计"切在字中间"和"删掉半句"的次数；
5. 用 FFmpeg 按 cut list 拼一版粗剪片，抽帧看音画是否同步。

**通过标准**：20 个切点里 0 个切在字中间、0 个删掉半句；粗剪后时长差和 cut list 对得上。
这一步能验证「规则够不够用」，再决定要不要上 ASR/LLM。

---

## 11. 参考资料

- OpenFilm：<https://github.com/openfilm/openfilm>（MIT；本地克隆 `workspace/agent/openfilm/`）
- OpenFilm 字幕借鉴（已有）：[`OPENFILM_SUBTITLE_BORROW.md`](OPENFILM_SUBTITLE_BORROW.md)
- agent-motion：<https://github.com/erduo1998-cell/agent-motion>（非商用许可）
- agent-motion 许可：<https://github.com/erduo1998-cell/agent-motion/blob/main/LICENSE>
- agent-motion 商业授权：<https://github.com/erduo1998-cell/agent-motion/blob/main/COMMERCIAL-LICENSE.md>
- erduo-broll-loop-engineering：<https://github.com/erduo1998-cell/erduo-broll-loop-engineering>（MIT，macOS 验证）
- auto-editor：<https://github.com/WyattBlue/auto-editor>（Unlicense，静音剪辑 CLI）
- FunASR：<https://github.com/modelscope/FunASR>（MIT，中文 ASR/标点/VAD）
- 当前实现状态：[`IMPLEMENTATION_STATUS.md`](IMPLEMENTATION_STATUS.md)
- 差距与优先级：[`GAP_ANALYSIS.md`](GAP_ANALYSIS.md)
