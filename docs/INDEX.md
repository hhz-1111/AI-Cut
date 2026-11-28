# 文档入口

## 先看

1. [README](../README.md)：这是什么、怎么装、怎么跑、怎么测
2. [ARCHITECTURE.md](ARCHITECTURE.md)：分层、数据流、模块职责、改哪里
3. [DECISIONS.md](DECISIONS.md)：已定案的产品/技术结论与默认开关
4. [UI_STANDARD.md](UI_STANDARD.md)：颜色、按钮、弹窗、提示的统一规范
5. [CONTRIBUTING.md](../CONTRIBUTING.md)：分支、提交、PR 检查
6. [RELEASE.md](../RELEASE.md)：版本号、测试、tag、发布、回滚

## 技术规格

`specs/` 下是当前有效的产品/技术规格，按能力分：

- 产品/技术总览：`specs/PRD.md`、`specs/TECH_DESIGN.md`、`specs/ADDENDUM.md`
- 时间轴与编辑：`specs/TIMELINE_REDESIGN.md`、`specs/INTERVAL_EDITING.md`、`specs/BROLL_SEGMENT_SUBTITLE_RULES.md`
- 字幕：`specs/SUBTITLE_STYLE_SYSTEM.md`、`specs/SUBTITLE_ANIMATION.md`、`specs/SUBTITLE_ACCEPTANCE.md`
- 检测/配镜/素材库：`specs/DETECTION.md`、`specs/MATCHING.md`、`specs/LIBRARY.md`
- 导出/特效：`specs/EXPORT.md`、`specs/FANCY_TEXT_AND_EFFECTS.md`

`reference/` 是外部格式/参数档案（剪映草稿、动画参数包），只作参考，不是现状依据。

## 能力手册

- [CACHING.md](CACHING.md)：代理/特效/花字缓存与清理
- [PREVIEW_ARCHITECTURE.md](PREVIEW_ARCHITECTURE.md)：预览链路、多档画质、JASSUB
- [INCREMENTAL_EDIT_DESIGN.md](INCREMENTAL_EDIT_DESIGN.md)：增量编辑
- [GPU_EFFECTS_HANDBOOK.md](GPU_EFFECTS_HANDBOOK.md)：GPU 特效能力与限制
- [HUAZI_HANDBOOK.md](HUAZI_HANDBOOK.md)：花字样式/动画/烘焙

## 维护规则

- 同一事实只写一处；代码 > `DECISIONS.md` > 规格/手册。
- 改行为时同步改对应文档和 `CHANGELOG.md`。
- 内部计划、审计、设计截图、过程记录不进本仓库。
