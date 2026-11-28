# 字幕动画（Per-line）实现说明

> 2026-10-27。这份文档只讲**字体动画**这一块，接手的人看这一篇就够，别再翻聊天记录。
> 花字、视频特效还是方案阶段，见 `FANCY_TEXT_AND_EFFECTS.md`。

---

## 1. 一句话

**动画绑在"单条字幕"上**（`lines[].animation`），不是全片一份。
用户点一条字幕 → 在「字幕动画」子页点一个方块 → 这条字幕入场时动，别的字幕不动。

---

## 2. 数据模型（时间轴 JSON）

```jsonc
"subtitles": {
  "enabled": true,
  "lines": [
    {
      "id": "se_1",
      "start_frame": 859, "end_frame": 886, "text": "什么时候想练了",
      "animation": { "preset": "pop_in", "frames": 15 }   // ← 就绑在这一条上
    },
    { "id": "se_2", "start_frame": 886, "end_frame": 909, "text": "拿起手机" }  // 没有 = 不加
  ],
  "style": { ... }
}
```

| 字段 | 含义 |
| --- | --- |
| `preset` | 预设 id（见 `config/text_animations.json`）；`none` = 不加 |
| `frames` | 动画时长（帧，int）。不写 = 用预设默认；**范围 0 ~ 本行帧数**（0 = 绑了预设但不播动画，JSON 里保留 preset+0） |
| `subtitles.animation`（全片那份） | **已废弃**：前端不再写它；保存字幕时会把它从时间轴里删掉。后端仍认（老数据/将来的"应用到全部"） |

预设参数（缓动曲线、幅度、是不是逐字、有没有粒子）都在 `config/text_animations.json`，
是从本机剪映资源包的 Lua/AE 关键帧读出来抄的，不是拍脑袋。

**当前 13 个预设**（2026-10-27 晚补了最后 3 个）：

| id | 名字 | 机制 |
| --- | --- | --- |
| `fade_in` | 渐显 | `\alpha` |
| `slide_up` | 向上滑动 | `\move` + 前 35% 淡入 |
| `pop_in` | 弹入 | 缩放 0→1.1→1 |
| `shrink_in` | 缩小 | 缩放 1.5→1 + 淡入 |
| `shrink_in_2` | 缩小 II | 缩放 10→1 + 40% 前淡入 |
| `enlarge_in` | 放大 | 缩放 0.5→1 + 淡入 |
| `typewriter_1` | 打字机 I | **逐字硬出现**（每字一条事件） |
| `wipe_up` | 向上擦除 | `\clip` 自下而上 |
| `wave_in` | 波浪弹入 | 逐字 `\move`（-0.3h→+0.4h→0） |
| `leap_in` | 跃进 | 逐字 `\move` + 淡入 |
| `spring_in` | 弹簧 | 缩放 0→1.37→0.88→1（阻尼正弦，逐帧采样） |
| `gold_in` | 金粉飘落 | **粒子团从左扫到右把字揭开** + 金色碎屑/辉光，默认 **2.0s** |
| `snow_in` | 冰雪飘动 | **白色粒子团扫过揭开文字** + 雪花碎屑，默认 **1.5s** |

---

## 3. 后端链路（从时间轴到 ASS）

```
subtitle_track.subtitle_spec
  ├─ subtitle_animation.animation_of()     解析整片/逐行 animation + 夹时长 + 中文提醒
  ├─ subtitle_lines_of()                   每行带 animation（SubtitleLine.animation）
  └─ ass_writer.build(catalog=...)
        └─ 有 animation 的行 → ass_animated.animated_blocks()
              ├─ animation_cells.py            几何/事件数据结构（CellEvent/CellLayout）
              ├─ animation_tags.build_events() 关键帧 → \t / \move / \clip / \frz 事件
              ├─ animation_curve.py            三次贝塞尔 + 关键帧采样
              └─ animation_particles.py        金粉/冰雪粒子（\p1 菱形 + \move + \fad，图层 0）
```

