# 前端 UI 规范（UI_STANDARD）

> 2026-11-13 定稿。依据 `docs/AUDIT_FRONTEND_2026-11-13.md` 写成**开发规范**（不是审计报告）。
> 适用 `apps/web` 全部新代码；旧代码按第 5 节分批迁移，不搞一次性大改。
> 有冲突时：`AGENTS.md` > 本文 > 其他文档 > 个人习惯。改本文任何一条需 Lead 批。

## 0. 总则

1. **不许新起一套样式/交互方案**：不引 Tailwind / CSS Modules / SCSS / CSS-in-JS / UI 库 / 新状态库；需要新东西先加进现有体系（`styles/` + `components/ui/`）。
2. **优先复用基准件**：按钮 `.btn`、弹窗 `ui/Modal`、确认 `ui/ConfirmDialog`、选择器 `ui/Select`、瞬时提示 `lib/toast`、持久提示 `ui/Banner`、加载 `ui/Spinner`、空态 `ui/EmptyState`、菜单 `ui/ContextMenu`、Esc `useEscapeKey`。**没有基准件就先补基准件，再写业务**（一次只加一个，加完停下 review）。
3. **不写"第二个实现"**：同一交互已经有一个实现时，改它或抽它；复制粘贴第二遍就是违规（见第 4 节重复逻辑清单）。
4. **新代码必须过第 6 节检查表**；review 时按表勾，不凭印象。

> **现状提醒（重要）**：上面列的基准件里，**当前已存在**的是 `.btn`（`ui.css`）、`ui/Modal`、`ui/Spinner`、`ui/EmptyState`、`lib/toast` + `ui/ToastHost`。
> `ui/ConfirmDialog`、`ui/Select`、`ui/Banner`、`ui/ContextMenu`、`hooks/useEscapeKey`、`lib/{useRafLoop,sleep,urlFlag}` **当前代码里还没有**——
> 它们是本文规定的**目标件**，由第 5 节批次 1 新建；在它们落地前，旧代码里同类交互仍是"每处各写一套"（第 3 节写明现状）。
> 本文按「目标规范 + 迁移清单」写：**没标的默认是"新代码必须这样做"，不是"仓库里已经这样"**。

### 0.1 现状 vs 目标（一眼对照）

| 交互 | 当前现状（代码事实）| 目标（本文规定）| 落地批次 |
| --- | --- | --- | --- |
| 按钮 | `.btn` 已统一（126 处）；`.btn-danger` 已上移 `ui.css`，首页复制品已删（批次 1）| 颜色 token 化（`--danger*`），删页面级红色副本 | 2 |
| 弹窗 | `ui/Modal` 已被 12 个弹窗用；`MaterialPicker`/`TimelineShortcutsHelp` 的 Esc 已统一（批次 1）| 剩余焦点管理（首焦点/陷阱/归还/aria-labelledby）| 3 |
| 危险确认 | **没有** ConfirmDialog；7 处内联两步确认 | 统一 `ui/ConfirmDialog` | 1（待做）|
| 选择器 | 8 个 `<select>`、5 套样式（2 个裸原生）；**没有** Select 组件 | 统一 `ui/Select` | 1（待做）|
| 瞬时提示 | `lib/toast` 已统一（58 处引用）| 保持，补"什么该 toast"规则 | 已达成 |
| 持久提示 | 3 份页面 banner（`an-/au-/ed-banner`）；**没有**统一 Banner | 统一 `ui/Banner` | 1（待做）|
| 加载/空态 | Spinner 11 文件、EmptyState 6 文件；7 处手写空态 | 新代码必须用基准件，旧码迁移 | 3 |
| 菜单/右键 | 2 份实现（ProjectContextMenu/TimelineContextMenu）| 提炼 `ui/ContextMenu` | 3 |
| Esc/点外 | ✅ 6 处 window 级 Esc 已统一到 `useEscapeKey`（批次 1）；`TimelineHead` 元素级 onKeyDown 保留 | 点外关闭暂各自实现（场景不同），Esc 不再各写 | 1 完成 |
| 重复工具 | ✅ `pad2`/`sleep`/防抖/`useRafDraw` 已收口到 `lib`（批次 1）| 后续不再复制 | 1 完成 |
| 状态文案 | 8 处同义变体 | 按 3.10 表统一 | 3 |

