"""调本机 Windows 的文件夹选择框。

为什么放在服务端：浏览器拿不到本机绝对路径（File System Access 只给句柄，
不给路径），而这个工具只在本机跑，所以由后端弹系统对话框、把绝对路径回给前端。
"""

import subprocess
import sys

#: 用户可能慢慢找目录，别急着掐。真弹不出来会很快报错。
TIMEOUT_SEC = 300

_SCRIPT = r"""
[Console]::OutputEncoding = [System.Text.Encoding]::UTF8
Add-Type -AssemblyName System.Windows.Forms
Add-Type -AssemblyName System.Drawing

# 浏览器全屏/置顶时，直接弹 FolderBrowserDialog 会被压在网页后面。
# 先建一个 TopMost 的隐藏宿主窗口，再把选择框挂在它下面 —— 选择框跟着置顶。
$owner = New-Object System.Windows.Forms.Form
$owner.Text = '选择文件夹'
$owner.TopMost = $true
$owner.ShowInTaskbar = $false
$owner.FormBorderStyle = [System.Windows.Forms.FormBorderStyle]::None
$owner.StartPosition = [System.Windows.Forms.FormStartPosition]::Manual
$owner.Location = New-Object System.Drawing.Point(-3000, -3000)
$owner.Size = New-Object System.Drawing.Size(1, 1)
$owner.Show()
$owner.Activate()

$dialog = New-Object System.Windows.Forms.FolderBrowserDialog
$dialog.Description = '选择成片保存到哪个文件夹'
$dialog.ShowNewFolderButton = $true
$result = $dialog.ShowDialog($owner)
$owner.Close()

if ($result -eq [System.Windows.Forms.DialogResult]::OK) {
  [Console]::Out.Write($dialog.SelectedPath)
}
"""


class FolderPickerUnavailable(RuntimeError):
    """这台机器弹不出文件夹选择框（不是 Windows 桌面 / PowerShell 起不来）。"""


def pick_folder() -> str | None:
    """弹系统文件夹选择框。用户取消返回 None；弹不出来抛 FolderPickerUnavailable。"""
    if sys.platform != "win32":
        raise FolderPickerUnavailable("文件夹选择框只支持 Windows 桌面")

    command = ["powershell", "-NoProfile", "-NonInteractive", "-STA",
               "-WindowStyle", "Hidden", "-Command", _SCRIPT]
    try:
        result = subprocess.run(command, capture_output=True, text=True,
                                encoding="utf-8", errors="replace",
                                timeout=TIMEOUT_SEC)
    except (OSError, subprocess.TimeoutExpired) as exc:
        raise FolderPickerUnavailable(f"打不开文件夹选择框：{exc}") from exc

    path = (result.stdout or "").strip()
    if not path:
        return None
    return path
