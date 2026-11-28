# 数字人成片（当前代码范围）

> 旧 PRD 说“数字人一期不做”已过期。代码里已有页面、任务、音色/形象/气口/空镜/成片链路；
> 具体能力以路由、页面和测试为准。

## 1. 页面

- `pages/DigitalHumanPage.tsx`：任务列表/项目/成片入口。
- `pages/DigitalHumanCreatePage.tsx`：形象、音色、文案、口播音频、气口、AI 空镜。
- 组件：`apps/web/src/components/digital/`。

## 2. 数据与任务

- 任务存储：`infra/digital_human/store.py`；接口：`api/routes_digital_human.py`。
- 任务状态：创建 → 音色/音频 → 音色确认 → 文案/气口 → 空镜 → 生成/轮询 → 成片。
- 音频：`infra/digital_human/audio_edit.py`；气口 VAD：`vad.py`、`domain/digital_human/breath.py`。
- 音色/形象：飞影 `hifly.py`/`hifly_voice.py`，Fish `fish.py`；封面 `cover.py`。
- 文案转写/排布：`domain/digital_human/transcript.py`、`placement.py`、`plan_prompt.py`；
  接口 `routes_digital_human_broll.py`。

## 3. 与普通工程的关系

- 数字人最终也落到时间轴/渲染；字幕是整轨文案，**不套普通空镜的可见性过滤**
  （`Timeline.is_digital_human` / `meta.digital_task_id`）。
- 空镜区间、入点、字幕独立轨等规则仍适用；普通编辑器可打开数字人工程继续修。
- 导出走同一套 `routes_export` / `render`。

## 4. 配置

| 环境变量 | 用途 |
| --- | --- |
| `HIFLY_API_KEY` | 飞影音色/视频 |
| `FISH_API_KEY` | Fish 音色 |
| `MIMO_API_KEY` | 文案/配镜多模态能力 |

## 5. 常改位置

| 要改 | 文件 |
| --- | --- |
| 任务/接口 | `api/routes_digital_human*.py` |
| 存储 | `infra/digital_human/store.py` |
| 音色/形象 | `infra/digital_human/{hifly,fish,cover}*.py` |
| 气口 | `domain/digital_human/breath.py`、`infra/digital_human/vad.py` |
| 文案/空镜排布 | `domain/digital_human/{transcript,placement,plan_prompt}.py` |
| 页面 | `apps/web/src/pages/DigitalHuman*.tsx`、`components/digital/` |

## 6. 边界

- 外部音色/视频依赖第三方服务，未配 key 时明确提示不可用，不伪造。
- 具体任务字段/状态以 `schemas` 和路由实现为准；旧 PRD/计划文档不再作为依据。