> **2026-11-13 批次 1 已落地（零视觉）**：删 `UploadPanel.tsx`/`public/icons.svg`、39 个未用 CSS class、`pad2/sleep/防抖/useRafDraw` 收口、6 处 window Esc 统一、URL+localStorage 取值统一、`.btn-danger` 上移。
> **仍未做**：ConfirmDialog/Select/Banner/ContextMenu 四个基准件、token 化（批次 2）、焦点/a11y/空态/状态文案（批次 3）。

## 1. 样式体系

### 1.1 唯一全局入口

`apps/web/src/main.tsx:4-6` 按固定顺序引入三个全局 CSS，**别的地方不许再引入它们**：

```ts
import './styles/tokens.css'   // 设计变量（唯一 token 来源）
import './styles/base.css'     // reset + 页面底色 + 通用排版
import './styles/ui.css'       // 跨页复用组件样式（按钮/卡片/弹层/表单/进度/空态/toast）
```

- 页面 CSS：`styles/{analyze,auto,editor,home,library}.css`，由对应 page 引入（`pages/*.tsx`）。
- 组件 CSS（例外，仅这些）：`styles/{shell,analysisBubble,export,history,subtitleStyle,timeline}.css`，分别由 `AppShell`、`AnalysisBubble`、`ExportDialog`、`HistoryModal`、`SubtitleStylePanel`、`TimelineStrip` 引入。
- **禁止新建全局 CSS 文件**（现在 14 个）；要加先问 Lead，并说明为什么不能塞进 ui.css 或页面 CSS。

### 1.2 分层边界

| 层 | 放什么 | 不放什么 |
| --- | --- | --- |
| `tokens.css` | 颜色/间距/圆角/阴影/字体变量 | 任何选择器（只有 `:root`）|
| `base.css` | `*` reset、`html/body`、`button/input` 继承、全局 `:focus-visible`、滚动条 | 组件样式 |
| `ui.css` | 跨页组件：`.btn`、`.card`、`.chip`、`.overlay/.dialog`、`.select`、`.progress`、`.empty`、`.toast` | 单页布局 |
| 页面 CSS | 该页布局与页内组件（`an-`/`au-`/`ed-`/`lib-`/`exp-` 前缀）| 可跨页复用的组件 |
| 组件 CSS（例外）| 确实只服务一个复杂组件（时间轴/字幕样式面板/历史列表）| 新的跨页组件 |

- CSS 文件**必须有头部注释**，一句话说负责哪个页面/组件（例：`analyze.css:1`、`timeline.css:1`）。
- 命名前缀按页/组件：`an-` 分析、`au-` 自动出片、`ed-` 编辑器、`lib-` 素材库、`home-` 首页、`exp-` 导出、`mp-` 素材选择器、`anb-` 分析气泡、`side-/shell-` 外壳。
- **禁止跨文件复用同名 class 表达不同东西**：现有反例 `.ed-sub-text` 在 `editor.css:191` 与 `timeline.css:69` 指不同元素——新代码遇到同类情况必须改名。
- 禁止 `!important`（当前全仓 0 处，别开这个头）；禁止用行内 `style` 写静态样式，行内只允许"运行时算出来的值"（尺寸/进度/颜色字符串）。

## 2. Token 规则

### 2.1 定义与使用

- token **只在** `styles/tokens.css:2-39` 定义（现在 36 个）。新 token 一次加一个，加完更新本表。
- 颜色一律 `var(--*)`：文字用 `--ink/--ink-2/--ink-3/--ink-4`，边框 `--line/--line-2`，背景 `--canvas/--surface`，品牌 `--brand/--brand-strong/--brand-soft/--brand-line`。
- **禁止 `#fff` / `#ffffff` 写白底**：用 `var(--surface)`（值相同）。同理 `#f5f6f8`→`var(--canvas)`、`#f0f1f5`→`var(--line-2)`。
- 圆角优先 `--r-lg/--r-md/--r-sm`；阴影优先 `--shadow-1/--shadow-2/--shadow-brand`；字体 `--font-sans/--font-mono`。
- 间距：新代码用 `--space-1..6`（4/8/12/16/24/32）。这是现有 token 里**唯一 0 使用的体系**（`--space-*` 至今无人用），从下一处新样式开始用，别再新增 7px/9px/14px 这类散值。
- 字号/字重：当前 12 种字号、5 种字重全是字面量；**批次 2 会补字号 scale**，在此之前新代码只允许用现有出现过的值（11/11.5/12/12.5/13/13.5/14/15/18/20/22/24），不准再造新值。

