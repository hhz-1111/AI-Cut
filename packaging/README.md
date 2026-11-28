# packaging · 打包

给维护者。命令都在仓库根目录执行。

## 一键出包

```powershell
# 绿色版：前端构建 + 测试 + 运行时 + FFmpeg + 启动器 + 冒烟
powershell -NoProfile -ExecutionPolicy Bypass -File packaging\build_stage.ps1

# 迭代时跳过慢步骤
powershell -NoProfile -ExecutionPolicy Bypass -File packaging\build_stage.ps1 -SkipTests -SkipFrontend

# 安装包（自动找/装 Inno Setup，产物 packaging\dist）
powershell -NoProfile -ExecutionPolicy Bypass -File packaging\build_installer.ps1
```

产物目录 `packaging/stage`、`packaging/dist`、`packaging/out`、`packaging/cache` 都不进版本库。

## 前置

- Windows 10/11 x64 + PowerShell 5.1（不需要 PowerShell 7）
- Node.js（构建前端）
- 项目 `.venv`（运行时依赖从它拷）
- 首次构建会下载 FFmpeg full build、7zr、Inno Setup；之后走 `packaging/cache`

## 脚本

| 文件 | 职责 |
| --- | --- |
| `build_stage.ps1` | 总装：前端 → 测试 → 组装 → 裁运行时 → FFmpeg → 启动器 → 冒烟 |
| `stage_content.ps1` | 拷程序/资源/配置/workspace 种子/说明 |
| `stage_runtime.ps1` | 拷 CPython、删无用目录、装运行依赖、import 自检 |
| `stage_ffmpeg.ps1` | 准备 FFmpeg full build，验证 libass/libplacebo/libx264/nvenc |
| `stage_launcher.ps1` | 编译 `launcher/*.cs` → `Cut.exe` |
| `build_installer.ps1` | 调 Inno Setup 出安装包 + 报告 |
| `test_installer.ps1` / `test_clean_env.ps1` / `test_upgrade.ps1` | 安装/干净环境/覆盖升级验收 |

## 硬约定

1. **不打包** `assets/fonts/HelloFont/`（字由商用授权，不能分发）。
2. 角标/警示语是业务素材；对外发布前确认授权。纯净仓库不含 `assets/overlays/`。
3. 安装/升级只补配置缺失项，不覆盖用户 `config/projects.json` 里自加的分类；
   用户 `workspace/` 卸载默认保留。
4. 版本号读 `pyproject.toml`；`schemas.py` 的 `API_VERSION` 同步。
5. 构建机没有预设素材时自动跳过，不报错。

## 已知坑

- PowerShell 5.1 读无 BOM UTF-8 会乱码；`.ps1` 保持 UTF-8 with BOM。
- 原生命令往 stderr 写一行会被当成异常，统一走 `Invoke-Quiet`。
- 安装路径避免盘符根目录/过长；`Start-Process -ArgumentList` 不会自动加引号。
- 安装包归档到 `packaging/dist/archive/` 后再做升级验收。
