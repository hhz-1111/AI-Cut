# 文档入口

> 代码是唯一事实源。文档只做导航和已定案说明；和代码冲突时以代码为准，并回来改文档。

## 先看

1. [README](../README.md)：安装、启动、测试、目录
2. [AGENTS](../AGENTS.md)：协作/代码/架构硬规则（最高约定）
3. [ARCHITECTURE](ARCHITECTURE.md)：分层、模块职责、数据流、**改哪里**
4. [DECISIONS](DECISIONS.md)：产品/技术已定案与 no-go
5. [CONTRIBUTING](../CONTRIBUTING.md)：分支、提交、PR 检查
6. [RELEASE](../RELEASE.md)：版本、检查、tag、发布、回滚

## 按能力查

| 文档 | 内容 |
| --- | --- |
| [TIMELINE](TIMELINE.md) | 帧模型、时间轴结构、空镜区间、重选素材时段、撤销/写回 |
| [SUBTITLE](SUBTITLE.md) | 字幕数据/独立轨/识别/重建/可见性/预览/出片/SRT |
| [PIPELINE](PIPELINE.md) | 素材库 → 检测/配镜 → 精修 → 出片主链路 |
| [RENDER](RENDER.md) | 预览、FFmpeg 渲染、缓存、性能开关、no-go |
| [DIGITAL_HUMAN](DIGITAL_HUMAN.md) | 数字人页面/任务/音色/气口/空镜 |
| [UI_STANDARD](UI_STANDARD.md) | 前端样式/组件/命名/检查表 |

## 维护规则

- 同一事实只写一处；改行为时同步改对应文档和 `CHANGELOG.md`。
- 不保留历史计划/审计/设计截图/旧 PRD；需要追溯去旧内部仓库，不进本仓库。
- 文档里的文件路径必须能在仓库里找到；链接失效视为 bug。