### 2.2 允许字面量的白名单

| 场景 | 例子 | 处理 |
| --- | --- | --- |
| 业务数据色 | 字幕预设 `lib/subtitlePresets.ts:10-12`、底色预设 `lib/subtitleStyle.ts:34-35`、素材标签 `lib/materialMeta.ts` | 保留字面量，注释写"业务数据，不是主题" |
| 画布/导出档位 | `api/mediaUrls.ts`、`editor/exportModel.ts` 的 540/720/1080/1920 | 保留（与后端协议一致）|
| 运行时计算值 | GL/绘图/进度条宽度、缩略图偏移 | 允许行内 style 表达式 |
| 后端地址/端口 | `vite.config.ts:5` 的 `CUT_BACKEND` | 只此一处 |

除上表外，**新增颜色/尺寸/字号/层级/断点都必须走 token**，不许散在页面 CSS 里。

### 2.3 待补 token（批次 2，Lead 批后执行；**当前 `tokens.css` 里还没有这些 token**）

| 类别 | 新增 | 替换目标 |
| --- | --- | --- |
| 危险色 | `--danger:#d92d20`、`--danger-strong:#b42318`、`--danger-soft:#fff2f0` | `library.css:137-138`、`home.css:76-77,86-93`、`timeline.css:141`、`editor.css:203` |
| 字号 | `--fs-10-5`…`--fs-24` 一套 scale（按现有值定）| 全部 `font-size` 字面量（批次 2 先换 ui.css/editor.css）|
| 层级 | `--z-base:1`、`--z-sticky:60`、`--z-overlay:120`、`--z-toast:200`、`--z-menu:1000`、`--z-help:1200` | `ui.css:61,83`、`editor.css:218`、`timeline.css:131,138` 等 42 处 |
| 断点 | 只允许 760 / 960 / 1200 / 1500 四档（media query 不能用 CSS 变量，写注释统一口径）| `editor.css:271-291`、`home.css:128-137`、`library.css:201-218`、`shell.css:58` |
| 死 token | 删 `--dark-2`、`--violet`、`--r-sm`，或启用 `--space-1..6` | `tokens.css:16,23,27,33-38` |

## 3. 交互标准

> 每类只认一个基准实现。没写的交互，先补基准再写业务。

### 3.1 按钮

- 基准：`styles/ui.css:11-25` 的 `.btn` + `.btn-primary/.btn-dark/.btn-ghost/.btn-sm/.btn-lg`；禁用态由 `.btn:disabled` 统一（灰底、无位移、`cursor:not-allowed`）。
- 必须：可点击元素用 `<button type="button">`（表单提交用 `type="submit"`）；只放图标的按钮必须 `aria-label`。
- 危险操作用 `.btn-danger`：定义已在 `styles/ui.css`（批次 1 从 `library.css` 上移，颜色/阴影原样）；页面 CSS 不再定义红色按钮副本（`home.css` 的 `.btn.proj-delete-ok` 已删）。`--danger*` token 留批次 2。
- 禁止：页面 CSS 自造按钮基类（`.proj-delete-ok`、`.rail-item` 这类页面专属按钮只允许作为 `.btn` 之上的布局修饰）；用 `<div onClick>` 当按钮。

### 3.2 弹窗（Modal）

- 基准：`components/ui/Modal.tsx`（Esc/遮罩关闭、`dismissible` 忙碌时不可关、body 锁滚动、`role="dialog"`/`aria-modal`）。
- 必须：所有居中弹窗都用它；`title` 给标题，忙碌时传 `dismissible={!busy}`；footer 按钮顺序固定「取消在左、主操作在右」。
- 批次 3 增强（现在缺）：焦点陷阱、打开时首焦点、关闭后焦点归还、`aria-labelledby` 关联标题。
- 允许的例外：全屏选择器 `MaterialPicker`（形态特殊，可保留自建壳）但关闭逻辑必须换成共享 dismiss hook（批次 1 的 `useEscapeKey`/`useDismissOnOutside`）；`TimelineShortcutsHelp` 是 popover，同样改用共享 hook。
- 禁止：自写 `.overlay/.dialog` 遮罩；弹窗里再嵌一层弹窗（除 ConfirmDialog）。

### 3.3 确认框（ConfirmDialog）