| 文件 | 干什么 |
| --- | --- |
| `config/text_animations.json` | 13 个预设（2026-11-11 核对，测试 `tests/test_api_subtitle_animations.py` 也断言 13） + 兼容用时长策略（`min_sec=0`、`max_sec` 已不参与夹取；真实上限是那一行的时长） |
| `domain/subtitle/animation_spec.py` | `AnimationSpec`（preset/frames）+ `fit_to_line()`：上限 = 这一行的帧数（600 封顶）、下限 0 |
| `domain/subtitle/animation_presets.py` / `animation_preset_io.py` | 预设数据结构 / 读表校验 |
| `domain/subtitle/animation_curve.py` | 贝塞尔缓动 + 关键帧取值（纯数学） |
| `domain/subtitle/animation_tags.py` | 预设 → ASS 标签/事件（含逐字拆分、`\move` 分段、`\clip`） |
| `domain/subtitle/ass_animated.py` | 一行 → 多条带动画的 Dialogue |
| `domain/render/subtitle_animation.py` | 时间轴 → 每行动画；名字写错/行太短 → 人话提醒 + 不加 |
| `api/routes_animations.py` | `GET /api/subtitle-animations`（含关键帧，给前端预览/网格用） |
| `api/preview_subtitles.py` | `POST /api/subtitles/preview.ass`：草稿 → ASS 文本（只算不存） |

---

## 4. 前端（面板、网格、预览）

| 文件 | 干什么 |
| --- | --- |
| `hooks/useEditor.ts` | `selectedSubtitleId`（点中的那条）+ 选中态清理 |
| `components/editor/TimelineStrip.tsx` / `TimelineSubtitleLane` | 时间轴上点字幕块 = 选中（和列表同步） |
| `components/editor/SubtitlePanel.tsx` | 字幕列表点一行 = 选中 + 定位；「字幕动画」子页 |
| `components/editor/SubtitleAnimationPanel.tsx` | 当前字幕信息 + 动画网格 + 时长滑杆 + 取消 |
| `components/editor/SubtitleAnimationGrid.tsx` | **仿剪映的方块网格**：圆角方块内播样例，名字在下面；鼠标悬停循环播放 |
| `components/editor/useSubtitleDraft.ts` | `updateLineAnimation/clearLineAnimation`（进撤销栈、自动保存） |
| `components/editor/subtitleModel.ts` | `linesEqual` 把 animation 算进"脏检查"（不看它就不会自动保存） |
| `lib/textAnimation.ts` | 和后端**同一套数学**：贝塞尔、关键帧、逐字节奏、夹时长 |
| `components/editor/SubtitleAssLayer.tsx` | JASSUB（libass WASM）画成片预览字幕 |
| `components/editor/usePreviewAss.ts` | 草稿 250ms 防抖 → `/subtitles/preview.ass` |

### 4.1 预览为什么"统一"

`preview.ass` 请求里的字幕行**去掉了逐行样式覆盖**（`style_override` /
`color` / `outline_color` / `pos_override`）。

原因：那些逐行覆盖是"量原片、逐行对齐"用的（出片要它），但预览里全带上会
**一行一个字号/颜色/位置**，看着花、前后不统一（用户明确反馈过）。
出片仍然按逐行覆盖走，和原片对齐；**预览看统一观感，出片看逐行对齐**，两边职责不同。

### 4.2 用户操作路径

1. 手动精修 → 字幕 tab → 字幕列表，点一条字幕（列表行或时间轴上的字幕块都行）；
2. 切「字幕动画」子页 → 悬停方块看效果 → 点一下绑到这条；
3. 拖「时长」（0 ~ 这一行字幕的时长，按帧步进；`0` = 先不播动画）；
4. 想取消：点「取消这条的动画」，或点「无」方块；
5. 自动保存（约 1.2 秒），撤销/重做也算一步。

### 4.3 怎么"一眼看出"哪条有动画

- **字幕列表**：时间码下面挂一个橙色小胶囊 `✦ 弹入`（显示预设名）；
- **时间轴字幕块**：块右上角一个小 `✦`；
- **面板顶部**：显示"当前字幕：xxx · 起点/时长"；
- 方块的样例文字统一是 **A1A2A3**（像剪映的 ABC123 示例），悬停循环播放；
  方块下面 12px 粗体名字，选中的名字变主题色。

样例里的位移幅度用 `motionScale` 缩到 0.85：方块只有 74px 高，按真实幅度会滑出方块，
看起来像"没动"（这个坑踩过）。

---

## 5. 坑（踩过的，别再踩）

1. **ASS 的 `\t` / `\move` 时间单位是毫秒**，Dialogue 起止才是厘秒。写成厘秒动画快 10 倍。
2. libass 的 `\t` 只会线性插值 → 贝塞尔用**多段 `\t`** 逼近；`\move` 只能直线 →
   多段路径拆成首尾相接的多条事件。
