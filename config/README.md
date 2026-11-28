# config 目录说明

## 两份配置

| 文件 | 进版本库吗 | 干什么 |
| --- | --- | --- |
| `app.json` | ❌ 不进 | 各人自己的路径（工程存哪、素材库在哪、成片放哪）。样板见根目录 `config.example.json` |
| `style.json` | ❌ 不进 | 字幕样式（字号/位置/颜色/描边）。样板见 `style.example.json` |

两份都是**本机配置**，不进版本库 —— 路径和量测结果都跟具体机子、具体片子有关。

## 字幕样式怎么来

`style.json` **不需要手写**，用脚本量出来：

```powershell
.venv\Scripts\python.exe scripts\measure_style.py "片子.mp4" 840 "这条字幕的文字"
```

第三个参数是**源片里的帧号**，挑一帧「字幕清晰、背景不花」的。
脚本会量出字号、位置、颜色、描边四项，写进 `config/style.json`，
出片时自动生效。

## 不建 style.json 会怎样

**不影响出片**，会用代码里那套实测默认值：

```
字号 94、位置 (366, 901)、颜色 #FFFFFF、描边 5.5px
```

这套是从样片（720×1280）上实测量出来的，见
`apps/server/domain/subtitle/style_template.py` 里的注释。
也就是说：**只有"换一条风格不同的片子"时才需要量一份新的。**

## 画布口径

`style.json` 里的像素值都是**原生画布口径**（也就是量测脚本读出来的那个数，
本项目的样片是 720×1280）。换算到 1080×1920 基准由 `StyleTemplate` 自己做，
所以别在配置里手填 1080p 的值。

## 字体

字体文件在 `assets/fonts/`，**进版本库**（Apache 2.0，允许分发）。
`style.json` 里的 `font` 字段填**好认的名字**（比如 `特黑体`），
代码会翻成 libass 认的内部家族名。可选项见
`apps/server/domain/subtitle/fonts.py`。

## ASR（MiMo 字幕校对，可选）

编辑器里的「ASR 校对字幕」用**小米 MiMo**：跟多模态检测**共用同一把 `MIMO_API_KEY`**，
不需要单独配 key。**没有这把 key 就用不了**，接口会明确报"不可用"，不会假装识别。

| 配置 | 来源 | 默认值 |
| --- | --- | --- |
| `MIMO_API_KEY` | 环境变量（检测和 ASR 共用） | 空 → 功能不可用 |
| `asr_base_url` | app.json / 环境变量 `CUT_ASR_BASE_URL` | `https://api.xiaomimimo.com/v1/chat/completions` |
| `asr_model` | app.json / 环境变量 `CUT_ASR_MODEL` | `mimo-v2.5-asr` |
| `asr_timeout_sec` | app.json / 环境变量 `CUT_ASR_TIMEOUT_SEC` | `120` |
| `broll_min_sec` | app.json | `1.2` — 自动配镜空镜段最短秒数（更短的相邻段会合并） |
| `broll_max_sec` | app.json | `4.5` — 合并后空镜段最长秒数 |
| `style_probe` | app.json | 空对象 — 自动量测字幕样式的阈值覆盖（见 `docs/SUBTITLE_ACCEPTANCE.md`） |

```powershell
# 配一把 key，检测和 ASR 都能用
setx MIMO_API_KEY "sk-..."
```

**注意 MiMo 的 ASR 只返回文字、没有时间戳**，所以它不是"整段识别生成字幕"，
而是**逐行校对**：拿现有字幕行（分析生成或导入 SRT 的）当时间锚点，
把每一行对应的那一小段音频送去识别，**只替换文字、保留起止时间**。

- 没有字幕行 → 422，提示先分析生成字幕或导入 SRT。
- 单行识别失败/没识别出文字 → 保留原文字，在返回的 `warnings` 里说明，不整批失败。
- 一次最多校对 60 行（防止逐行调用把平台限流打爆），剩下的行保持原样并提醒；
  每行之间会停 0.3 秒控制节奏。行多可以多点几次继续。
