# config 目录

| 文件 | 进版本库 | 用途 |
| --- | --- | --- |
| `config.example.json`（根目录） | ✅ | 本机配置样板，复制成 `config/app.json` |
| `config/app.json` | ❌ | 本机路径/导出/检测/分段开关 |
| `config/style.json` | ❌ | 当前片的字幕样式（字号/位置/颜色/描边） |
| `config/projects.json` | ✅ | 项目/分类示例，按业务改；不要放真实客户数据 |
| `config/huazi_styles.json`、`text_animations.json`、`text_effects.json` | ✅ | 花字/动画/整行特效预设 |

## 字幕样式

`style.json` 不用手写，用脚本量：

```powershell
.venv\Scripts\python.exe scripts\measure_style.py "片子.mp4" 840 "这条字幕的文字"
```

不建 `style.json` 时用代码内实测默认值（`domain/subtitle/style_template.py`），不影响出片。
像素值是**原生画布口径**，不要手填 1080p 值。

## 字体

- 默认 `特黑体` = 思源黑体 Heavy（Apache 2.0）。
- 字体登记表：`apps/server/domain/subtitle/fonts.py`。
- 字由（HelloFont）商用字体不随纯净仓库分发；需要时放 `assets/fonts/HelloFont/`，仅限已授权环境。
- OPPO Sans 按 OPPO 自身授权使用。

## 多模态

- `MIMO_API_KEY` 只从环境变量读；用于画面理解/配镜/文案，不写进配置。
- 没有 key：相关功能明确报不可用，不假装成功。
- 检测/分段阈值（`broll_min_sec`、`broll_max_sec`、`style_probe`）以
  `apps/server/infra/config_defaults.py` 为准；规则见 `docs/PIPELINE.md`、`docs/DECISIONS.md`。