3. **换 track 会把 libass 帧尺寸重置成 0**（JASSUB 纯画布模式）→ 每次 `setTrack` 后必须
   重新 `_resizeCanvas`，否则整帧空白。JASSUB 自带 ResizeObserver 在没有视频时算出 0×0，
   也要先 `_ro.disconnect()`。
4. 逐字动画（波浪弹入/跃进）是**每个字一条事件**；别的预设是整句一条。
   **打字机（`char_reveal`）也是每个字一条，但每个字到点直接出现、没有过渡** ——
   早期版本用 `\clip` 从左往右推，看起来像"擦出来"不像"打字"（用户反馈过，已改）。
5. 向上滑动**前几帧要淡入**（剪映就是这样）：预设里 alpha 0→1 占前 35%，再配合 `\move`。
6. 底框 + 动画：动画只动文字，底框整行直接出现（出片会提醒）。
7. 预览渲染尺寸固定 **540×960（9:16）**；工程画布不是 9:16 时预览比例会有差（出片不受影响）。
8. **`linesEqual` 必须比较 animation**，否则改动画不算"改过"，自动保存永远不触发。
9. 面板方块里的样例：**`centered` 只改"画在哪"，不能把 `moveX/moveY` 归零**，
   否则滑动/跃进这类位移动画在方块里看着像静止；另外幅度要乘 `motionScale`（0.85）。
10. **多关键帧的线性轨道必须采"每个关键帧本身"**：弹簧那种 0→1.35→0.88→1 如果只采两端，
    过冲就整段丢了（`_samples` 里踩过）。
11. 粒子是**图形事件（`\p1`）**：颜色要写成带结尾与号的 `&HBBGGRR&`（`\1c&H0000D7FF&`），
    少个 `&` libass 会把它当普通文字画出来。
12. 粒子不能贴图序列帧（剪映原版是 85 张雪花图）——用固定种子的 LCG 生成确定性位置，
    预览和出片才对得上（同一行每次渲染粒子位置一样）。
13. **关键帧很多的曲线（弹簧）必须按"整帧时刻"采样**：ASS 的 `\t` 只在整帧可见，
    按关键帧自己的 at 采样会在取整时把峰值采偏（实测第一帧比例是 0.49，剪映是 0.89）。
    `_samples` 对 `len(keys) > 8` 的轨道改成逐帧采样后才对上（现在逐帧误差 ≤ 2px）。
14. **图形（`\p1`）必须是有面积的闭合多边形**：最早雪花用几根交叉线画，libass 填充时
    零面积 → 什么都不显示（踩过）；改成 8 点多边形后雪花才出来。
15. **金粉/冰雪不是淡入，是"粒子团扫光揭开"**（用户发了剪映慢放视频才看清）：
    `\clip` 从左往右扫开文字 + 一个跟着走的发光头（图层 0，垫在字后）+ 从光头喷出的粒子
    （图层 2，在字前面）。之前做的"淡入 + 下雪"从结构上就不对。
16. 光头不能画成一个规整大圆（像月亮）：用几团错开的小圆 + 白晕 + 亮芯叠起来，
    再撒一圈小亮点（`_sparkles`），才像剪映的粒子云。

---

## 6. 验证

```powershell
.venv\Scripts\python.exe -m pytest                 # 后端全量（含动画/预览接口用例）
.venv\Scripts\python.exe scripts\verify_text_animation.py   # 13 个动画真渲染量像素
cd apps\web; npm run build                          # 前端构建

# 真浏览器（先起服务：uvicorn server.api.web:create_web_app --factory --port 8000 --app-dir apps）
node workspace\agent\shot.mjs workspace\agent\spec-anim-panel.json   # 点字幕→绑动画→截图
node workspace\agent\shot.mjs workspace\agent\spec-anim-hover4.json  # 悬停方块逐帧截图（位移/逐字出现）
node workspace\agent\shot.mjs workspace\agent\spec-anim-new-hover.json  # 弹簧/金粉/冰雪 悬停截图
node workspace\agent\shot.mjs workspace\agent\spec-jassub-fallback.json  # 禁 WebAssembly 验 DOM 兜底
```

