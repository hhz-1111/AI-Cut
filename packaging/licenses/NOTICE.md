# 第三方软件与素材声明

本目录随 Cut 安装包一起分发。公司内部使用，**不要对外发布**。

## FFmpeg（GPL v3）

- 文件：`runtime\ffmpeg\ffmpeg.exe`、`ffprobe.exe`
- 版本：FFmpeg 9.0.2 full_build（[gyan.dev](https://www.gyan.dev/ffmpeg/builds/)）
- 许可：**GNU GPL v3**，全文见同目录 `GPL-3.0.txt`；构建说明见 `runtime\ffmpeg\licenses\README.txt`
- 对应源码：
  - FFmpeg 源码：<https://ffmpeg.org/download.html>
  - 该构建的源码/补丁说明：<https://www.gyan.dev/ffmpeg/builds/#git>
- 你可以用自己编译的 FFmpeg 替换 `runtime\ffmpeg\ffmpeg.exe` / `ffprobe.exe`，
  只要保留这五个滤镜/编码器：`ass`、`overlay`、`sidechaincompress`、`h264_nvenc`、`libx264`；
  另外 GPU 特效需要 **`libplacebo`**（full build 才有），缺它时 GPU 出片会失败。
  程序不限制替换，也不校验二进制签名。

## 字体

| 文件 | 许可 | 说明 |
| --- | --- | --- |
| `assets\fonts\SourceHanSansCN-Heavy.otf`（界面叫「特黑体」） | SIL Open Font License 1.1 | Adobe 思源黑体；全文见 `OFL-1.1.txt` |
| `assets\fonts\_思源黑体SourceHanSansCN-Bold.otf`（「思源黑体」） | SIL Open Font License 1.1 | 同上 |
| `assets\fonts\OPPOSANS-H.TTF`（「OPPO Sans H」） | 按 OPPO Sans 自身授权 | 仅公司内部使用；对外分发前需确认 OPPO 授权条款 |

**没有打进包的**：`assets/fonts/HelloFont/` 那 8 款「字由」商用授权字体（约 98MB），
按授权不能对外分发，安装包里已剔除；老工程里如果引用过它们，会退回系统字体。

## 剪映素材（仅内部使用，不得外发）

下列文件是从剪映效果包导出的原版素材，版权归剪映/原权利人：

- `assets\anim_effects\gold.zip`、`gold_mask.zip`、`snow.zip`（金粉/冰雪序列帧）
- `assets\anim_previews\gold.png`、`snow.png`（动画面板预览条）
- `workspace\assets\jianying_textures\huazi\*.png`（3 张花字贴图）

仅供公司内部使用。若要对外发布，请换成自制素材，或用 `scripts/anim/`、`scripts/huazi/`
里的脚本从本机剪映缓存重新导入（原始脚本在源码仓库，不在安装包里）。

## 示例品牌 LOGO / 警示语

`assets\overlays\*.png` 是公司品牌素材，仅内部使用。

## Python 依赖

安装包内 `runtime\python` 分发了以下第三方库，各自许可见其 `dist-info`，均为常见的
MIT / BSD / Apache-2.0 / PSF 许可：

fastapi、starlette、pydantic、pydantic-core、uvicorn、anyio、h11、click、idna、
python-multipart、typing-extensions、typing-inspection、annotated-types、annotated-doc、
numpy、opencv-python-headless、scenedetect、tqdm、platformdirs、colorama、packaging。

## 安装器

安装包由 [Inno Setup](https://jrsoftware.org/isinfo.php) 7 生成。
