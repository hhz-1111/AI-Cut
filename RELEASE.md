# 发版流程

## 0. 日常更新（本地先测，通过再同步）

```powershell
# ① 本地完整项目：改代码 + 本地验收
git switch -c feat/<短名>
# 改代码、补测试
.\scripts\check.ps1
.\.venv\Scripts\python.exe -m pytest -m render -q     # 改渲染/导出时
# 真实浏览器/抽帧/出片验收（按改动范围）

# ② 本地全部通过后，把源码/测试/文档/公开素材同步到发布仓库
#    不要同步 workspace/、.scratch/、config/app.json、config/style.json、
#    assets/fonts/HelloFont/、assets/overlays/、内部计划/审计/截图

# ③ 发布仓库：再跑一次检查和构建
npm --prefix apps/web ci
.\scripts\check.ps1

git add <本次同步的文件>
git commit -m "feat(<scope>): <一句话>"
git push -u origin feat/<短名>
# 在 GitHub 开 PR，CI 通过、review 后合并到 main
```

合并后 `main` 就是可发布代码。准备发版时再走下面的版本号/标签流程。
**本地测试不通过不推送**；不要把本地完整历史强推到发布仓库。

## 1. 版本号

版本号固定三位 `MAJOR.MINOR.PATCH`，**补丁号只到 9，不进位成两位数**：

- `0.1.9` 之后直接 `0.2.0`，不允许 `0.1.10 / 0.1.11`；
- `0.9.9` 之后 `1.0.0`；
- **MAJOR**：不兼容的数据/接口变更（例如时间轴 schema 不兼容）
- **MINOR**：向后兼容的新功能
- **PATCH**：修复、文档、不影响兼容性的改动，最多到 9

版本号必须同时存在于：

1. `pyproject.toml` 的 `[project].version`
2. `apps/web/package.json` 的 `version`
3. `CHANGELOG.md` 的版本标题
4. Git tag：`vX.Y.Z`

用脚本统一改，不手改多处：

```powershell
.\scripts\release.ps1 -Version 0.2.0
```

## 2. 发布前检查

```powershell
# 工作区必须干净，且当前在 main
git status
git branch --show-current

# 全量测试（含真实渲染）
$env:PYTHONPATH = "apps;tests"
.\.venv\Scripts\python.exe -m pytest -q

# 前端构建
npm --prefix apps/web run build
```

还要人工确认：

- [ ] 真实浏览器点过本次改动的入口和关键回退路径
- [ ] 涉及帧/导出：抽帧对比或 render plan 证据
- [ ] 没有未授权字体/素材、没有密钥/个人路径
- [ ] `CHANGELOG.md` 已写清用户可见变化
- [ ] 数据库/时间轴 schema 变化有兼容说明（没有就写“无”）

## 3. 更新 CHANGELOG

在 `CHANGELOG.md` 顶部新增：

```markdown
## [0.2.0] - 2026-12-01

### 新增
- ...

### 修复
- ...

### 变更
- ...
```

只写**用户能感知**的变化，不写内部重构细节。

## 4. 提交、打标签、推送

```powershell
git add pyproject.toml apps/web/package.json CHANGELOG.md
git commit -m "release: v0.2.0"
git tag -a v0.2.0 -m "v0.2.0"
git push origin main
git push origin v0.2.0
```

或者直接：

```powershell
.\scripts\release.ps1 -Version 0.2.0
```

脚本会做：

1. 校验版本号和当前分支
2. 改 `pyproject.toml` / `apps/web/package.json`
3. 跑 `scripts/check.ps1`
4. 检查 `CHANGELOG.md` 是否已有该版本标题
5. 提交、打 tag、推送 `main` 和 tag

## 5. GitHub Release

标签推送后，在 GitHub 创建 Release：

- Tag：`vX.Y.Z`
- 标题：`vX.Y.Z`
- 说明：复制 `CHANGELOG.md` 对应段
- 不上传用户工程、成片、字体、密钥；需要分发的安装包另行确认授权

## 6. 回滚

发布后发现严重问题：

```powershell
# 回滚到上一个稳定 tag 的代码（新提交，不改历史）
git revert <问题提交>
git tag -a v0.2.1 -m "v0.2.1 回滚 ..."
git push origin main v0.2.1
```

**不要 force push `main`，不要删除已发布的 tag。** 紧急修复走 `hotfix/<版本>` 分支，验收后合并、按 PATCH 发版。

## 7. 纯净发布仓库规则

本仓库只放源码、测试、公开素材和文档。每次发布前确认：

- 没有 `workspace/`、`.scratch/`、`config/app.json`、`config/style.json`
- 没有 `node_modules/`、`apps/web/dist/`、`.venv/`
- 没有字由商用字体；OPPO Sans 按授权确认后再分发
- 没有内部计划/审计/设计截图/用户数据
- `config/projects.json` 是示例分类，没有真实客户/老师姓名

如果从本地完整项目同步，先跑本地 `scripts/check.ps1` 和真实验收，通过后再同步；
不要把本地完整历史强推到本仓库。
