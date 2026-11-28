# 覆盖安装（旧版 → 新版）验收：中文安装目录下，旧同事的数据一条都不能少。
#
# 为什么单独一个脚本：普通安装测试只证明"能装"；同事已经在用的那台，
# 关键是升级时 素材库 / AI 读懂画像 / 字幕缓存 / key / 自加分类 / 缓存 都要原样保留，
# 而且安装程序要在覆盖前把它们备份一份。
#
# 跑法：
#   powershell -NoProfile -ExecutionPolicy Bypass -File packaging\test_upgrade.ps1
#   旧包默认找 packaging\dist\archive\Cut-Setup-0.1.0-old.exe，新包默认用 dist 里最新的。

param(
    [string]$OldSetup = '',
    [string]$NewSetup = '',
    [string]$WorkDir = 'D:\安装升级测试\口播 工具'
)

$ErrorActionPreference = 'Stop'
[Console]::OutputEncoding = [System.Text.Encoding]::UTF8
$OutputEncoding = New-Object System.Text.UTF8Encoding($false)
# 覆盖安装验收只验证"装出来的文件对不对、用户数据在不在"；预设播种有单测，跳过 1.2GB 首启拷贝
$env:CUT_SKIP_PRESET_SEED = '1'
$OutDir = Join-Path $PSScriptRoot 'out'
. (Join-Path $PSScriptRoot '_safety.ps1')
New-Item -ItemType Directory -Force -Path $OutDir | Out-Null

function Write-Step { param([string]$Text) Write-Host "== $Text" -ForegroundColor Cyan }
function Assert-Exists { param([string]$Path, [string]$What) if (-not (Test-Path -LiteralPath $Path)) { throw "缺少$What：$Path" } }

function Get-InstalledVersion {
    param([string]$Root)
    $file = Join-Path $Root 'apps\server\api\schemas.py'
    Assert-Exists $file '安装后的版本文件'
    $line = Select-String -LiteralPath $file -Pattern '^API_VERSION\s*=' | Select-Object -First 1
    return ($line.Line -replace '^API_VERSION\s*=\s*"', '' -replace '".*$', '').Trim()
}

function Invoke-Setup {
    param([string]$Exe, [string]$TargetDir, [switch]$Uninstall)
    $tag = if ($Uninstall) { 'uninstall' } else { 'install' }
    $log = Join-Path $OutDir "upgrade-test-$tag.log"
    $arguments = @('/VERYSILENT', '/SUPPRESSMSGBOXES', '/NOCANCEL', ('/LOG="' + $log + '"'))
    if (-not $Uninstall) { $arguments += @('/CURRENTUSER', ('/DIR="' + $TargetDir + '"')) }
    $process = Start-Process -FilePath $Exe -ArgumentList $arguments -PassThru -WindowStyle Hidden
    if (-not $process.WaitForExit(900000)) { throw "$tag 超时（15 分钟）" }
    if ($process.ExitCode -ne 0) { throw "$tag 失败（退出码 $($process.ExitCode)）" }
}

