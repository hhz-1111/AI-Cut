# 贡献规范

## 1. 分支

| 分支 | 用途 |
| --- | --- |
| `main` | 可发布代码。只接受 PR，不直接提交 |
| `feat/<短名>` | 新功能 |
| `fix/<短名>` | Bug 修复 |
| `chore/<短名>` | 构建、依赖、文档、重构 |
| `hotfix/<版本>` | 线上紧急修复，验收后合回 `main` |

一个分支只做一件事。不要在一个 PR 里混字幕、区间、导出三类改动。

**本地先测，通过再同步 Git。** 本机完整项目负责开发/运行/真实浏览器验收；
本仓库是去敏后的发布副本，只放源码、测试、公开素材和现行文档。
不要把用户工程、内部计划、设计截图、未授权字体带进来；也不要用本仓库反灌本地。

日常顺序：

1. 在本地完整项目改代码、补测试；
2. 跑 `scripts/check.ps1`，再按需跑 `pytest -m render` 和真实浏览器/出片验收；
3. 全部通过后，把本次源码/测试/文档同步到发布仓库；
4. 在发布仓库提交、打 tag、推送。**本地不通过不推送。**

## 2. 提交信息

统一使用 Conventional Commits，**中文描述**：

```
<type>(<scope>): <一句话>

<可选的正文：为什么改、影响范围>
```

常用 type：

- `feat` 新功能
- `fix` 修复
- `refactor` 重构（不改行为）
- `test` 测试
- `docs` 文档
- `chore` 构建/依赖/杂项
- `release` 发版

示例：

```
fix(editor): 重选时段确认后缩略图不从新入点取帧
feat(subtitle): 字幕行支持来源和稳定 id
release: v0.2.0
```

**一个提交只解决一个可描述的问题。** 不写“杂项”“修复一些问题”。

## 3. 提交前必须做

```powershell
# 1. 确认工作区只包含本需求的改动
git status

# 2. 跑测试 + 构建
.\scripts\check.ps1

# 3. 涉及前端交互的，必须在真实浏览器点一遍
#    涉及渲染/导出/帧号的，必须抽帧对比或看 render plan
```

检查脚本会跑：

- `pytest -m "not render"`（快速测试）
- `npm --prefix apps/web run build`（TypeScript + Vite）

发版或改渲染链路时，还要跑 `pytest -m render` 和真实导出验收。

## 4. 代码规则

完整规则见 [AGENTS.md](AGENTS.md)。最低要求：

- 文件 ≤ 400 行（单组件 `.tsx` ≤ 450 行），函数 ≤ 40 行（hook ≤ 80 行）；
- 内部时间一律 int 帧；秒只在 UI/FFmpeg 边界换算；
- 空镜区间是半开区间 `[start_frame, end_frame)`；
- 总时长不变，音轨不重算；
- 领域层不直接依赖基础设施实现；
- 报错写给人看，不写 `ffmpeg exited with code 1`。

## 5. PR 检查清单

- [ ] 改动范围单一，没有夹带无关格式化/重命名
- [ ] `.\scripts\check.ps1` 通过
- [ ] 新行为有测试；修 Bug 有回归用例
- [ ] 涉及 UI 的附真实点击截图/录屏
- [ ] 涉及帧/渲染的附前后抽帧或 render plan
- [ ] 更新 `CHANGELOG.md`（用户可见行为变化）
- [ ] 没有提交 `workspace/`、`.scratch/`、`config/app.json`、`config/style.json`、`node_modules/`、`dist/`
- [ ] 没有提交未授权的字体/素材
- [ ] 文档与实际行为同步

## 6. 什么不能进仓库

- 用户工程、上传素材、成片、缓存、日志
- `.scratch/`、临时验证脚本、调试截图
- 本机配置 `config/app.json`、`config/style.json`、`config/styles/`
- `node_modules/`、`apps/web/dist/`、`.venv/`、`__pycache__/`
- 字由（HelloFont）商用字体
- 未确认授权的第三方字体、品牌图、素材
- API Key、Token、密码、个人路径

## 7. 发版

见 [RELEASE.md](RELEASE.md)。发布前必须走完 `scripts/check.ps1` 和 `pytest -m render`；版本号、CHANGELOG、tag 三处一致。
