# 发版：改版本号 -> 检查 -> 提交 -> 打 tag -> 推送
param([Parameter(Mandatory = $true)][string]$Version)

$ErrorActionPreference = 'Stop'
$root = Split-Path -Parent $PSScriptRoot
Set-Location $root

if ($Version -notmatch '^\d+\.\d+\.\d+$') {
    throw "版本号必须是 MAJOR.MINOR.PATCH，例如 0.2.0"
}
$parts = $Version.Split('.')
if ([int]$parts[2] -ge 10) {
    throw "补丁号只到 9；0.1.9 之后直接 0.2.0，不要 0.1.10"
}
if (-not (Test-Path '.git')) {
    throw "当前目录不是 git 仓库"
}
if ((git status --porcelain)) {
    throw "工作区不干净，先提交或还原改动再发版"
}
if ((git branch --show-current) -ne 'main') {
    throw "发版必须在 main 分支"
}
if (-not (Test-Path 'CHANGELOG.md')) {
    throw "缺少 CHANGELOG.md"
}
$changelog = Get-Content 'CHANGELOG.md' -Raw -Encoding UTF8
if ($changelog -notmatch [regex]::Escape("## [$Version]")) {
    throw "CHANGELOG.md 里没有 ## [$Version] 段，先补变更记录"
}

# 版本号三处一致：pyproject / package.json / changelog
$pyproject = Get-Content 'pyproject.toml' -Raw -Encoding UTF8
$pyproject = $pyproject -replace '(?m)^version = "[^"]+"', "version = `"$Version`""
Set-Content 'pyproject.toml' $pyproject -Encoding UTF8 -NoNewline

$packagePath = 'apps\web\package.json'
$package = Get-Content $packagePath -Raw -Encoding UTF8 | ConvertFrom-Json
$package.version = $Version
$package | ConvertTo-Json -Depth 20 | Set-Content $packagePath -Encoding UTF8

$lockPath = 'apps\web\package-lock.json'
$lock = Get-Content $lockPath -Raw -Encoding UTF8 | ConvertFrom-Json
$lock.version = $Version
$rootPackage = $lock.packages.PSObject.Properties | Where-Object { $_.Name -eq '' }
if ($rootPackage) { $rootPackage.Value.version = $Version }
$lock | ConvertTo-Json -Depth 20 | Set-Content $lockPath -Encoding UTF8
Write-Host "版本号已改为 $Version"

& (Join-Path $PSScriptRoot 'check.ps1')

git add pyproject.toml apps/web/package.json apps/web/package-lock.json CHANGELOG.md
if (-not (git diff --cached --quiet)) {
    git commit -m "release: v$Version"
}
git tag -a "v$Version" -m "v$Version"
git push origin main
git push origin "v$Version"
Write-Host "已发布 v$Version"
