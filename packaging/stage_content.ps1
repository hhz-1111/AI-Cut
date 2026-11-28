# 绿色版内容组装：拷程序 / 资源 / 配置 / workspace 种子 / 说明许可 / 启动脚本。
#
# 由 build_stage.ps1 点源引入（. .\stage_content.ps1），共用它的 $ProjectRoot 和 $WebDist。
# 拆出来是因为 build_stage.ps1 已经超过 400 行硬上限（AGENTS.md 二、2.2）。

function Copy-Rel {
    param([string]$SourceRoot, [string]$TargetRoot, [string[]]$Items, [switch]$Optional)
    foreach ($item in $Items) {
        $source = Join-Path $SourceRoot $item
        if (-not (Test-Path -LiteralPath $source)) {
            if ($Optional) { continue }
            throw "要打包的文件不存在：$source"
        }
        $target = Join-Path $TargetRoot $item
        $parent = Split-Path $target -Parent
        New-Item -ItemType Directory -Force -Path $parent | Out-Null
        Copy-Item -LiteralPath $source -Destination $target -Recurse -Force
    }
}

function Copy-App {
    param([string]$Stage)
    Write-Host '  拷后端源码和前端产物...'
    $apps = Join-Path $Stage 'apps'
    New-Item -ItemType Directory -Force -Path $apps | Out-Null
    Copy-Item -LiteralPath (Join-Path $ProjectRoot 'apps\server') -Destination $apps -Recurse -Force
    Get-ChildItem -LiteralPath (Join-Path $apps 'server') -Recurse -Directory -Filter '__pycache__' |
        Remove-Item -Recurse -Force -ErrorAction SilentlyContinue
    New-Item -ItemType Directory -Force -Path (Join-Path $apps 'web') | Out-Null
    Copy-Item -LiteralPath $WebDist -Destination (Join-Path $apps 'web\dist') -Recurse -Force
}

function Copy-Assets {
    param([string]$Stage)
    Write-Host '  拷资源（字体只带能对外分发的三款）...'
    $fontDir = Join-Path $Stage 'assets\fonts'
    New-Item -ItemType Directory -Force -Path $fontDir | Out-Null
    Copy-Rel -SourceRoot (Join-Path $ProjectRoot 'assets') -TargetRoot (Join-Path $Stage 'assets') `
        -Items @('fonts\SourceHanSansCN-Heavy.otf', 'fonts\OPPOSANS-H.TTF', 'fonts\README.md')
    Get-ChildItem -LiteralPath (Join-Path $ProjectRoot 'assets\fonts') -Filter '*SourceHanSansCN-Bold.otf' |
        ForEach-Object { Copy-Item -LiteralPath $_.FullName -Destination $fontDir -Force }
    Copy-Rel -SourceRoot (Join-Path $ProjectRoot 'assets') -TargetRoot (Join-Path $Stage 'assets') `
        -Items @('overlays', 'anim_effects', 'anim_previews')
}

function Copy-Config {
    param([string]$Stage)
    Write-Host '  拷配置（app.json 按样板生成）...'
    $configDir = Join-Path $Stage 'config'
    New-Item -ItemType Directory -Force -Path $configDir | Out-Null
    Copy-Rel -SourceRoot (Join-Path $ProjectRoot 'config') -TargetRoot $configDir `
        -Items @('projects.json', 'huazi_styles.json', 'text_animations.json', 'text_effects.json')
    Copy-Item -LiteralPath (Join-Path $ProjectRoot 'config.example.json') `
        -Destination (Join-Path $configDir 'app.json') -Force
    # 内置分类的"出厂版本"：升级安装不覆盖用户的 projects.json，启动时靠它补新字段（子分类）
    Copy-Item -LiteralPath (Join-Path $ProjectRoot 'config\projects.json') `
        -Destination (Join-Path $configDir 'projects.defaults.json') -Force
}

function New-WorkspaceSeed {
    param([string]$Stage)
    Write-Host '  建 workspace 种子（空目录 + 花字贴图）...'
    $workspace = Join-Path $Stage 'workspace'
    # 2026-11-14 起不再需要 models\（里面只放过角标模板，前贴检测已删除）
    foreach ($name in @('projects', 'output', 'cache', 'staging', 'trash', 'thumbs', 'asr',
                        'assets\jianying_textures\huazi', 'library')) {
        New-Item -ItemType Directory -Force -Path (Join-Path $workspace $name) | Out-Null
    }
    Copy-Rel -SourceRoot (Join-Path $ProjectRoot 'workspace') -TargetRoot $workspace `
        -Items @('assets\jianying_textures\huazi\huazi_red3d_gloss.png',
                 'assets\jianying_textures\huazi\huazi_orange_crack.png',
                 'assets\jianying_textures\huazi\huazi_crack_scratch.png')

    $catalog = Get-Content -LiteralPath (Join-Path $ProjectRoot 'config\projects.json') -Raw -Encoding UTF8 |
        ConvertFrom-Json
    foreach ($project in $catalog.projects) {
        $base = Join-Path $workspace "library\$($project.id)"
        New-Item -ItemType Directory -Force -Path $base | Out-Null
        foreach ($category in $project.categories.PSObject.Properties.Name) {
            New-Item -ItemType Directory -Force -Path (Join-Path $base $category) | Out-Null
        }
    }
}