- 新建 `components/ui/ConfirmDialog.tsx`（基于 Modal，两步按钮，文案必须说后果，确认按钮 `.btn-danger`）——**当前代码还没有这个组件**，批次 1 新建。
- 必须迁移的 7 处内联确认：
  `pages/AnalyzePage.tsx:98,132-138`、`components/library/CategoryRail.tsx:152,166-180`、`components/library/MaterialDetailModal.tsx:347,320-329`、`components/editor/SubtitlePanel.tsx:213,257-270`、`components/editor/EditorWorkspace.tsx:20,27-43`、`components/editor/HistoryModal.tsx:79,117-123`、`components/editor/SubtitleSrtButtons.tsx:39,71-76`。
- 规则：删除/覆盖/清空/不可恢复操作必须确认；确认文案格式「动作 + 后果 + 能否恢复」；不可恢复操作确认按钮用危险色。

### 3.4 选择器（Select）

- 新建 `components/ui/Select.tsx`：原生 `<select>` + `.select`/`.select-mini` 样式 + 可选 `label`；支持 `disabled`、`aria-label`。**当前代码没有这个组件**，批次 1 新建；落地前先迁移 2 个裸原生，再分批换余下 6 个。
- 8 个现有 `<select>` 全部走 Select（迁移对照）：

| 位置 | 现状 | 目标 |
| --- | --- | --- |
| `analyze/ReadyHead.tsx:37` | 无 className（原生）| Select 默认尺寸 |
| `analyze/MatchFailed.tsx:53` | 无 className（原生）| Select 默认尺寸 |
| `editor/EditorSettings.tsx:24` | `ed-style-select` | Select（variant）|
| `editor/SubtitleStylePanel.tsx:104` | `ed-style-select` | Select（variant）|
| `editor/ExportForm.tsx:159` | `exp-canvas-select` | Select（variant）|
| `library/LibraryToolbar.tsx:52` | `select-mini sort-select` | Select（size="sm"）|
| `library/MaterialDetailModal.tsx:296` | `select` | Select（默认）|
| `library/UploadFileList.tsx:53` | `select up-cat` | Select（默认）|

- 禁止裸 `<select>`；禁止用 `<div>` 模拟 select（要自定义下拉，先补基准 Popover/Listbox，不inline 写一个）。

### 3.5 提示（Toast / Banner / 错误落点）

- 瞬时提示基准：`lib/toast.ts` + `ui/ToastHost.tsx`（3.5s 自动消失，点击关闭；`ok/error/info`）。**已统一，58 处引用，别再造 alert。**
- 持久提示基准：新建 `components/ui/Banner.tsx`（标题 + 说明 + 操作按钮 + 关闭），合并三份（**当前是三份各写一份，新组件还没有**）：
  `pages/AnalyzePage.tsx:47`（`analyze.css:5` `.an-banner`）、`pages/AutoPage.tsx:45`（`auto.css:4` `.au-banner`）、`components/editor/EditorStates.tsx:65`（`editor.css:24` `.ed-banner`）。
- 错误落点规则：

| 场景 | 放哪 |
| --- | --- |
| 字段/输入校验错 | 表单内联（字段下方红字），不弹 toast |
| 单次操作失败（保存/删除/导出/上传）| toast(error) + 需要时行内错误详情；一处失败只报一次 |
| 持续性、需要用户处理（素材缺失/任务失败/需要重试）| Banner（页面级）|
| 页面崩溃/渲染异常 | `ui/ErrorBoundary`（现有）+ toast |
| 危险操作二次确认 | ConfirmDialog（不是 toast）|

- 禁止：同一个错误同时 toast + banner + 行内三处报（现有 `ProjectDeleteModal.tsx:32,62-67` 是反例，迁移时收敛）。

### 3.6 加载 / 空态 / 骨架

- 加载基准：`ui/Spinner.tsx`——任何超过 300ms 的异步区必须有 Spinner 或骨架；按钮 inline pending 只改文案+`disabled`，不要自造转圈。
- 空态基准：`ui/EmptyState.tsx`（icon + title + hint）——**所有列表/面板空态必须用它**。现有 7 处手写空态在批次 3 迁移：`HomePage.tsx:85`、`HistoryModal.tsx:48`、`SubtitlePanel.tsx:113`、`MaterialQuickList.tsx:31`、`SubtitleHuaziPanel.tsx:93`、`ProjectTabs.tsx:13`、`TimelineAudioLane.tsx:83`。
- 骨架仅用于首屏列表/长列表（如 `MatchSkeleton`），不要给按钮/小区域加骨架。

