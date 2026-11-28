using System;
using System.Collections.Generic;
using System.Runtime.InteropServices;
using System.Text;

namespace CutLauncher
{
    /// <summary>
    /// 找「Cut 的界面窗口」用。启动器用 Edge/Chrome 的 --app 开界面，它是独立进程，
    /// 拿不到"用户点了关闭"的 .NET 事件，只能按窗口标题轮询：窗口没了 = 用户关了页面。
    /// 标题来自 apps/web/index.html 的 &lt;title&gt;（Cut · 口播视频翻新）。
    /// </summary>
    internal static class AppWindow
    {
        private const string TitleHint = "Cut · 口播视频翻新";
        private const uint WM_CLOSE = 0x0010;

        private delegate bool EnumProc(IntPtr hWnd, IntPtr lParam);

        [DllImport("user32.dll")]
        private static extern bool EnumWindows(EnumProc callback, IntPtr lParam);

        [DllImport("user32.dll", CharSet = CharSet.Unicode)]
        private static extern int GetWindowTextLength(IntPtr hWnd);

        [DllImport("user32.dll", CharSet = CharSet.Unicode)]
        private static extern int GetWindowText(IntPtr hWnd, StringBuilder text, int maxCount);

        [DllImport("user32.dll")]
        private static extern bool IsWindowVisible(IntPtr hWnd);

        [DllImport("user32.dll")]
        private static extern bool PostMessage(IntPtr hWnd, uint message, IntPtr wParam, IntPtr lParam);

        /// <summary>界面的窗口还开着吗（Edge --app 或普通浏览器标签都认，按标题包含判断）。</summary>
        public static bool IsOpen()
        {
            bool found = false;
            EnumWindows(delegate(IntPtr hWnd, IntPtr lParam)
            {
                if (!IsWindowVisible(hWnd)) { return true; }
                int length = GetWindowTextLength(hWnd);
                if (length <= 0) { return true; }
                StringBuilder text = new StringBuilder(length + 2);
                GetWindowText(hWnd, text, text.Capacity);
                if (text.ToString().IndexOf(TitleHint, StringComparison.Ordinal) >= 0)
                {
                    found = true;
                    return false;
                }
                return true;
            }, IntPtr.Zero);
            return found;
        }

        /// <summary>托盘退出时把界面窗口一起关掉，不然会留下一个打不开的页面。</summary>
        public static void CloseAll()
        {
            List<IntPtr> handles = new List<IntPtr>();
            EnumWindows(delegate(IntPtr hWnd, IntPtr lParam)
            {
                if (!IsWindowVisible(hWnd)) { return true; }
                int length = GetWindowTextLength(hWnd);
                if (length <= 0) { return true; }
                StringBuilder text = new StringBuilder(length + 2);
                GetWindowText(hWnd, text, text.Capacity);
                if (text.ToString().IndexOf(TitleHint, StringComparison.Ordinal) >= 0)
                {
                    handles.Add(hWnd);
                }
                return true;
            }, IntPtr.Zero);
            for (int index = 0; index < handles.Count; index++)
            {
                PostMessage(handles[index], WM_CLOSE, IntPtr.Zero, IntPtr.Zero);
            }
        }
    }
}
