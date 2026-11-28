# 前端 UI 规范

> 适用 `apps/web` 新代码；旧代码按需迁移，不做一次性大改。
> 冲突顺序：`AGENTS.md` > 本文 > 其他文档。

## 1. 总则

1. **不新起一套样式/交互方案**：不引 Tailwind、CSS Modules、SCSS、CSS-in-JS、UI 库、新状态库。
2. **先复用基准件**：`.btn`、`ui/Modal`、`ui/Spinner`、`ui/EmptyState`、`ui/Icon`、
   `ui/ErrorBoundary`、`lib/toast` + `ui/ToastHost`、`hooks/useEscapeKey`。
   没有合适基准件就先补一个，再写业务。
3. **不写第二套实现**：同一交互已有实现时改它/抽它，不复制。
4. **组件体量**：单组件 `.tsx` ≤ 450 行；超了拆组件，不把 props/JSX 搬到别的文件凑数。
5. **文案中文、说人话**：错误提示要指出哪一段/哪一帧/怎么办；不写“操作失败”。

## 2. 样式分层

全局 CSS 在 `main.tsx` 按顺序引入：

```ts
import './styles/tokens.css'   // 设计变量，唯一 token 来源
import './styles/base.css'     // reset、页面底色、通用排版
import './styles/ui.css'       // 跨页组件：按钮/卡片/弹层/表单/空态/toast
```

- 页面 CSS：`home/library/analyze/auto/editor/digitalHuman/export/history` 等，
  由对应页面引入。
- 共享组件 CSS：`shell.css`（AppShell）、`settings.css`（SettingsModal）、
  `analysisBubble.css`（AnalysisBubble）等，由对应组件引入；不要塞进 `ui.css`。
- 数字人 CSS：`digitalProjects.css`、`aiBroll.css`、`breath.css`，由对应组件引入。
- 组件 CSS：`timeline.css`、`subtitleStyle.css`、`sourceRange.css` 等，只服务一个复杂组件。
- 禁止新建跨页“全局” CSS；确实需要新文件时先说明为什么不能进已有层。
- 禁止 `!important`；静态样式不写行内 `style`，行内只放运行时计算值（尺寸/进度/颜色）。
- 每个 CSS 文件头部写一句“负责哪个页面/组件”。

## 3. Token 与数值

- 颜色/间距/圆角/阴影只在 `styles/tokens.css` 定义；业务 CSS 一律 `var(--*)`。
- 文字：`--ink` / `--ink-2` / `--ink-3` / `--ink-4`；
  边框：`--line` / `--line-2`；背景：`--canvas` / `--surface` / `--surface-2/3/4`；
  品牌：`--brand` / `--brand-strong` / `--brand-soft`。
- 主色/语义色用 token；不要新造同义颜色。
- 间距新代码用 `--space-1..6`；圆角优先 `--r-sm/md/lg`；阴影优先 `--shadow-1/2`。
- **历史基础件允许例外**：`.btn`、`.select` 等 `ui.css` 里的旧白底仍是 `#fff`；
  新业务 CSS 不要再写 `#fff`，用 `var(--surface)`。
- 字号目前没有 token 档位，历史样式有 10.5/11/11.5/12/12.5/13/13.5/14/15/18/20/22/24 等；
  新代码沿用现有值，不新造 11.8/13.2 这类散值；以后要统一再单独提 token 改造。

## 4. 组件规范

### 4.1 按钮

- 统一 `.btn`，尺寸 `.btn-sm` / `.btn-lg`；主操作 `.btn-primary`，危险 `.btn-danger`，
  次要 `.btn-dark` 或透明 `.btn-ghost`。
- 深色弹窗里的次要按钮必须显式给深色底/浅色字，禁止白底白字。
- 按钮文案动词开头：「替换片段」「取消」「删除这一段」；不写「确定」这种含糊词，
  除非上下文唯一。
- 同一操作只保留一个主按钮；取消永远在次位。

### 4.2 弹窗

- 通用浅色弹窗：`ui/Modal`（标题、副标题、footer、Esc/遮罩关闭）。
- 深色媒体预览/大弹层：用编辑器 `ed-` 作用域和深色变量；`mp-` 是素材选择器的
  **深色遮罩 + 浅色面板**，不要把它当深色变量作用域。
- 小确认框可以用浅色 `ui/Modal`（例如编辑器里的识别确认）；大预览/复杂弹层用深色作用域。
- 打开时锁 body 滚动；Esc 关闭；点遮罩关闭；危险操作需二次确认。
- 焦点管理是**目标规范，不是现状**：`ui/Modal` 目前只做滚动锁/Esc/遮罩/aria-modal；
  新弹窗应尽量补“首焦点 + 焦点归还”，不要声称现有弹窗已经做到。

### 4.3 菜单

- 右键菜单用 `fixed` 定位，滚出视口/滚动/Esc 关闭，点外部关闭。
- 菜单项只写文字，不混图标（时间轴/区间右键菜单统一）。
- 危险项加 `danger` 类；不可用项用 `disabled`，label 写清是什么；
  需要解释原因时给菜单项加 `title`，不要造没有承载字段的“说明文案”。

### 4.4 提示

- 瞬时提示：`lib/toast`；持久提示用页面内 banner/状态条（不引入新库）。
- 加载：`ui/Spinner`；空态：`ui/EmptyState`；错误：说清“哪一步失败 + 怎么办”。
- 不把技术异常原文直接抛给用户；`lib/errors.ts` 统一转人话。

### 4.5 表单/选择

- 现有 `<select>` 样式不统一时，优先在页面内沿用；新做选择器先补基准件，不在每个页面复制。
- 输入框必须有 label 或 aria-label；错误提示贴在字段下方。

## 5. 命名与作用域

- 前缀：`home-` 首页、`lib-` 素材库、`an-` 分析、`au-` 自动出片、`ed-` 编辑器、
  `exp-` 导出、`mp-` 素材选择器、`anb-` 分析气泡、`shell-` 外壳、`set-` 设置、
  `dh-` 数字人面板、`dhp-` 数字人工程卡片、`ai-broll-` AI 空镜弹窗。
- 同一 class 名不能在不同文件表达不同东西；新代码遇到这种情况先改名。
- 组件文件用 PascalCase；hooks 用 `useXxx.ts`。
- 纯函数：通用工具放 `lib/`；编辑器领域模型（区间/字幕/时间轴/缩略图）留在
  `components/editor/`，和它服务的组件同目录。

## 6. 可访问性

- 能用 `button`/`a` 就用；卡片、时间轴块这种需要整块点击的，允许
  `div role="button" tabIndex={0}`，但必须有键盘处理（Enter/Space）和 `aria-label`。
- 图标按钮必须有 `aria-label` 或 title。
- 键盘：Esc 关弹窗；Enter 确认；空格播放；←/→ 微调（有对应场景时）。
- 颜色不能是唯一状态标识；禁用/错误同时给文字或图标。

## 7. 新代码检查表

- [ ] 没有新依赖、没有新跨页全局 CSS、没有 `!important`
- [ ] 复用了现有 `.btn`/Modal/Spinner/EmptyState/ErrorBoundary/toast/useEscapeKey
- [ ] 深色/浅色作用域正确，按钮文字可见
- [ ] Esc、遮罩、焦点归还（现有 Modal 未做焦点管理的，至少不新增遗忘点）
- [ ] 加载/空/错三态都有
- [ ] 不存在重复实现或复制粘贴的 JSX/CSS
- [ ] 组件文件与函数行数未超限
- [ ] 真实浏览器点过主路径 + 取消/失败/刷新回退路径