实测（2026-10-27）：给 `se_1` 绑 `pop_in` 后时间轴第 91 版只有 `se_1` 带 `animation`，
其余 20 条没有，全片 `animation` 字段已被清除。
方块悬停：向上滑动两帧差 **530** 像素、打字机两帧差 **248** 像素；`data-tick` 从 18→9 说明循环在跑。
真渲染：打字机第 1 帧只亮 3715 像素（只出了第一个字），第 15 帧 26137 像素（整行出完）；
向上滑动早期中心 y=1014、落定 y=959（确实在往上走）。
13 个预设真渲染全过；**弹簧逐帧高度 vs 公式**（1080 高画布）：f1 118/119、f2 180/182、
f3 150/149、f4 118/117、f5 124/123，之后都 ±2px 内。
全量测试 1350 passed（新增粒子/弹簧/冰雪/旋转/辉光用例）。

---

## 7. 已知限制 / 下一步

- 网格里的样例是**前端近似**（同一套关键帧数学，不是 libass）；成片预览才是真 libass。
- 逐字动画在成片预览里走 JASSUB，面板网格里是逐字模拟（能看出节奏）。
- 还没有"应用到全部字幕"按钮（全片字段保留了，将来要做就在面板加一个按钮写 `subtitles.animation`）。
- 花字、视频特效没做（方案见 `FANCY_TEXT_AND_EFFECTS.md`）。

---

## 8. 变更记录

**2026-10-27 晚（验收反馈修正）**

1. 方块里的样例文字统一成 **A1A2A3**，名字 12px 粗体（原来 10px 看不清）。
2. 向上滑动：**补上前几帧淡入**（alpha 0→1 占 35%）；方块悬停现在能看出滑动+淡入
   （原来 `centered` 把位移归零了，看着不动）。
3. 打字机 I：从"整句 clip 擦除"改成 **一个字一个字直接出现**（`char_reveal`），
   预览/出片都改了；真渲染第 1 帧只亮第一个字。
4. 列表行加 `✦ 弹入` 徽标、时间轴块右上角加 `✦`，一眼看出哪条有动画。
5. 方块网格从 4 列改 3 列，样例高度 62→74px，名字 10→12px 加粗。

**2026-10-27 深夜（第二批 3 个剪映动画，用户草稿里刚用过）**

| 新预设 | 参数来源 | 实现 |
| --- | --- | --- |
| `spring_in` 弹簧 | 剪映 `SpringIn.lua`（资源 id 6884154692398486023） | 阻尼正弦采成 21 个关键帧：0→1.35→0.88→1 |
| `gold_in` 金粉飘落 | 金粉资源包（7330561002922054196）`AnimScript.lua` + 粒子序列 | 淡入 + 0.94 放大 + 24 颗金色粒子（图层 0） |
| `snow_in` 冰雪飘动 | 冰雪资源包（7314291622525538843）`TextAnim.lua` | 逐字淡入 + −45°→0 旋转 + 右滑入 + 20 颗白色粒子 |

配套改动：
- 新增 `rotate` 轨道（ASS `\frz`）和 `particles` 机制（`animation_cells.py` / `animation_particles.py`）；
- `CellEvent` 加 `layer` / `raw`（粒子是图形事件，不再套字幕样式）；
- 前端 `lib/textAnimation.ts` 同步粒子/旋转数学（固定种子 LCG，预览和出片对得上）；
- 方块网格自动多出 3 个格子（共 14 格 = 无 + 13 个预设）。

**2026-10-27 深夜（第二轮：用户反馈"弹簧不像 / 金粉冰雪敷衍"）**

1. **弹簧逐帧对上了**：原来按关键帧 at 采样，15 帧的动画里第一帧只画出 0.49 倍、剪映是 0.89。
   改成"关键帧多的曲线按整帧时刻采样"后，逐帧高度和公式误差 ≤2px（f1 118/119、f2 180/182…）。
   剪映原版的运动模糊（blurStep）仍没做（\blur 太贵，先保证动作对）。
2. **金粉飘落**：默认时长按原包 extra.json 改成 **2.0s**；粒子 22→**48 颗、分 3 层**
   （大小/速度/左右方向不同）；加一层"金色模糊的字"当辉光（图层 0、\blur12）；
   文字 30% 前淡入 + 0.94 放大。
3. **冰雪飘动**：默认时长按原包改成 **1.5s**；恢复 Lua 的"整句一起动"（原来逐字错开是错的），
   每个字只差初始倾斜角（char_rotate −45°→0）；粒子 20→**30 颗雪花、3 层**。