### 3.7 菜单 / 右键

- 基准：从现有两份提炼 `components/ui/ContextMenu.tsx`（`home/ProjectContextMenu.tsx` 与 `editor/TimelineContextMenu.tsx` 合并）——**目标件，当前没有统一组件**；危险项用统一 `.danger` 样式 + 危险 token。
- 必须：Esc 关闭、点外关闭、焦点在菜单内循环、`role="menu"/"menuitem"`（至少 aria）。
- 禁止：再写第三份定位/关闭逻辑。

### 3.8 Esc / 点外关闭

- 新建 `hooks/useEscapeKey.ts`（可带 `enabled`），点外关闭用共享 `useDismissOnOutside`——**目标件，当前 8 处各写一遍**。
- 规则：Esc 只关最上层；busy/不可关状态不响应；菜单/弹窗/popover 一律用 hook，不各自 `addEventListener`。
- 现有 6 处 window 级 Esc 已统一到 `hooks/useEscapeKey.ts`（`ui/Modal.tsx`、`ProjectContextMenu`、`MaterialPicker`、`TimelineContextMenu`、`TimelineShortcutsHelp`、`useTimelineShortcuts`，批次 1）；`TimelineHead` 是输入框元素级 `onKeyDown`，保留（换 window 监听会变成"焦点不在输入框也取消"）。点外关闭仍各自实现（菜单/弹窗场景不同，暂不合并）。

### 3.9 焦点与可访问性（a11y）

- 仅图标按钮必须 `aria-label`；`<dialog>` 必须 `role="dialog"` + `aria-modal` + `aria-labelledby`（指向标题 id）。
- 弹窗：打开时聚焦第一个可操作元素或标题容器；Tab 循环不跑出弹窗；关闭后焦点回到触发按钮（批次 3 做，`ui/Modal.tsx:16-30` 现在没有）。
- 键盘快捷键已统一在 `useTimelineShortcuts` / `useHistoryShortcuts` / `useTimelineDeleteKey`（3 个 hook，别再加第 4 个全局 keydown）。
- 全局 `:focus-visible` 在 `base.css:60`，不要覆盖掉。

### 3.10 状态文案统一

| 场景 | 统一用 | 禁止 |
| --- | --- | --- |
| 保存中 | `保存中…` | "正在保存…"、"保存……" |
| 生成中（后端任务）| `生成中…` | "正在生成…" |
| 处理中（上传/入库/导出准备）| `处理中…` | "正在处理…" |
| 加载中（首屏/列表）| 用 Spinner 或 `加载中…` | 无文案转圈 |
| 动画/特效烘焙 | `动画生成中…`（复用 `usePreviewAss` 的 pending）| 自造类似文案 |

现有散落 8 处（`SettingsModal.tsx:67`、`ProjectRenameModal.tsx:61`、`SubtitlePanel.tsx:205`、`AutoProgress.tsx:39`、`UploadFooter.tsx:53`、`MatchSkeleton.tsx:17`、`CompositePhone.tsx:271`、`TimelineAudioLane.tsx:83`）在批次 3 统一。

## 4. 重复逻辑：必须抽掉的清单

| # | 现状 | 抽成 |
| --- | --- | --- |
| 1 | `useRafDraw` 曾逐字复制两份 | `lib/useRafLoop.ts` ✅ 已抽（批次 1）|
| 2 | `pad2` 曾两份 | `lib/format.ts` 导出 ✅ 已收口 |
| 3 | `sleep/delay` 曾三份 | `lib/async.ts` ✅ 已收口 |
| 4 | 防抖曾四处 | `lib/debounce.ts` ✅ 已收口 |
| 5 | URL+localStorage 取值两份 | `lib/urlFlag.ts` ✅ 已收口 |
| 6 | Esc/点外 8 处 | `hooks/useEscapeKey.ts` ✅ 6 处已统一；点外暂不合并 |
| 7 | GL JSON 裸 fetch（`effectGlRenderer.ts:289`、`huaziGlRenderer.ts:277`）| 保留（GL 资源专用，文件头已注明）|

**已经收口、别再动**：HTTP 底座 `api/http.ts`、时间轴拖拽 `useTimelineDrag`、快捷键 3 个 hook、`useAsyncData`、`lib/job.pollJob`。

## 5. 迁移批次（每批独立可回滚）

### 批次 1：零视觉变化（低风险，先做）

**已完成（2026-11-13 task-44 子集）**：