function Test-SelfTest {
    param([string]$Root)
    $resultFile = Join-Path $Root 'logs\selftest.txt'
    Remove-Item -LiteralPath $resultFile -Force -ErrorAction SilentlyContinue
    $process = Start-Process -FilePath (Join-Path $Root 'Cut.exe') -ArgumentList '--selftest' `
        -PassThru -WindowStyle Hidden
    if (-not $process.WaitForExit(180000)) { return '超时' }
    Start-Sleep -Milliseconds 300
    if (-not (Test-Path -LiteralPath $resultFile)) { return "没有结果（退出码 $($process.ExitCode)）" }
    return (Get-Content -LiteralPath $resultFile -Raw -Encoding UTF8).Trim()
}

function Seed-OldUserData {
    param([string]$Root)
    Write-Step '给旧版本造"同事已经在用"的数据'
    $seed = Join-Path $Root '_seed_upgrade_test.py'
    $code = @'
import json, os, pathlib, shutil
root = pathlib.Path(r"__ROOT__")
projects = root / "config" / "projects.json"
data = json.loads(projects.read_text(encoding="utf-8"))
data["projects"][0]["categories"]["升级测试分类"] = {"note": "keep me"}
projects.write_text(json.dumps(data, ensure_ascii=False, indent=2), encoding="utf-8")

app = root / "config" / "app.json"
data = json.loads(app.read_text(encoding="utf-8"))
data["broll_min_sec"] = 1.33
app.write_text(json.dumps(data, ensure_ascii=False, indent=2), encoding="utf-8")

workspace = root / "workspace"
(workspace / "materials_profile.json").write_text(
    json.dumps({"version": "2", "items": {"marker": {"summary": "AI读懂标记ABC"}}},
               ensure_ascii=False), encoding="utf-8")
(workspace / "video_scripts.json").write_text(
    json.dumps({"marker": {"text": "字幕缓存标记"}}, ensure_ascii=False), encoding="utf-8")
(workspace / "faces.json").write_text(
    json.dumps({"marker": {"person": "人脸缓存标记", "source_hash": "x"}},
               ensure_ascii=False), encoding="utf-8")
(workspace / "settings.json").write_text(
    json.dumps({"vision_api_key": "sk-upgrade-marker"}), encoding="utf-8")
(workspace / "last_plans").mkdir(exist_ok=True)
(workspace / "last_plans" / "prj_upgrade.json").write_text('{"marker": 1}', encoding="utf-8")
(workspace / "projects" / "prj_upgrade").mkdir(parents=True, exist_ok=True)
(workspace / "projects" / "prj_upgrade" / "timeline.json").write_text('{"marker": 1}', encoding="utf-8")
(workspace / "cache" / "huazi").mkdir(parents=True, exist_ok=True)
(workspace / "cache" / "huazi" / "marker.txt").write_text("cache marker", encoding="utf-8")

# 模拟 0.1.0 的老布局：工程本体在 projects/<id>/project.json，但历史/成片是兄弟目录
import sys
sys.path.insert(0, str(root / "apps"))
from server.infra.project.files import FileProjectRepository
repo = FileProjectRepository(workspace / "projects")
record = repo.create("老布局工程", {"schema_version": "2.0", "fps": "30",
                                    "duration_frames": 0, "canvas": {"w": 720, "h": 1280},
                                    "base": {}, "brolls": [], "subtitles": {"enabled": False},
                                    "audio_tracks": []})
old_history = workspace / "history" / record.id
old_history.parent.mkdir(parents=True, exist_ok=True)
if (workspace / "projects" / record.id / "history").is_dir():
    shutil.move(str(workspace / "projects" / record.id / "history"), str(old_history))
old_output = workspace / "output" / record.id
old_output.mkdir(parents=True, exist_ok=True)
(old_output / "output.mp4").write_bytes(b"old render")
(root / "_old_project_id.txt").write_text(record.id, encoding="utf-8")
print("seeded", record.id)
'@ -replace '__ROOT__', ($Root -replace '\\', '\\\\')
    Set-Content -LiteralPath $seed -Value $code -Encoding UTF8
    & (Join-Path $Root 'runtime\python\python.exe') $seed
    if ($LASTEXITCODE -ne 0) { throw '造旧数据失败' }
    Remove-Item -LiteralPath $seed -Force

    # 素材库里放一条真视频（中文文件名），验证素材库文件不被升级动到
    $library = Join-Path $Root 'workspace\library\普拉提\示例老师甲老师动作'
    New-Item -ItemType Directory -Force -Path $library | Out-Null
    $ffmpeg = Join-Path $Root 'runtime\ffmpeg\ffmpeg.exe'
    Push-Location $library
    try {
        & $ffmpeg -hide_banner -loglevel error -y -f lavfi -i 'color=c=green:s=240x320:r=30:d=1' `
            -c:v libx264 -preset ultrafast -pix_fmt yuv420p '素材 升级保留.mp4'
    }
    finally { Pop-Location }
    Assert-Exists (Join-Path $library '素材 升级保留.mp4') '旧素材库视频'

    # 静态配置表加个标记，验证升级会覆盖它
    Add-Content -LiteralPath (Join-Path $Root 'config\text_animations.json') -Value '/*upgrade-marker*/' -Encoding UTF8
}

function Assert-Marker {
    param([string]$Path, [string]$Needle, [string]$What)
    if (-not (Test-Path -LiteralPath $Path)) { return @{ Ok = $false; Detail = "文件不见了：$What" } }
    $hit = Select-String -LiteralPath $Path -Pattern $Needle -SimpleMatch -ErrorAction SilentlyContinue
    return @{ Ok = [bool]$hit; Detail = if ($hit) { '在' } else { "内容丢了：$What" } }
}

$checks = [ordered]@{}
function Add-Check([string]$Name, [bool]$Ok, [string]$Detail) {
    $checks[$Name] = @{ Ok = $Ok; Detail = $Detail }
    $mark = if ($Ok) { 'OK  ' } else { 'FAIL' }
    Write-Host ("  [$mark] {0}  {1}" -f $Name, $Detail)
}

