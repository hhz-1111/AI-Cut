<#
.SYNOPSIS
    清掉本机过程产物（渲染输出、浏览器 profile、打包中间物），只留能重建的东西。

.DESCRIPTION
    仓库能涨到 38GB，几乎全是验证/渲染/QA 的残余：
      · .scratch/upgrade/tmp    基准测试的渲染输出（每组都带一份 140MB 字体副本）
      · workspace/agent + _tmp  每次 QA 新开一个 Edge --user-data-dir，共 180+ 个
      · workspace/reports       一次性特效验证的成片和字体
      · packaging/stage+cache   打包中间物，重打时会重建
    这些目录已经在 .gitignore 里（/workspace/、/.scratch/、/packaging/stage|cache|dist/），
    删了不影响代码、工程数据、素材库和安装包产物（dist 保留，upgrade 验收要用旧包）。

    纯代码/数据一律不动：apps/、tests/、scripts/、docs/、config/、assets/、
    workspace/projects/、workspace/library/、workspace/output/、.venv/、.git/

    workspace/cache 下的产品缓存（代理/特效/花字）和开发调参垃圾**不在这里删**：
    跑 scripts\prune_caches.py（默认干跑，--apply 才删；开发垃圾加 --apply --dev-junk）。

.PARAMETER Execute
    不加就只统计（默认干跑），加上才真删。

.EXAMPLE
    powershell -NoProfile -ExecutionPolicy Bypass -File scripts\clean_local_junk.ps1
    powershell -NoProfile -ExecutionPolicy Bypass -File scripts\clean_local_junk.ps1 -Execute
#>
param(
    [switch]$Execute
)

$ErrorActionPreference = 'Stop'
[Console]::OutputEncoding = [System.Text.Encoding]::UTF8

$Root = Split-Path $PSScriptRoot -Parent

