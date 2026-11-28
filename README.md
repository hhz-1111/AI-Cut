# AI-Cut

版本：**0.2.0**

口播视频自动剪辑工具：在已有口播成片里按帧替换空镜、重建/校对字幕、加音乐与图片。
不从零生成视频，只做覆盖式精修，成片总时长不变。

> **发布约定**：本仓库是去敏后的 Git 发布副本；**开发/测试在本机完整项目**。
> 本地 `pytest`、前端构建、真实浏览器/出片验收全部通过后，才把源码、测试、文档和公开素材同步到这里。
> 用户工程、素材库、临时验证文件、内部计划/审计/设计截图不在这里。

## 能力

| 能力 | 状态 |
| --- | --- |
| 帧级空镜替换（覆盖不改变总长） | ✅ |
| 字幕烧录、定位、独立字幕轨、按空镜可见性出片 | ✅ |
| 字幕动画/花字/字体样式 | ✅ |
| 预览（540/720/1080 多档、JASSUB、WebGL2 特效） | ✅ |
| 本地切镜头 + 语义配镜 + 素材库 | ✅ |
| 空镜区间重选素材时段（固定区间、只滑素材入点） | ✅ |
| 导出（工程尺寸/竖屏、NVENC/libx264） | ✅ |
| 数字人成片 | 部分能力（页面/任务/音色/气口链路已存在） |
| 脚本直出 | 未完成 |

## 环境要求

- Windows 10/11（项目脚本和编码链路以 Windows 为主）
- Python **3.11+**
- Node.js **22 LTS** + npm
- FFmpeg / FFprobe 在 `PATH` 中（或设置 `CUT_FFMPEG` / `CUT_FFPROBE`）
- 可选：NVIDIA GPU + NVENC（没有会自动回退 CPU）

## 快速开始

```powershell
git clone git@github.com:hhz-1111/AI-Cut.git
cd AI-Cut

py -3.11 -m venv .venv
.\.venv\Scripts\Activate.ps1
pip install -r requirements-dev.txt

Copy-Item config.example.json config/app.json

npm --prefix apps/web ci
npm --prefix apps/web run build

# 启动后端 + 打开浏览器（默认 http://127.0.0.1:8000）
.\启动.bat
```

不用 `启动.bat` 时：

```powershell
.\.venv\Scripts\python.exe -m uvicorn server.api.web:create_web_app `
  --factory --port 8000 --app-dir apps
```

前端开发：

```powershell
npm --prefix apps/web run dev
```

## 配置

- `config.example.json`：配置样板，复制成 `config/app.json` 后按本机修改。
- `config/projects.json`：项目/素材分类示例。按自己的业务改；不要提交真实客户/老师姓名。
- `config/style.json`：字幕样式，**不进版本库**；不建时用代码内实测默认值。
- `MIMO_API_KEY`：可选，多模态画面理解/配镜用；只从环境变量读，不写进仓库。
- 完整配置说明见 [config/README.md](config/README.md)。

## 测试

```powershell
# 不跑 ffmpeg 的快速测试
.\scripts\check.ps1

# 或分开跑
$env:PYTHONPATH = "apps;tests"
.\.venv\Scripts\python.exe -m pytest -m "not render" -q
.\.venv\Scripts\python.exe -m pytest -m render -q
```

## 目录

```
apps/server/       FastAPI 后端：api / domain / infra
apps/web/          React + Vite 前端
tests/             单元、接口、真实工程回归测试
assets/            运行必需公开素材（开源字体、特效资源）
config/            配置样板与分类示例
scripts/           检查、打包、发布、维护脚本
docs/              架构、决策、规范、时间轴/字幕/渲染/主链路
packaging/         安装包构建
```

## 文档

- [docs/INDEX.md](docs/INDEX.md)：文档入口
- [docs/ARCHITECTURE.md](docs/ARCHITECTURE.md)：分层、模块职责、改哪里
- [docs/DECISIONS.md](docs/DECISIONS.md)：已定案的产品/技术结论
- [docs/TIMELINE.md](docs/TIMELINE.md)：时间轴、区间、重选素材时段
- [docs/SUBTITLE.md](docs/SUBTITLE.md)：字幕独立轨、识别、可见性、导出
- [docs/PIPELINE.md](docs/PIPELINE.md)：素材→分析→配镜→精修→出片
- [docs/RENDER.md](docs/RENDER.md)：预览、渲染、缓存
- [docs/DIGITAL_HUMAN.md](docs/DIGITAL_HUMAN.md)：数字人链路
- [docs/UI_STANDARD.md](docs/UI_STANDARD.md)：前端组件/样式规范
- [CONTRIBUTING.md](CONTRIBUTING.md)：开发、提交、分支规范
- [RELEASE.md](RELEASE.md)：版本号、检查、打标签、发布流程
- [CHANGELOG.md](CHANGELOG.md)：版本变更

## 素材与授权

- 默认字体/思源黑体为 **Apache 2.0**（`SourceHanSansCN-Heavy.otf`、`_思源黑体...Bold.otf`）。
- OPPO Sans 五档按 OPPO 自身授权使用；对外分发前确认授权。
- 字由（HelloFont）商用字体**不随仓库分发**；需要时放在 `assets/fonts/HelloFont/`，仅限本机/已授权环境使用。
- 仓库不含角标/警示语；需要时把自己的透明 PNG 放进 `assets/overlays/`，并在 `config/app.json` 里登记。

## 已知限制

- 只做覆盖式换空镜，成片总时长不变。
- 空镜区间重选时段 v1 只选素材起点，不做完整入出点/慢放/批量分配。
- 所有路径以帧为单位；不要用秒做中间计算。
- 详细限制和默认开关见 [docs/DECISIONS.md](docs/DECISIONS.md)。