4. **雪花形状 bug**：最早用几根交叉线画雪花，libass 填充零面积 → 完全看不见；
   改成 8 点闭合多边形后才显示。
5. 全量测试 1350 passed；13 个真渲染全过。

**2026-10-27 深夜（第三轮：按用户提供的剪映慢放视频重做金粉/冰雪）**

用户发了 D:\外快\01023\金粉飘落.mp4、冰雪飘落.mp4（120 帧，2 倍慢放），一帧一帧对照后确认：
这两个动画的本质是 **"一团发光粒子从左扫到右、扫到哪儿的字就从哪儿露出来"**，
不是淡入、也不是逐字旋转。之前的实现从结构上就错了。

改法：
- 文字：\clip 从左往右扫开（金粉 0→65%，冰雪 0→62%），不再做淡入；
- 光头：几团错开的小模糊圆 + 一层白晕 + 白色亮芯（图层 0，字后面），
  \move 从字左扫到字右；再加 40 颗小亮点（_sparkles）打碎成粒子云；
- 粒子：
rom_head —— 从光头位置喷出（金粉 160 颗、冰雪 120 颗，3 层大小/方向不同），
  图层 2（字前面），拖尾偏向 	rail 控制往左/往右拖；
- 时长仍按原包：金粉 2.0s、冰雪 1.5s。

对照图：workspace/reports/ref_vs_ours.png（上：金粉；下：冰雪；左剪映参考、右我们）。
全量测试 1350 passed，13 个真渲染全过。

---

## 9. 粒子贴图导出（金粉 / 冰雪，本机自用）

用户觉得矢量模拟"怎么都不像"，最后拍板：**导出时直接叠剪映的粒子序列帧**。

### 9.1 怎么工作

- 素材：剪映缓存里的 PNG 序列（金粉 213 帧 512×512、冰雪 86 帧 960×384），
  用 scripts/import_cut_textures.py 拷到 workspace/assets/jianying_textures/{gold,snow}/；
- 配置：config/text_animations.json 的 	exture 字段（
ame/frames/pattern/scale/aspect）；
- 施工单：plan_from_timeline 给每行算出叠放 box（宽度 = 文字宽 ×1.3，按序列宽高比定高，居中在字上）；
- 渲染：infra/render/textures.py 把序列转成带 alpha 的 qtrle 小视频（缓存在 work/tex/），
  graph.py 在字幕之后用 overlay=...:eof_action=pass:enable='between(t,起,止)' 叠上去；
- ASS 只保留"文字从左往右揭开"（\clip），矢量光头/粒子不再生成（避免和贴图重复）；
- 贴图缺失：自动跳过并给中文提醒（这一行只有文字揭开效果），不会崩。

### 9.2 预览 vs 导出

- **导出**：用剪映原版粒子，和剪映几乎一样（实测金粉/冰雪的扫光、碎屑、光晕都对上）；
- **预览**（编辑器里）：JASSUB 只能画 ASS，不能叠贴图，所以仍是矢量近似。
  动画面板会提示"导出用剪映原版粒子贴图（预览是近似）"。

### 9.3 版权（重要）

剪映的粒子序列是**剪映版权素材**：

- 只能在本机自用；**不要提交仓库、不要随安装包/安装器分发**；
  > **更正（2026-11-11）**：现状已随仓库分发（`assets/anim_effects/*.zip` + `manifest.json`）；对外分发前仍要做法务/自制素材替换的判断，详见 `docs/ANIM_EFFECT_LAYER.md:186-188`。
- 仓库里只有导入脚本，图片在 workspace/（已被 .gitignore 排除）；
- 别人拿到这个项目要自己在本机剪映里下载过这些动画，再跑导入脚本才有贴图，否则自动退回纯文字效果。

### 9.4 验证

- 试渲染（工程裁 3.3 秒 + 真空镜盖住原字幕）：
  workspace/reports/texture_overlay_test/output.mp4；
- 抽帧对比：workspace/reports/texture_overlay_frames2.png（金粉扫光揭开文字）、
  	exture_overlay_snow_frames.png（冰雪扫光）；
- 滤镜图单测：	ests/test_texture_overlay.py（输入顺序、字幕之后叠、时间段、alpha）。

### 9.5 2026-10-28：字幕改成"逐字淡入"（不是硬裁）