# 反斜杠锚定，防止 "C:\x\Cut2" 之类被误判成仓库内
$RootPrefix = $Root.TrimEnd('\') + '\'

# .scratch 里要留的小件：参考帧、参数/结果 json、几份 bench 报告、金粉基准帧。
# 其余全是渲染输出和浏览器 profile，删。
$ScratchKeep = @(
    'refs',
    'upgrade\effect_golden',
    'upgrade\gpu',
    'upgrade\*.md',
    'upgrade\*.json',
    'upgrade\*.txt',
    'upgrade\*.py'
)

# workspace 下要整个删的子目录（一次性验证/性能报告）
$ReportsDelete = @(
    'full_gold', 'full_snow', 'texture_overlay_test', 'perf-preview',
    'gpu_movie_frames', 'gpu_effect', 'gpu_gold_movie', 'gpu_movie_seq',
    'green_frames', 'gold_fit', 'gold_ref_black', 'fused_demo_bg', 'huazi'
)

function Get-PathSize {
    param([string]$Path)
    if (-not (Test-Path -LiteralPath $Path)) { return 0 }
    $item = Get-Item -LiteralPath $Path -Force
    if (-not $item.PSIsContainer) { return $item.Length }
    return (Get-ChildItem -LiteralPath $Path -Recurse -Force -File -ErrorAction SilentlyContinue |
            Measure-Object -Sum Length).Sum
}

function Assert-InRepo {
    param([string]$Path, [string]$What)
    $full = [System.IO.Path]::GetFullPath($Path)
    if (-not $full.StartsWith($RootPrefix, [StringComparison]::OrdinalIgnoreCase)) {
        throw "拒绝删除仓库外的东西（$What）：$full"
    }
    $guarded = @('apps', 'tests', 'scripts', 'docs', 'config', 'assets', '.venv', '.git', 'packaging\dist')
    foreach ($guard in $guarded) {
        $guardPath = [System.IO.Path]::GetFullPath((Join-Path $Root $guard))
        if ($full.StartsWith($guardPath + '\', [StringComparison]::OrdinalIgnoreCase) -or
            $full.Equals($guardPath, [StringComparison]::OrdinalIgnoreCase)) {
            throw "拒绝删除受保护目录（$What）：$full"
        }
    }
}

# 收集待删项：每个元素 = @{ Path; Why }
$targets = New-Object System.Collections.Generic.List[object]

function Add-Target {
    param([string]$Path, [string]$Why)
    if (Test-Path -LiteralPath $Path) {
        Assert-InRepo -Path $Path -What $Why
        $targets.Add([pscustomobject]@{ Path = $Path; Why = $Why })
    }
}

# 1) .scratch 里除了保留清单，其余顶层项全删
$scratch = Join-Path $Root '.scratch'
if (Test-Path -LiteralPath $scratch) {
    $keepTop = @('refs', 'upgrade')
    Get-ChildItem -LiteralPath $scratch -Force | Where-Object { $_.Name -notin $keepTop } |
        ForEach-Object { Add-Target $_.FullName 'scratch 临时验证' }
    $upgrade = Join-Path $scratch 'upgrade'
    if (Test-Path -LiteralPath $upgrade) {
        Get-ChildItem -LiteralPath $upgrade -Force | Where-Object {
            $_.Name -notin @('effect_golden', 'gpu') -and
            $_.Extension -notin @('.md', '.json', '.txt', '.py')
        } | ForEach-Object { Add-Target $_.FullName 'scratch\upgrade 渲染基准输出' }
    }
}

# 2) Edge/Chrome 用户数据目录：每次 QA 一个新的，纯垃圾
Get-ChildItem -LiteralPath (Join-Path $Root 'workspace\agent') -Directory -Force -ErrorAction SilentlyContinue |
    Where-Object { $_.Name -like 'edge-profile*' } |
    ForEach-Object { Add-Target $_.FullName 'Edge QA profile' }
Get-ChildItem -LiteralPath (Join-Path $Root 'workspace\_tmp') -Directory -Force -ErrorAction SilentlyContinue |
    Where-Object { $_.Name -like 'edge-*' } |
    ForEach-Object { Add-Target $_.FullName 'Edge QA profile' }
Add-Target (Join-Path $Root 'workspace\_tmp\old_output.mp4') '旧成片样本'
Add-Target (Join-Path $Root 'workspace\_tmp\old_output_yoga.mp4') '旧成片样本'

# 3) 一次性验证报告里的成片/字体/性能 trace
foreach ($name in $ReportsDelete) {
    Add-Target (Join-Path $Root "workspace\reports\$name") "验证报告 $name（成片+字体副本）"
}

# 4) 旧验收快照（_verify_*、cut_verify_*）
foreach ($item in Get-ChildItem -LiteralPath (Join-Path $Root 'workspace') -Directory -Force -ErrorAction SilentlyContinue |
                 Where-Object { $_.Name -like '_verify*' -or $_.Name -like 'cut_verify*' }) {
    Add-Target $item.FullName '旧验收快照'
}

# 5) 打包中间物（dist 保留：安装包产物 + test_upgrade 要用的旧包）
Add-Target (Join-Path $Root 'packaging\stage') '打包 stage（重打时全量重组）'
Add-Target (Join-Path $Root 'packaging\cache') '打包缓存（essentials ffmpeg 解压等）'
Add-Target (Join-Path $Root '.pytest_cache') 'pytest 缓存'

# 汇总
$rows = foreach ($target in $targets) {
    [pscustomobject]@{
        GB   = [math]::Round((Get-PathSize $target.Path) / 1GB, 2)
        What = $target.Why
        Path = $target.Path.Replace($RootPrefix, '')
    }
}
$rows | Sort-Object GB -Descending | Format-Table -AutoSize

$total = ($rows | Measure-Object -Sum GB).Sum
$before = (Get-PSDrive -Name ($Root.Substring(0, 1))).Free
Write-Host ''
Write-Host ("可清空间：{0} GB，共 {1} 项" -f [math]::Round($total, 2), $rows.Count)

if (-not $Execute) {
    Write-Host '只是统计，没删任何东西。加 -Execute 才真删。'
    return
}

foreach ($target in $targets) {
    Assert-InRepo -Path $target.Path -What $target.Why
    Remove-Item -LiteralPath $target.Path -Recurse -Force -ErrorAction SilentlyContinue
}
$after = (Get-PSDrive -Name ($Root.Substring(0, 1))).Free
Write-Host ("已清理，释放约 {0} GB；磁盘可用 {1} GB → {2} GB" -f `
    [math]::Round($total, 2), [math]::Round($before / 1GB, 1), [math]::Round($after / 1GB, 1))
