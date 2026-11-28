# 删除前的安全守卫：拒绝盘符根、仓库根/上级、用户目录。
# 为什么单独一份：打包/验收脚本会 `Remove-Item -Recurse` 外部传入的路径，
# 传错一个参数就可能把仓库或整个盘删掉；统一在这里拦。
# 用法：`. "$PSScriptRoot\_safety.ps1"` 后 `$safe = Assert-SafeRemovalTarget $path '测试目录'`。

function Assert-SafeRemovalTarget {
    param(
        [Parameter(Mandatory = $true)][string]$Path,
        [string]$What = '目录'
    )
    if ([string]::IsNullOrWhiteSpace($Path)) {
        throw "拒绝删除：$What 路径为空"
    }
    $full = [System.IO.Path]::GetFullPath($Path).TrimEnd('\', '/')
    $drive = [System.IO.Path]::GetPathRoot($full).TrimEnd('\', '/')
    $project = [System.IO.Path]::GetFullPath((Split-Path $PSScriptRoot -Parent)).TrimEnd('\', '/')
    $profile = [System.IO.Path]::GetFullPath([Environment]::GetFolderPath('UserProfile')).TrimEnd('\', '/')

    if ($full -eq $drive) { throw "拒绝删除盘符根目录：$full" }
    if ($full -eq $project -or $project.StartsWith($full + '\')) {
        throw "拒绝删除仓库根或其上级：$full"
    }
    if ($full -eq $profile) { throw "拒绝删除用户主目录：$full" }
    if (($full -split '[\\/]' | Where-Object { $_ }).Count -lt 2) {
        throw "拒绝删除过浅的路径：$full"
    }
    return $full
}