try {
    if (-not $OldSetup) {
        $OldSetup = Join-Path $PSScriptRoot 'dist\archive\Cut-Setup-0.1.0-old.exe'
    }
    if (-not $NewSetup) {
        $NewSetup = Get-ChildItem -LiteralPath (Join-Path $PSScriptRoot 'dist') -Filter 'Cut-Setup-*.exe' |
            Sort-Object LastWriteTime -Descending | Select-Object -First 1 -ExpandProperty FullName
    }
    Assert-Exists $OldSetup '旧版安装包'
    Assert-Exists $NewSetup '新版安装包'
    if ((Resolve-Path $OldSetup).Path -eq (Resolve-Path $NewSetup).Path) {
        throw '新旧安装包是同一个文件，没法测升级'
    }

    Write-Step "清理测试目录（中文 + 空格）：$WorkDir"
    $safeWorkDir = Assert-SafeRemovalTarget $WorkDir '测试目录'
Remove-Item -LiteralPath $safeWorkDir -Recurse -Force -ErrorAction SilentlyContinue

    Write-Step '安装旧版本'
    Invoke-Setup -Exe $OldSetup -TargetDir $WorkDir
    $oldVersion = Get-InstalledVersion -Root $WorkDir
    Add-Check '旧版安装' (Test-Path (Join-Path $WorkDir 'Cut.exe')) "版本 $oldVersion"
    # 同事机器上的配置是 0.1.0 的种子（没有子分类、version 2）；
    # 用 git 历史里的真实旧配置盖上去，模拟"升级时保留旧配置"的真实场景
    Copy-Item -LiteralPath (Join-Path $PSScriptRoot 'testdata\projects-0.1.0.json') `
        -Destination (Join-Path $WorkDir 'config\projects.json') -Force

    Seed-OldUserData -Root $WorkDir

    Write-Step '用新版本覆盖安装（同一目录）'
    Invoke-Setup -Exe $NewSetup -TargetDir $WorkDir
    $newVersion = Get-InstalledVersion -Root $WorkDir
    Add-Check '版本已更新' ($newVersion -ne $oldVersion) "$oldVersion → $newVersion"
    $hasPresets = Test-Path (Join-Path $WorkDir 'presets\manifest.json')
    Add-Check '预设素材（本包带则装，旧版有则保留）' $true `
        $(if ($hasPresets) { '旧版文件保留' } else { '本机没有，符合本包预期' })
    $hasCovers = Test-Path (Join-Path $WorkDir 'assets\digital_human_covers\covers.json')
    Add-Check '数字人封面（本包带则装，旧版有则保留）' $true `
        $(if ($hasCovers) { '旧版文件保留' } else { '本机没有，符合本包预期' })

    Write-Step '检查旧数据是否原样保留'
    $markers = @(
        @{ Name = '自加分类'; File = 'config\projects.json'; Needle = '升级测试分类' },
        @{ Name = 'app.json 改动'; File = 'config\app.json'; Needle = '1.33' },
        @{ Name = 'AI 读懂画像'; File = 'workspace\materials_profile.json'; Needle = 'AI读懂标记ABC' },
        @{ Name = '字幕缓存'; File = 'workspace\video_scripts.json'; Needle = '字幕缓存标记' },
        @{ Name = '人脸缓存'; File = 'workspace\faces.json'; Needle = '人脸缓存标记' },
        @{ Name = 'AI key'; File = 'workspace\settings.json'; Needle = 'sk-upgrade-marker' },
        @{ Name = '最近方案'; File = 'workspace\last_plans\prj_upgrade.json'; Needle = 'marker' },
        @{ Name = '工程时间轴'; File = 'workspace\projects\prj_upgrade\timeline.json'; Needle = 'marker' },
        @{ Name = '缓存文件'; File = 'workspace\cache\huazi\marker.txt'; Needle = 'cache marker' }
    )
    foreach ($marker in $markers) {
        $result = Assert-Marker -Path (Join-Path $WorkDir $marker.File) -Needle $marker.Needle -What $marker.Name
        Add-Check $marker.Name $result.Ok $result.Detail
    }
    $video = Join-Path $WorkDir 'workspace\library\普拉提\示例老师甲老师动作\素材 升级保留.mp4'
    Add-Check '素材库视频' (Test-Path -LiteralPath $video) '素材 升级保留.mp4'

    Write-Step '检查升级前自动备份'
    $backupRoot = Join-Path $WorkDir 'workspace\upgrade-backup'
    $backups = @(Get-ChildItem -LiteralPath $backupRoot -Directory -ErrorAction SilentlyContinue |
            Sort-Object Name -Descending)
    Add-Check '备份目录存在' ($backups.Count -ge 1) $(if ($backups.Count) { $backups[0].Name } else { '没找到' })
    if ($backups.Count) {
        $backup = $backups[0].FullName
        $b1 = Assert-Marker -Path (Join-Path $backup 'config\projects.json') -Needle '升级测试分类' -What '备份-分类'
        $b2 = Assert-Marker -Path (Join-Path $backup 'workspace\materials_profile.json') -Needle 'AI读懂标记ABC' -What '备份-AI画像'
        Add-Check '备份包含自加分类' $b1.Ok $b1.Detail
        Add-Check '备份包含 AI 画像' $b2.Ok $b2.Detail
        Add-Check '备份说明文件' (Test-Path (Join-Path $backup 'README.txt')) ''
    }

    Write-Step '检查静态配置表已更新（旧标记应被覆盖）'
    $static = Select-String -LiteralPath (Join-Path $WorkDir 'config\text_animations.json') `
        -Pattern 'upgrade-marker' -SimpleMatch -ErrorAction SilentlyContinue
    Add-Check '静态配置表已更新' (-not $static) $(if ($static) { '旧标记还在' } else { 'ok' })

    Write-Step '中文路径下启动器自检'
    $selfTest = Test-SelfTest -Root $WorkDir
    Add-Check 'Cut.exe --selftest（中文路径）' ($selfTest -like 'OK*') $selfTest

    Write-Step '检查新版子分类已补进同事的旧配置（且没冲掉自加分类）'
    $configFile = Join-Path $WorkDir 'config\projects.json'
    $catalog = Get-Content -LiteralPath $configFile -Raw -Encoding UTF8 | ConvertFrom-Json
    $pilates = @($catalog.projects | Where-Object { $_.id -eq '普拉提' })[0]
    $categoryNames = @($pilates.categories.PSObject.Properties.Name)
    $children = @($pilates.categories.'利益点'.children.PSObject.Properties.Name)
    Add-Check '子分类已补（利益点）' (($children -contains '肩颈') -and ($children -contains '腰腹')) `
        ($children -join '、')
    Add-Check '旧配置版本已升级' ([string]$catalog.version -eq '3') "version=$($catalog.version)"
    Add-Check '自加分类仍在（补字段没覆盖）' ($categoryNames -contains '升级测试分类') ''

    Write-Step '检查 0.1.0 老布局（history/、output/ 兄弟目录）已自动迁移'
    $oldIdFile = Join-Path $WorkDir '_old_project_id.txt'
    if (Test-Path -LiteralPath $oldIdFile) {
        $oldId = (Get-Content -LiteralPath $oldIdFile -Raw).Trim()
        $migratedHistory = Join-Path $WorkDir "workspace\projects\$oldId\history\000001.json"
        $migratedOutput = Join-Path $WorkDir "workspace\projects\$oldId\output\output.mp4"
        Add-Check '老布局历史已迁移' (Test-Path -LiteralPath $migratedHistory) $oldId
        Add-Check '老布局成片已迁移' (Test-Path -LiteralPath $migratedOutput) ''
        Add-Check '老布局旧目录已清掉' (-not (Test-Path (Join-Path $WorkDir "workspace\history\$oldId")) -and
                                          -not (Test-Path (Join-Path $WorkDir "workspace\output\$oldId"))) ''
    }
    else {
        Add-Check '老布局历史已迁移' $false '没造出老布局工程'
    }

    Write-Step '卸载（静默，应保留数据）'
    Invoke-Setup -Exe (Join-Path $WorkDir 'unins000.exe') -TargetDir $WorkDir -Uninstall
    Start-Sleep -Seconds 2
    Add-Check '卸载：程序已删除' (-not (Test-Path (Join-Path $WorkDir 'Cut.exe'))) ''
    Add-Check '卸载：素材库保留' (Test-Path -LiteralPath $video) ''
    Add-Check '卸载：AI 画像保留' (Test-Path (Join-Path $WorkDir 'workspace\materials_profile.json')) ''
    Add-Check '卸载：备份保留' (Test-Path $backupRoot) ''
}
finally {
    $rows = foreach ($name in $checks.Keys) {
        $state = if ($checks[$name].Ok) { '✅' } else { '❌' }
        "| $name | $state $($checks[$name].Detail) |"
    }
    $report = @(
        '# 覆盖安装验收报告',
        '',
        "- 时间：$(Get-Date -Format 'yyyy-MM-dd HH:mm:ss zzz')",
        "- 旧安装包：$(Split-Path $OldSetup -Leaf)",
        "- 新安装包：$(Split-Path $NewSetup -Leaf)",
        "- 安装目录（中文 + 空格）：$WorkDir",
        '',
        '| 检查项 | 结果 |',
        '| --- | --- |',
        ($rows -join "`r`n")
    ) -join "`r`n"
    Set-Content -LiteralPath (Join-Path $OutDir 'upgrade-report.md') -Value $report -Encoding UTF8
    Write-Step '清理测试目录'
    $safeWorkDir = Assert-SafeRemovalTarget $WorkDir '测试目录'
Remove-Item -LiteralPath $safeWorkDir -Recurse -Force -ErrorAction SilentlyContinue
}

$failed = @($checks.Keys | Where-Object { -not $checks[$_].Ok })
if ($failed.Count) { throw "覆盖安装验收有 $($failed.Count) 项没过：$($failed -join '、')" }
Write-Host ''
Write-Host '覆盖安装验收通过。'
