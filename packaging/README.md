# packaging · 打包说明

给维护者看的。同事怎么用请看 `docs\使用说明.md`。

## 一、一键出包

```powershell
# 1) 组装绿色版（前端构建 + 全量测试 + 运行时 + FFmpeg + 启动器 + 冒烟）
powershell -NoProfile -ExecutionPolicy Bypass -File packaging\build_stage.ps1

# 迭代时跳过慢步骤
powershell -NoProfile -ExecutionPolicy Bypass -File packaging\build_stage.ps1 -SkipTests -SkipFrontend

# 2) 打安装包（自动找/装 Inno Setup，产物在 packaging\dist）
powershell -NoProfile -ExecutionPolicy Bypass -File packaging\build_installer.ps1
```

产物：

```
packaging\
├─ stage\                     绿色版（双击 Cut.exe 就能跑，也可整目录拷给别人）
├─ dist\Cut-Setup-0.1.0.exe   安装包
├─ dist\installer-report.md   安装包体积/SHA256/验证清单
├─ out\build-report.md        绿色版构建报告（冒烟结果都在这）
├─ cache\                     下载缓存（FFmpeg/7zr/Inno/安装包），不进版本库
└─ logs\                      每次构建的日志
```

## 二、前置条件

| 依赖 | 说明 |
| --- | --- |
| Windows 10/11 x64 + PowerShell 5.1 | 构建机（**不需要** PowerShell 7） |
| Node.js | 只用于 `npm run build` 构建前端 |
| 项目 `.venv` | 运行依赖从 `.venv\Lib\site-packages` 拷 |
| Python 3.14 本体 | 默认从项目 `.venv` 的 `sys.base_prefix` 推导；换机器可用 `build_stage.ps1 -BasePython <目录>` 或 `stage_runtime.ps1 -BasePython <目录>` 覆盖 |
| 网络 | 首次下载 FFmpeg **full build**（约 80~120MB，带 libplacebo/Vulkan）、7zr、Inno Setup（~14MB）；之后走 `packaging\cache` |

## 三、目录里每个脚本干什么