function New-PresetSeed {
    param([string]$Stage)
    Write-Host '  采集登记过的空镜素材（算 sha256，约 1.28GB）...'
    $cache = Join-Path $ProjectRoot 'packaging\cache\presets'
    $python = Join-Path $ProjectRoot '.venv\Scripts\python.exe'
    # Python 输出被 PowerShell 接管时按 GBK 编码，中文日志会乱码；指定 UTF-8 才看得懂
    $env:PYTHONIOENCODING = 'utf-8'
    & $python (Join-Path $ProjectRoot 'scripts\harvest_library_presets.py') `
        --library (Join-Path $ProjectRoot 'workspace\library') `
        --projects (Join-Path $ProjectRoot 'config\projects.json') `
        --profiles (Join-Path $ProjectRoot 'workspace\materials_profile.json') `
        --out $cache
    if ($LASTEXITCODE -ne 0) { throw "采集空镜预设失败（退出码 $LASTEXITCODE）" }
    # 预设必须走"程序本体"那条 [Files] 规则：workspace 那条 onlyifdoesntexist 铺不进新分类
    $target = Join-Path $Stage 'presets'
    New-Item -ItemType Directory -Force -Path $target | Out-Null
    Copy-Item -Path (Join-Path $cache '*') -Destination $target -Recurse -Force
    $manifest = Get-Content -LiteralPath (Join-Path $target 'manifest.json') -Raw -Encoding UTF8 |
        ConvertFrom-Json
    Write-Host ("  预设素材 {0} 个 / {1} MB" -f @($manifest.items).Count, (Get-SizeMb $target))
}

function New-DigitalHumanCoverAssets {
    param([string]$Stage)
    $human = Join-Path $ProjectRoot 'workspace\digital_human'
    $source = Join-Path $human 'avatar_covers.json'
    if (-not (Test-Path -LiteralPath $source)) {
        Write-Host '  没有数字人封面，跳过'
        return
    }
    $target = Join-Path $Stage 'assets\digital_human_covers'
    $avatarDir = Join-Path $target 'avatars'
    New-Item -ItemType Directory -Force -Path $avatarDir | Out-Null
    $covers = Get-Content -LiteralPath $source -Raw -Encoding UTF8 | ConvertFrom-Json
    $kept = [ordered]@{}
    foreach ($cover in $covers.PSObject.Properties) {
        $file = Join-Path (Join-Path $human 'avatars') $cover.Value
        if (-not (Test-Path -LiteralPath $file)) { continue }
        Copy-Item -LiteralPath $file -Destination (Join-Path $avatarDir $cover.Value) -Force
        $kept[$cover.Name] = $cover.Value
    }
    # 版本 = 原始映射文件的 sha256 前 12 位：后端按它判断"这批封面合并过没有"
    $hash = (Get-FileHash -LiteralPath $source -Algorithm SHA256).Hash.Substring(0, 12).ToLower()
    $payload = [ordered]@{ version = $hash; covers = $kept } | ConvertTo-Json -Depth 4
    # 后端用 json.loads 读，带 BOM 会解析失败 → 必须写成 UTF-8 无 BOM
    [System.IO.File]::WriteAllText((Join-Path $target 'covers.json'), $payload,
        (New-Object System.Text.UTF8Encoding($false)))
    Write-Host "  数字人封面 $($kept.Count) 张"
}

function Copy-Docs {
    param([string]$Stage)
    Write-Host '  拷许可证（使用说明不再随安装包分发）...'
    $licenseDir = Join-Path $Stage 'licenses'
    New-Item -ItemType Directory -Force -Path $licenseDir | Out-Null
    Copy-Item -Path (Join-Path $ProjectRoot 'packaging\licenses\*') -Destination $licenseDir -Force
}

function New-StartBat {
    param([string]$Stage)
    $content = @'
@echo off
chcp 65001 >nul
cd /d "%~dp0"
set CUT_FFMPEG=%~dp0runtime\ffmpeg\ffmpeg.exe
set CUT_FFPROBE=%~dp0runtime\ffmpeg\ffprobe.exe
set PATH=%~dp0runtime\ffmpeg;%PATH%
if not exist "config\app.json" copy /y "config.example.json" "config\app.json" >nul 2>nul
start "" http://127.0.0.1:8000
runtime\python\python.exe -m uvicorn server.api.web:create_web_app --factory --port 8000 --app-dir apps
pause
'@
    Set-Content -LiteralPath (Join-Path $Stage '启动.bat') -Value $content -Encoding OEM
}

function Clear-RuntimeArtifacts {
    param([string]$Stage)
    # 冒烟测试会留下日志、花字缓存、__pycache__；这些都不该进安装包
    foreach ($name in @('logs', 'workspace\cache', 'workspace\staging',
                        'workspace\trash', 'workspace\thumbs', 'workspace\asr')) {
        $path = Join-Path $Stage $name
        Remove-Item -LiteralPath $path -Recurse -Force -ErrorAction SilentlyContinue
        New-Item -ItemType Directory -Force -Path $path | Out-Null
    }
    # 冒烟起服务时后端会把预设封面合并进 workspace\digital_human，那是运行时产物，也不该进安装包
    Remove-Item -LiteralPath (Join-Path $Stage 'workspace\digital_human') -Recurse -Force `
        -ErrorAction SilentlyContinue
    Get-ChildItem -LiteralPath (Join-Path $Stage 'apps') -Recurse -Directory -Filter '__pycache__' -ErrorAction SilentlyContinue |
        Remove-Item -Recurse -Force -ErrorAction SilentlyContinue
}

function Get-SizeMb {
    param([string]$Path)
    if (-not (Test-Path -LiteralPath $Path)) { return 0 }
    return [math]::Round(((Get-ChildItem -LiteralPath $Path -Recurse -File |
                    Measure-Object Length -Sum).Sum / 1MB), 1)
}