- 新增并接入：`hooks/useEscapeKey.ts`（6 处 window Esc 统一）、`lib/async.ts`（`sleep`/可取消 `wait`）、
  `lib/debounce.ts`、`lib/useRafLoop.ts`、`lib/urlFlag.ts`。
- 清理：删 `components/library/UploadPanel.tsx`、`public/icons.svg`、39 个未用 CSS class；`pad2` 收口；
  `.btn-danger` 上移 `ui.css`（`home.css` 的 `.proj-delete-ok` 副本删除，计算样式核对一致）。
- 验收：`npm run build`、`npx oxlint`（0 error）、`gl_preview_api_check` PASS、`preview_audio_check` 27/27 PASS、node 测试 5/5。

**批次 1 剩余（未做，下一任务）**：

- 新增 `ui/ConfirmDialog.tsx`、`ui/Banner.tsx`、`ui/Select.tsx`、`ui/ContextMenu.tsx`；
- 迁移 7 处内联确认 → ConfirmDialog、3 处 banner → Banner、8 个 `<select>` → Select、2 份菜单 → ContextMenu。
- 验收：`npm run build`、`npm run lint`（0 error）、手测确认/提示/选择器行为不变。

### 批次 2：样式收口（轻微视觉风险，需截图对比）

- `.btn-danger` 已上移 `ui.css`（批次 1）；本批只补 `--danger*` token 并把两处红色值收口。
- 新增字号 scale、`--z-*`；替换 ui.css/editor.css/library.css 里 `#fff`/`#fafbfc`/`#f2f3f6` 高频色；统一 4 档断点。
- 删 3 个死 token 或启用 `--space-*`（二选一，Lead 定）。
- 验收：视觉截图逐页对比（首页/素材库/编辑器/分析/出片），差异必须是 0 或已批准；build/lint 通过。

### 批次 3：a11y / 交互统一（中风险，需手测）

- Modal 焦点陷阱/首焦点/归还/`aria-labelledby`；MaterialPicker/TimelineShortcutsHelp 换共享 dismiss hook。
- 菜单 2 份合一；空态 7 处、加载/状态文案 8 处、剩余 select 6 处、Esc 8 处收口。
- 验收：键盘全流程手测（Tab/Shift+Tab/Esc/Enter）、窄屏、危险操作确认、读屏基础检查（aria 属性存在）。

## 6. 新代码 review 检查表（10 条，逐条勾）

1. [ ] 用的是 `.btn` 及变体（危险用 `.btn-danger`），没有自造按钮基类？
2. [ ] 弹窗用 `ui/Modal`，确认用 `ui/ConfirmDialog`，没自写遮罩/锁滚动/Esc？
3. [ ] 选择器用 `ui/Select`，没有裸 `<select>` 或 div 模拟？
4. [ ] 提示走 toast（瞬时）/Banner（持续），错误落点符合 3.5 表，没有重复报错？
5. [ ] 加载用 Spinner/骨架、空态用 EmptyState，没有手写同款？
6. [ ] Esc/点外关闭走共享 hook，没有新增 `addEventListener('keydown')`？
7. [ ] 只图标按钮有 `aria-label`；弹窗有标题关联；键盘可完成主流程？
8. [ ] 颜色/间距/圆角/阴影/字号用 token（或用第 2.2 白名单并注释）？没有新增 `#fff`/裸字号？
9. [ ] 没有复制第二份格式化/防抖/轮询/sleep/文件头注释；引用了第 4 节对应工具？
10. [ ] 状态文案用 3.10 统一说法；文件头有一句话职责说明；文件 ≤400 行（单组件 tsx ≤450）？

## 7. 引用与出处

- 审计与证据：`docs/AUDIT_FRONTEND_2026-11-13.md`（本文所有 file:line 均出于此）。
- 样式：`apps/web/src/styles/tokens.css`、`base.css`、`ui.css`。
- 基准件：`apps/web/src/components/ui/{Modal,Spinner,EmptyState,ToastHost,Icon,ErrorBoundary}.tsx`、`apps/web/src/lib/toast.ts`。
- 已建（批次 1）：`hooks/useEscapeKey.ts`、`lib/{async,debounce,useRafLoop,urlFlag}.ts`。
- 待新建：`components/ui/{ConfirmDialog,Banner,Select,ContextMenu}.tsx`。
- 迁移清单原始出处：审计报告 §2/§3/§5/§7。