| 文件 | 职责 |
| --- | --- |
| `build_stage.ps1` | 总装：前端 → 测试 → 组装 → 裁运行时 → FFmpeg → 编译启动器 → 冒烟 → 报告 |
| `stage_content.ps1` | 内容组装函数（拷程序/资源/配置/workspace 种子/说明/启动脚本），被 `build_stage.ps1` 点源引入 |
| `stage_runtime.ps1` | 拷 CPython 本体、删掉 Doc/tcl/全局包、塞入运行依赖、import 自检 |
| `stage_ffmpeg.ps1` | 默认 full build（带 libplacebo）；逐项真跑 libass/libplacebo/libx264/nvenc/sidechain |
| `stage_launcher.ps1` | 用系统自带 `csc.exe` 编译 `launcher\*.cs` → `Cut.exe` |
| `build_installer.ps1` | 找/装 ISCC，按 `installer\cut.iss` 出安装包 + 报告 |
| `launcher\*.cs` | 启动器源码（C# 5，单实例/挑端口/托盘/自绘菜单/日志/关窗口提示） |
| `installer\cut.iss` | Inno 安装脚本（按用户安装、升级前备份、卸载保留数据、覆盖安装不冲配置） |
| `test_installer.ps1` | 安装/覆盖安装/卸载自动验收（装到临时目录） |
| `test_clean_env.ps1` | 干净环境 + 中文安装路径验收（清 PATH/环境变量，真实出片） |
| `test_upgrade.ps1` | 旧版 → 新版覆盖安装验收（中文目录，检查素材库/AI 画像/缓存/key 全保留） |
| `docs\使用说明.md` | 使用说明（仓库内维护，**不再随安装包分发**） |
| `licenses\` | GPL 全文、OFL、第三方与素材声明（随包分发） |

## 四、打包时的硬约定

1. **不要**把 `assets/fonts/HelloFont/` 带进包（字由商用授权，只能内部用、不能分发）。
2. `assets/anim_effects`、花字贴图、公司 LOGO 是内部素材，安装包不要外发。
3. 配置文件的处理：
   - `config\app.json`、`config\projects.json`、`config\style.json`：安装时**只在不存在时写入**，覆盖安装不冲掉同事自己加的分类和量测样式；
   - 其余配置表：升级时覆盖（新预设要生效）。
4. 覆盖安装（升级）时：
   - 默认装回旧目录（`UsePreviousAppDir=yes`）；
   - 覆盖前把 `config\*.json`、`workspace\*.json`、`workspace\last_plans\*.json` 备份到
     `workspace\upgrade-backup\<时间>\`；
   - 用户手选了别的目录、而旧目录有数据时，向导会提示并默认拦住（静默安装不拦）。
5. 用户数据（`workspace\`）卸载默认保留，卸载器会问一句；静默卸载永不自动删。
6. 构建完会清空 `stage\logs` / 缓存 / `__pycache__`，不带测试日志给同事。
7. 版本号以 `pyproject.toml` 的 `version` 为准（构建脚本自动读取；`schemas.py` 的 `API_VERSION` 跟着改）。`cut.iss` 里只保留 `0.0.0-dev` 兜底，未传版本时不会静默打成旧版本。
8. 分类配置的升级迁移：
   - 构建时把仓库的 `config\projects.json` 另存成 `stage\config\projects.defaults.json`（出厂版本）；
   - 安装时只装这份 defaults，**不覆盖**用户的 `projects.json`；
   - 服务启动时 `infra/project/catalog_migrate.py` 比对 `version`，把新版新增字段（如子分类
     `children`）补进用户配置，用户自加分类/改过的说明不覆盖，删掉的分类不复活。
9. 预设素材（0.1.5 起）：
   - 空镜预设由 `scripts\harvest_library_presets.py` 从构建机的 `workspace\library` 采集
     （只收登记分类里的文件），装到包里 `presets\`；启动时 `infra/library_presets.py`
     按内容哈希播种进用户素材库：**同项目已有同内容就跳过**、同名不同内容加 `(2)`、
     用户删掉的预设不复活。首次启动要拷 1GB+，所以放后台线程。
   - 数字人封面由 `stage_content.ps1` 从 `workspace\digital_human` 采集成
     `assets\digital_human_covers\`；启动时合并进用户 `avatar_covers.json`，只补缺失 id。
   - 构建机没有素材/封面时这两块自动跳过，不报错。
10. 预设素材按需带：`build_stage.ps1 -NoPresets` 会跳过空镜预设和数字人封面。
    0.1.6 起用这个开关出包（0.1.5 已给老同事装过，避免安装包重复占 1.5GB）；新同事需要素材时去掉它重出。
11. 应用图标（0.1.8 起）：唯一图标源是 `packaging\icon\CUTLINE-Aurora.ico`（Aurora 主色）。
    - Cut.exe：`stage_launcher.ps1` 用 `csc /win32icon:` 内嵌；托盘图标从 exe 提取（`launcher\Ui.cs`）。
    - 安装/卸载程序：`installer\cut.iss` 的 `SetupIconFile`；桌面/开始菜单快捷方式跟 exe 走。
    - 网页/任务栏：`apps\web\public\` 下的 `favicon.ico`、`icon-*.png`、`manifest.webmanifest`；侧边栏品牌标记用 `icon-64.png`。
    - 换图标时直接替换这些文件（Aurora 的 ico/png 来自 `<图标源目录>`），不用改代码。
12. 同事自己再上传同内容素材：上传接口会算 sha256 并回 `duplicate_of`（界面提示"已有同内容"），
    但**目前不硬拦**（允许同一内容放不同项目/分类，配镜按项目隔离）。
11. 安装路径允许中文/空格；构建时会用目录联接做一次中文路径自检，安装包验收也用中文目录跑一遍。
10. 重打安装包前先把旧包归档到 `dist\archive\`，`test_upgrade.ps1` 要用它当"旧版本"
    （还会用 `testdata\projects-0.1.0.json` 模拟真正的老配置）。

## 五、已知坑（都踩过）

- **PowerShell 5.1 读无 BOM 的 UTF-8 脚本会乱码**，本目录的 `.ps1` 都存成 UTF-8 with BOM；
  用编辑器改完如果变回无 BOM，会因为中文字符串解析失败。
- `"s=$size:d=..."` 这种插值会被当成带作用域的变量名，写 `"${size}"`。
- Windows PowerShell 5.1 下原生命令往 stderr 写一行就会被当成异常，统一走
  `stage_ffmpeg.ps1` 里的 `Invoke-Quiet`。
- gyan.dev 下载慢（几十 KB/s）时可以用 `-LocalFfmpegDir` 先拿本机已装的 FFmpeg 出包，
  等 `packaging\cache\ffmpeg-release-full.7z` 下载完再重跑。
- 安装到 `C:\Program Files` 会因为配置要写安装目录而失败 —— 请保持按用户安装或装到可写目录
  （`%LOCALAPPDATA%\Programs\Cut` / `D:\Cut`）。
- `Start-Process -ArgumentList` **不会自动加引号**：带空格的路径要自己写成 `/DIR="D:\中文 路径\Cut"`，
  否则 Inno 会把参数从空格处拆开，静默装到 `D:\中文` 这种半截目录（踩过一次，`D:\中文` 里装了一整套）。
- 中文/空格的路径在启动器、Python、FFmpeg、Inno 里都实测可用；唯一历史上的坑是 `cv2.imread`
  （已改成 `np.fromfile + imdecode`，并加了构建时的中文路径自检 + `tests/test_logo_unicode.py`）。
- `build_stage.ps1` 曾经超过 400 行硬上限，已把组装函数拆到 `stage_content.ps1`；
  加功能时先看这个文件是不是又快撞线了。

## 六、验收顺序

1. `build_stage.ps1` 全绿（报告里 11 项冒烟全 ✅，含中文路径自检）；
2. `build_installer.ps1` 出 exe；
3. `test_installer.ps1`：静默安装 → `Cut.exe --selftest` → 模拟同事数据 →
   覆盖安装不冲配置 → 卸载保留 workspace（结果在 `out\installer-test-report.md`）；
4. `test_clean_env.ps1`：清空 PATH/PYTHON*/CUT_*/MIMO_API_KEY → 安装 → 自检 →
   造素材 → 走真实接口出片（字幕/空镜/BGM）→ 验帧数尺寸 → Defender 扫安装包 →
   卸载保留数据（结果在 `out\clean-env-report.md`）。用
   `-WorkDir 'D:\中文 路径\口播 工具'` 可以顺便验中文+空格路径；
5. `test_upgrade.ps1`：装旧版 → 造"同事数据"（素材库/AI 画像/字幕缓存/key/自加分类）
   → 新版覆盖安装 → 逐项验证保留 + 备份目录 → 卸载保留（结果在 `out\upgrade-report.md`，
   默认用中文+空格目录）；
6. 在另一台没装过 Python/Node/FFmpeg 的 Win10/11 机器上跑一遍第 4 步；
   本机 Defender 关闭时脚本会跳过扫描并注明，需要在开着 Defender 的机器上补扫一次。

> 安装包没有代码签名，同事第一次运行会看到 SmartScreen 提示：点「更多信息 → 仍要运行」。
> 这是预期行为（见 `docs\使用说明.md`）。