用户对比参考视频后指出：粒子盖在上面之外，字幕本身的出现方式也不对。
原因是之前用 `\clip` 从左往右切——字会被从中间生切开，像刀切；剪映是粒子纹理当遮罩，
字是**从雾里慢慢显出来**的（参考视频 f6~f16 能看到整个字由暗变亮）。

现在：每个字按它在行里的水平位置，算一个"粒子扫到"的时刻，然后 `\alpha&HFF&\t(0,fade,\alpha&H00&)`
淡入（fade 占动画 22%，`texture.fade` 可调）。不再用 clip，整字出现、边缘柔和。

### 9.6 播放卡顿的两个真原因（2026-10-28 修）

1. **成片预览的 b-roll 视频每 250ms 被 seek 一次**：`CompositePhone` 原来在
   `timeupdate`（约 4Hz）里无条件 `video.currentTime = target`，播放中反复打断解码，
   画面一顿一顿。改成播放中只在漂移超过 0.3 秒时才纠正，正常让它自己播。
2. **动画面板 14 个方块每个都渲染一两百个粒子 DOM**（不悬停也在）：每帧大量节点导致掉帧。
   现在方块里粒子最多画 16 颗，且透明度接近 0 的直接不渲染；视觉上没差别，DOM 少了一个量级。

---

## 10. 预览也能看到剪映粒子（2026-10-28）

之前预览里粒子"没了"，是因为粒子从 ASS 矢量改成了导出层贴图，而 JASSUB 只能画 ASS。
现在补了一整套预览贴图：

- 预览接口 POST /api/subtitles/preview.ass 多返回 	extures：每行贴图的
  	exture / frames / start_sec / end_sec / x,y,w,h / frame_url（画布像素）；
- 新增 GET /api/subtitles/texture/{name}/{index}：按帧吐本机素材 PNG（名字必须是预设表里注册过的）；
- 前端 SubtitleTextureLayer 画一块 540×960 的 canvas 叠在 JASSUB 上面，播放时按视频真实
  currentTime 换帧；金粉 213 帧、冰雪 86 帧一次性预加载（本机很快）；
- 预览和导出的几何共用 domain/render/texture_layout.py，不会再"预览一个位置、导出另一个位置"。

## 11. 冰雪的入场：从雾里化出来（和金粉不一样）

你又指出"冰雪飘动的字幕入场是和金粉一样吗"——确实不该一样。参考视频里：

- 金粉：字出现时相对清楚，只是被粒子扫过（	ext_blur = 1）；
- 冰雪：字**先是一团糊的、再逐渐清晰**（像蒙着雪雾化开），所以给 	ext_blur = 6，
  ASS 里是 `\blur6 在淡入时长内 `\t(0,fade,\blur0 收干净。

配置在 config/text_animations.json 的 	exture.text_blur，想更糊/更清楚直接改这个数。

## 12. 播放卡顿（已查、已修）

详见 §9.6：成片预览 b-roll 视频被每 250ms seek 一次（改成漂移 >0.3s 才纠），
动画面板每格渲染上百粒子 DOM（改成最多 16 颗、不可见不渲染）。
另外预览贴图层加载 213 张 PNG 是**一次性预加载**，第一次进页面会顿一下，之后不卡。

---

## 13. 2026-10-28 凌晨：按参考视频逐帧对齐（还没到"一模一样"）

这轮不再凭感觉调，直接按 D:\外快\01023\金粉飘落.mp4 / 冰雪飘落.mp4
和我们的导出**同一进度**抽帧对比（脚本在 workspace/reports/compare_gold_v6.png、
compare_snow_final.png）。

改对的结构：
- 参考里粒子云是**垫在字后面**的：贴图 overlay 放到字幕之前，白字不再被金色糊住；
- 贴图不再是文字宽 ×1.3，而是 ×2.2（金）/×1.3（冰），并带 `offset_x/offset_y` 对准；
- 字**逐字淡入**（不是 `\\clip` 硬切），冰雪再加 `\\blur` 先糊后清；
- 字后面加一层白色光晕（glow），参考里字一出现就带 bloom；
- 冰雪素材只取序列里**粒子段**（第 28~83 帧，snow_specks），前面是遮罩光团，不能当粒子用。

仍然不一样的地方（说实话）：
- 剪映的粒子是 shader 粒子系统（密度、拖尾、闪烁都不一样），我们只是叠它的 sprite 遮罩 + 光晕；
- 文字 bloom/模糊是 libass 近似，不是 shader 级 bloom。

要真正“一模一样”，只剩两条路：
1. 用剪映自己渲染这段动画（它没有 CLI，得走 UI 自动化，脆弱）；
2. 我写一个真正的粒子渲染器（自绘发光粒子 + 拖尾 + 抖动），把 overlay 从“贴图”换成“渲染”，
   预览也共用同一套参数。

---

## 2026-11-04 更新：时长口径对齐剪映 + 动画面板

### 时长口径（用户实测剪映）

- 动画最长 = **这一行字幕自己的时长**（3 秒字幕最多 3 秒），最短 = **0 秒**；
  不再有"预设 max_sec / 全局 0.7s / 至少留 6 帧"的限制（600 帧防爆保留）。
- `frames=0` 是合法值：时间轴 JSON 保留 `preset + frames: 0`，面板显示 0.0s；
  渲染上当没动画（静态 ASS、不挂整行特效/花字动画/粒子层）。
- 前后端同一套口径：`domain/subtitle/animation_spec.py::fit_to_line` 和
  `web/src/lib/textAnimation.ts::framesOf`，改一边必须改另一边。

### 动画面板卡片

- 金粉飘落/冰雪飘动不再用旧的 DOM/CSS 粒子近似，改用**真实烘焙预览条**：
  `scripts/anim/build_anim_tiles.py --write` 生成 `assets/anim_previews/<effect>.png`
  （12 帧横排、120×120 一格、透明底），接口 `GET /api/subtitle-animations/<presetId>/preview.png`。
  卡片悬停时按真实动画时长循环播放，不悬停停在末帧。改了参数/素材后要重跑这个脚本。
- 其它预设仍是关键帧近似（和出片同一套数学），属于"看个大概"。

### 预览（成片预览里的整行特效）

- `/subtitles/preview.ass` 不再同步烘：只查缓存，没烘过的行进后台**子进程**，
  这一行先留在 ASS 当静态字，响应带 `effects_pending: true`，前端每 1.2 秒再拉一次；
  页面右上角显示「动画生成中…」，好了自动消失。
- 预览为了快会把动画**采样到 ≤30 帧**、画布缩到约 11 万像素，返回的 `anim.fps` 是
> **更正（2026-11-11）**：预览已不抽帧、也不再用 11 万像素口径；画布按 `PREVIEW_MAX_HEIGHT=360` 缩到 202×360≈7.3 万像素（`apps/server/api/preview_effects.py:55-61`、`:103-116`）。
  实际采样帧率（时长不变），播完照常切定格图。
- 预览只预载播放头附近 ±1.5 秒的帧；旧 DOM 粒子贴图在整行特效可用时不再下发。

### 花字面板 / 列表标记

- 花字面板第一格是「无」方块（取消花字），花字格子改成正方形小方框；底部取消按钮删掉。
- 字幕列表去掉了花字徽标，只保留「✦ 字幕动画」；时间轴字幕块也只有「✦」。

### 2026-11-04 其它动画校准（审计报告 `workspace/reports/anim_effect/anim_presets_audit.md`）

除金粉/冰雪外的 11 个预设逐个用真字体/720×1280 渲染审过，修了 6 个：

| 预设 | 问题 | 修法 | 效果 |
| --- | --- | --- | --- |
| `slide_up` / `wave_in` / `leap_in` | `\move` 只按关键帧时刻拆段，缓动被丢 → 出片匀速、结尾硬停 | `_move_path` 改成整帧采样 + RDP 抽稀（≤8 段，2px 容差） | 中段误差 19px→1.9px（slide_up）、13.5px→1.8px（wave_in） |
| `wipe_up` | clip 盒比字框高太多：前 20% 无内容、后 20% 不动 | `CLIP_HEIGHT_RATIO` 1.4→1.12、`CLIP_PAD_RATIO` 0.15→0.04 | 首可见 17.4%→3.9%，首满 82.6%→96.1% |
| `typewriter_1` / `wave_in` / `leap_in` / `wipe_up` | 动画几何没算 `letter_spacing`：逐字整行窄 13%、擦除左右被裁 | `CellLayout.letter_spacing_px` + `char_centers` 累加字距 + clip 宽度含字距 | 4 字×10px 字距：逐字跨距 +30px、擦除盒宽 +30px（原来 0） |
| `shrink_in_2` / `pop_in` | `\t` 折线按关键帧时刻采样太粗，中段 scale 差 10% | 带缓动轨道改成逐帧采样（`EASE_STEPS=10` 只给超长动画兜底） | shrink_in_2 误差 0.155→0.0126、pop_in 0.084→0.0149 |
| `wave_in` | 逐字窗口分别 round，拖满整行时事件超出本行 1 帧 | `cell_windows(line_frames)` 按剩余帧夹窗口 + 事件 end 夹到行尾 | line_frames=1..90 全部事件落在行内（原来 32 种会超） |
| `spring_in` | 配置最后 scale key=1.0005 | 改成 1.0 | 末帧和静止态完全一致 |

这次画面变了，所以 `RENDER_REVISION` 升到 **r8**（旧成片不再被当"可复用"）。
`animation_tags.py` 拆出 `animation_tag_draw.py`（曲线→标签串），两个文件都守 300 行。

---

## 2026-11-09 更新：预览结尾、花字可调项、描边响应

### 整行特效预览的结尾不再"硬切"

- 短动画（≤45 帧）预览**不再抽帧**，全部帧都烘（1.5s/45 帧刚好全帧）。
- 长动画前 70% 均匀抽 20 帧，**最后 30%（辉光收尾）按原帧一帧不落**；每帧时间点
  通过 `anim.frame_times` 下发，前端按时间点查帧（不再按统一 fps 换算）。
- 目的：原来 90 帧动画采到 47 帧，最后几帧辉光被跳过，看起来像"辉光瞬间没了"；
  现在结尾和成片一样平滑衰减。后端 `RowEffectSpec.preview_progress` 只给预览用，
  出片仍按 `anim_frames` 等距。
- 预览像素降到 9 万，抵掉多烘几帧的等待；第一次生成仍有几秒，期间显示「动画生成中…」。

### 花字行能调什么

- 花字行只允许改：**字号、横向/纵向位置、行距、字距**；
  字体/粗体/颜色/描边/阴影/底框在样式面板里**灰掉不可拖**（这些由花字样式本身决定）。
- 改字号/位置/字距后，花字会重新栅格成新 PNG；新图解码期间先画上一版顶着，
  解码完再换新图，不会"从画面消失"。
- 普通字幕与花字的逐行修改都走 `style_override`（`_manual` 标记），面板、预览、出片
  读同一份生效样式。

### 描边滑杆响应

- 预览防抖 250ms→150ms（后端一次预览 5~30ms），拖完手看到变化更快。

---

## 2026-11-09 第二轮：字幕系统审计后的后端修复

审计报告：`workspace/reports/anim_effect/subtitle_system_audit.md`（1 个 P0、4 个 P1、8 个 P2、4 个 P3）。

- **多行字幕 + 动画（P0）**：带动画的行按视觉行拆开、每行单独排版/生成事件，换行符不再变成单独的 `\N` 事件，两行不会被拼成一行或超出画布。
- **行内样式（P1）**：逐行改字体/粗体/描边/阴影/底框/行距现在真正进 ASS（`\fn/\b/\bord/\shad`，底框按行画）；以前这几项只有面板值变、预览和出片都不变。
- **manual 工程（P1）**：`style_source=manual` 时只丢"量测覆盖"，用户手调的字段（`_manual` / `_manual_fields`）仍然生效；预览请求现在也带 `style_source`，和出片同一规则。旧成片版本升到 `r9`。
- **逐字高亮（P1）**：带动画的行也走 `rich_markup`，选字颜色/描边色/字号/选字花字（透明）都生效；顺带修了"颜色区间结束不回基础色"和"特效文字层丢颜色"两个 bug（`EFFECT_REVISION=fx4`）。
- **花字行距/字距（P1）**：行距对花字多行生效；`line_advance_at` 按画布缩放（720p 的 10% 行距 267.6→203.6px）；花字字距和普通字幕 `\fsp` 统一成同一口径（5% 都是 64px）。
- **多行底框 / 重新量样式（P2）**：多行每行各画一个底框；"重新量字幕样式"不再覆盖手调过的行。
- 未修（留档）：超长文本预览不缩字号（P2-7）、花字栅格失败整行消失（P2-8）、面板/预览/出片组合不一致（P2-10）、首帧/下标顶图（P2-11/12）、轮询无超时（P2-13），以及 P3 四条。
