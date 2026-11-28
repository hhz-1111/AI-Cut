using System;
using System.Diagnostics;
using System.IO;
using System.Windows.Forms;

namespace CutLauncher
{
    /// <summary>托盘、浏览器、对话框这些“给人看”的东西。</summary>
    internal static class Ui
    {
        public static void RunTray(ServerHost host, Options options)
        {
            Application.EnableVisualStyles();
            Application.SetCompatibleTextRenderingDefault(false);
            Application.Run(new TrayApp(host, options));
        }

        public static void ShowError(string message)
        {
            CardDialogForm.ShowMessage("出错了", message);
        }

        /// <summary>气泡提示也自己画：系统气泡改不了样式，统一成前端 toast 卡片。</summary>
        public static void ShowToast(string title, string message, int milliseconds)
        {
            CardToastForm.ShowToast(title, message, milliseconds);
        }

        /// <summary>用 Edge/Chrome 的 --app 模式开，看起来像桌面软件；没有就退默认浏览器。</summary>
        public static void OpenInterface(string baseUrl)
        {
            string[] browsers = new string[]
            {
                Path.Combine(Environment.GetFolderPath(Environment.SpecialFolder.ProgramFilesX86),
                             @"Microsoft\Edge\Application\msedge.exe"),
                Path.Combine(Environment.GetFolderPath(Environment.SpecialFolder.ProgramFiles),
                             @"Microsoft\Edge\Application\msedge.exe"),
                Path.Combine(Environment.GetFolderPath(Environment.SpecialFolder.ProgramFilesX86),
                             @"Google\Chrome\Application\chrome.exe"),
                Path.Combine(Environment.GetFolderPath(Environment.SpecialFolder.ProgramFiles),
                             @"Google\Chrome\Application\chrome.exe")
            };
            for (int index = 0; index < browsers.Length; index++)
            {
                if (File.Exists(browsers[index]))
                {
                    try
                    {
                        Process.Start(browsers[index],
                            "--app=" + baseUrl + " --window-size=1500,980 --no-first-run");
                        return;
                    }
                    catch (Exception) { }
                }
            }
            try { Process.Start(baseUrl); }
            catch (Exception exc) { ShowError("打不开浏览器：" + exc.Message + "\n请手动打开 " + baseUrl); }
        }

        /// <summary>用户又双击了一次：把浏览器指到已经在跑的那个实例。</summary>
        public static void OpenRunningInstance(Options options)
        {
            for (int attempt = 0; attempt < 16; attempt++)
            {
                int port = ReadPort();
                if (port > 0 && ServerHost.IsHealthy(port))
                {
                    if (!options.NoBrowser) { OpenInterface("http://127.0.0.1:" + port); }
                    return;
                }
                System.Threading.Thread.Sleep(250);
            }
            if (options.NoBrowser) { return; }
            CardDialogForm.ShowMessage("Cut 已经在运行",
                "Cut 已经在运行，但没找到它的端口。\n请先在托盘图标上点「退出」，再重新打开。");
        }

        private static int ReadPort()
        {
            if (!File.Exists(Paths.PortFile)) { return 0; }
            try
            {
                int port;
                if (int.TryParse(File.ReadAllText(Paths.PortFile).Trim(), out port)) { return port; }
            }
            catch (IOException) { }
            return 0;
        }
    }

    internal sealed class TrayApp : ApplicationContext
    {
        private readonly NotifyIcon _icon;
        private readonly ServerHost _host;
        private readonly Timer _windowTimer;
        private bool _sawAppWindow;
        private bool _exiting;
        private CloseHintForm _hint;
        private TrayMenuForm _menu;

        public TrayApp(ServerHost host, Options options)
        {
            _host = host;
            _icon = new NotifyIcon();
            _icon.Icon = LoadAppIcon();
            _icon.Text = "Cut 口播视频翻新";
            _icon.DoubleClick += delegate { Ui.OpenInterface(_host.BaseUrl); };
            _icon.MouseUp += delegate(object sender, MouseEventArgs args)
            {
                if (args.Button == MouseButtons.Right) { ShowTrayMenu(); }
            };
            _icon.Visible = true;
            ShowWelcomeToast();

            // 界面窗口是 Edge/Chrome 的独立进程，关了不会通知我们，只能按标题轮询：
            // 看到过窗口、后来又没了 = 用户把页面关了。服务照跑，托盘常驻，提示一句。
            _windowTimer = new Timer();
            _windowTimer.Interval = 1200;
            _windowTimer.Tick += delegate { CheckAppWindow(); };
            _windowTimer.Start();
        }

        /// <summary>托盘图标就用 Cut.exe 内嵌那张，和桌面/任务栏保持同一套。</summary>
        private static System.Drawing.Icon LoadAppIcon()
        {
            try
            {
                System.Drawing.Icon icon = System.Drawing.Icon.ExtractAssociatedIcon(
                    System.Windows.Forms.Application.ExecutablePath);
                if (icon != null) { return icon; }
            }
            catch (Exception) { }
            return System.Drawing.SystemIcons.Application;
        }

        /// <summary>右键托盘：弹自己画的无边框菜单（按前端样式），不用系统原生菜单。</summary>
        private void ShowTrayMenu()
        {
            if (_menu != null && !_menu.IsDisposed && _menu.Visible)
            {
                _menu.Close();
                return;
            }
            _menu = new TrayMenuForm(
                delegate { Ui.OpenInterface(_host.BaseUrl); },
                delegate { OpenFolder(Paths.Workspace); },
                delegate { OpenLog(); },
                delegate { Exit(); });
            _menu.FormClosed += delegate { _menu = null; };
            _menu.ShowAt(Cursor.Position);
        }

        private void CheckAppWindow()
        {
            if (_exiting) { return; }
            if (AppWindow.IsOpen())
            {
                _sawAppWindow = true;
                return;
            }
            if (!_sawAppWindow) { return; }
            _sawAppWindow = false;
            ShowCloseHint();
        }

        private void ShowCloseHint()
        {
            if (_hint != null && !_hint.IsDisposed)
            {
                _hint.Activate();
                return;
            }
            _hint = new CloseHintForm();
            _hint.FormClosed += delegate { _hint = null; };
            _hint.Show();
            _hint.Activate();
        }

        private void ShowWelcomeToast()
        {
            try
            {
                string hint = HasKey()
                    ? "Cut 已在后台运行，双击图标打开界面。"
                    : "还差一步：打开界面后点左下角「设置」填 AI key，分析功能才能用。";
                Ui.ShowToast("Cut", hint, 6000);
            }
            catch (Exception) { }
        }

        private static bool HasKey()
        {
            string env = Environment.GetEnvironmentVariable("MIMO_API_KEY");
            if (!string.IsNullOrEmpty(env)) { return true; }
            string settings = Path.Combine(Paths.Workspace, "settings.json");
            try { return File.Exists(settings) && File.ReadAllText(settings).Contains("vision_api_key"); }
            catch (IOException) { return false; }
        }

        private static void OpenFolder(string folder)
        {
            try
            {
                Directory.CreateDirectory(folder);
                Process.Start("explorer.exe", "\"" + folder + "\"");
            }
            catch (Exception exc) { Ui.ShowError("打不开目录：" + exc.Message); }
        }

        private void OpenLog()
        {
            try
            {
                if (File.Exists(Paths.ServerLog)) { Process.Start("notepad.exe", Paths.ServerLog); }
                else { Ui.ShowError("还没有日志：服务还没起过？"); }
            }
            catch (Exception exc) { Ui.ShowError("打不开日志：" + exc.Message); }
        }

        private void Exit()
        {
            _exiting = true;
            _windowTimer.Stop();
            if (_hint != null && !_hint.IsDisposed) { _hint.Close(); }
            if (_menu != null && !_menu.IsDisposed) { _menu.Close(); }
            _icon.Visible = false;
            _icon.Dispose();
            AppWindow.CloseAll();
            _host.Stop();
            ExitThread();
        }
    }

    /// <summary>
    /// 关窗口后的提示：服务还在托盘里跑，只是窗口没了。
    /// 样式照前端设计变量画（tokens.css）：白卡片、20px 圆角、右上角 ✕、
    /// 整宽深色「确认」，不显示 Windows 标题栏。不引依赖，纯 WinForms 自绘。
    /// </summary>
    internal sealed class CloseHintForm : Form
    {
        private const int CardRadius = 20;
        private static readonly System.Drawing.Color Ink = System.Drawing.Color.FromArgb(23, 24, 28);
        private static readonly System.Drawing.Color Ink3 = System.Drawing.Color.FromArgb(135, 142, 157);
        private static readonly System.Drawing.Color Ink2 = System.Drawing.Color.FromArgb(69, 75, 88);
        private static readonly System.Drawing.Color Dark = System.Drawing.Color.FromArgb(17, 18, 22);

        public CloseHintForm()
        {
            Text = "Cut";
            FormBorderStyle = FormBorderStyle.None;
            ShowInTaskbar = false;
            TopMost = true;
            StartPosition = FormStartPosition.CenterScreen;
            ClientSize = new System.Drawing.Size(460, 200);
            BackColor = System.Drawing.Color.White;
            DoubleBuffered = true;
            ApplyRoundedRegion();

            Label close = new Label();
            close.Text = "✕";
            close.Font = new System.Drawing.Font("Microsoft YaHei UI", 10f);
            close.ForeColor = Ink3;
            close.TextAlign = System.Drawing.ContentAlignment.MiddleCenter;
            close.Bounds = new System.Drawing.Rectangle(ClientSize.Width - 50, 12, 34, 34);
            close.Cursor = Cursors.Hand;
            close.Click += delegate { Close(); };
            close.MouseEnter += delegate { close.ForeColor = Ink2; };
            close.MouseLeave += delegate { close.ForeColor = Ink3; };

            Label message = new Label();
            message.Text = "正在运行的任务不会中断，可在系统托盘\n中重新打开窗口";
            message.Font = new System.Drawing.Font("Microsoft YaHei UI", 10.5f);
            message.ForeColor = Ink;
            message.AutoSize = false;
            message.TextAlign = System.Drawing.ContentAlignment.MiddleLeft;
            message.Bounds = new System.Drawing.Rectangle(30, 46, 340, 64);

            CardButton confirm = new CardButton();
            confirm.Text = "确认";
            confirm.Font = new System.Drawing.Font("Microsoft YaHei UI", 10.5f);
            confirm.Bounds = new System.Drawing.Rectangle(24, 132, ClientSize.Width - 48, 48);
            confirm.BaseColor = Dark;
            confirm.HoverColor = System.Drawing.Color.FromArgb(26, 28, 34);
            confirm.ForeColor = System.Drawing.Color.White;
            confirm.Radius = 14;
            confirm.Click += delegate { Close(); };

            Controls.Add(message);
            Controls.Add(confirm);
            Controls.Add(close);
        }

        /// <summary>无边框窗口默认是直角，这里裁成前端卡片的 20px 圆角。</summary>
        private void ApplyRoundedRegion()
        {
            using (System.Drawing.Drawing2D.GraphicsPath path = RoundedPath(
                       new System.Drawing.Rectangle(0, 0, ClientSize.Width, ClientSize.Height),
                       CardRadius))
            {
                Region = new System.Drawing.Region(path);
            }
        }

        /// <summary>系统给无边框窗口补一层淡阴影，看起来像浮在桌面上的卡片。</summary>
        protected override CreateParams CreateParams
        {
            get
            {
                CreateParams parameters = base.CreateParams;
                parameters.ClassStyle |= 0x00020000; // CS_DROPSHADOW
                return parameters;
            }
        }

        internal static System.Drawing.Drawing2D.GraphicsPath RoundedPath(
            System.Drawing.Rectangle bounds, int radius)
        {
            int diameter = radius * 2;
            System.Drawing.Drawing2D.GraphicsPath path = new System.Drawing.Drawing2D.GraphicsPath();
            path.AddArc(bounds.X, bounds.Y, diameter, diameter, 180, 90);
            path.AddArc(bounds.Right - diameter, bounds.Y, diameter, diameter, 270, 90);
            path.AddArc(bounds.Right - diameter, bounds.Bottom - diameter, diameter, diameter, 0, 90);
            path.AddArc(bounds.X, bounds.Bottom - diameter, diameter, diameter, 90, 90);
            path.CloseFigure();
            return path;
        }
    }

    /// <summary>前端风格的按钮：圆角、深色底、悬停微亮，纯自绘。</summary>
    internal sealed class CardButton : Button
    {
        public System.Drawing.Color BaseColor = System.Drawing.Color.FromArgb(17, 18, 22);
        public System.Drawing.Color HoverColor = System.Drawing.Color.FromArgb(26, 28, 34);
        public int Radius = 12;
        private bool _hover;

        public CardButton()
        {
            FlatStyle = FlatStyle.Flat;
            FlatAppearance.BorderSize = 0;
            SetStyle(ControlStyles.UserPaint | ControlStyles.AllPaintingInWmPaint
                     | ControlStyles.OptimizedDoubleBuffer, true);
        }

        protected override void OnMouseEnter(EventArgs e)
        {
            _hover = true;
            Invalidate();
            base.OnMouseEnter(e);
        }

        protected override void OnMouseLeave(EventArgs e)
        {
            _hover = false;
            Invalidate();
            base.OnMouseLeave(e);
        }

        protected override void OnPaint(PaintEventArgs e)
        {
            e.Graphics.SmoothingMode = System.Drawing.Drawing2D.SmoothingMode.AntiAlias;
            System.Drawing.Rectangle bounds = new System.Drawing.Rectangle(
                0, 0, Width - 1, Height - 1);
            using (System.Drawing.Drawing2D.GraphicsPath path =
                       CloseHintForm.RoundedPath(bounds, Radius))
            using (System.Drawing.SolidBrush brush =
                       new System.Drawing.SolidBrush(_hover ? HoverColor : BaseColor))
            {
                e.Graphics.FillPath(brush, path);
            }
            TextRenderer.DrawText(e.Graphics, Text, Font, ClientRectangle, ForeColor,
                TextFormatFlags.HorizontalCenter | TextFormatFlags.VerticalCenter);
        }
    }

    /// <summary>托盘右键菜单：自己画的无边框卡片，按前端样式（白底、14px 圆角、悬停圆角高亮）。</summary>
    internal sealed class TrayMenuForm : Form
    {
        private const int CardWidth = 214;
        private const int RowHeight = 40;
        private const int SidePadding = 6;
        private const int CardRadius = 14;
        private static readonly System.Drawing.Color Line = System.Drawing.Color.FromArgb(240, 241, 245);
        private static readonly System.Drawing.Color BrandSoft = System.Drawing.Color.FromArgb(255, 241, 236);
        private static readonly System.Drawing.Color Brand = System.Drawing.Color.FromArgb(239, 74, 38);

        public TrayMenuForm(EventHandler openInterface, EventHandler openFolder,
                            EventHandler openLog, EventHandler exit)
        {
            FormBorderStyle = FormBorderStyle.None;
            ShowInTaskbar = false;
            TopMost = true;
            StartPosition = FormStartPosition.Manual;
            BackColor = System.Drawing.Color.White;
            DoubleBuffered = true;

            int y = 6;
            y = AddRow("打开界面", y, openInterface,
                       System.Drawing.Color.Empty, System.Drawing.Color.Empty);
            y = AddRow("打开数据目录", y, openFolder,
                       System.Drawing.Color.Empty, System.Drawing.Color.Empty);
            y = AddRow("查看日志", y, openLog,
                       System.Drawing.Color.Empty, System.Drawing.Color.Empty);
            y += 4;
            Panel separator = new Panel();
            separator.Bounds = new System.Drawing.Rectangle(14, y, CardWidth - 28, 1);
            separator.BackColor = Line;
            Controls.Add(separator);
            y += 9;
            y = AddRow("退出 Cut", y, exit, BrandSoft, Brand);

            ClientSize = new System.Drawing.Size(CardWidth, y + 6);
            using (System.Drawing.Drawing2D.GraphicsPath path = CloseHintForm.RoundedPath(
                       new System.Drawing.Rectangle(0, 0, ClientSize.Width, ClientSize.Height),
                       CardRadius))
            {
                Region = new System.Drawing.Region(path);
            }
        }

        private int AddRow(string text, int y, EventHandler click,
                           System.Drawing.Color hoverBack, System.Drawing.Color hoverFore)
        {
            TrayMenuItem item = new TrayMenuItem(text, hoverBack, hoverFore);
            item.Bounds = new System.Drawing.Rectangle(SidePadding, y,
                CardWidth - SidePadding * 2, RowHeight);
            item.Click += click;
            Controls.Add(item);
            return y + RowHeight;
        }

        /// <summary>在鼠标位置弹出：优先在光标左上方，放不下就夹回屏幕工作区。</summary>
        public void ShowAt(System.Drawing.Point cursor)
        {
            System.Drawing.Rectangle area = Screen.FromPoint(cursor).WorkingArea;
            int x = cursor.X - ClientSize.Width + 10;
            int y = cursor.Y - ClientSize.Height - 10;
            if (x < area.Left) { x = area.Left + 8; }
            if (y < area.Top) { y = area.Top + 8; }
            if (x + ClientSize.Width > area.Right) { x = area.Right - ClientSize.Width - 8; }
            if (y + ClientSize.Height > area.Bottom) { y = area.Bottom - ClientSize.Height - 8; }
            Location = new System.Drawing.Point(x, y);
            Show();
            Activate();
        }

        protected override void OnDeactivate(EventArgs e)
        {
            base.OnDeactivate(e);
            Close();
        }

        protected override bool ProcessCmdKey(ref Message msg, Keys keyData)
        {
            if (keyData == Keys.Escape) { Close(); return true; }
            return base.ProcessCmdKey(ref msg, keyData);
        }

        protected override CreateParams CreateParams
        {
            get
            {
                CreateParams parameters = base.CreateParams;
                parameters.ClassStyle |= 0x00020000; // CS_DROPSHADOW
                return parameters;
            }
        }
    }

    /// <summary>菜单里的一行：悬停画浅灰圆角底，点击交给外面处理。</summary>
    internal sealed class TrayMenuItem : Control
    {
        private static readonly System.Drawing.Color Ink = System.Drawing.Color.FromArgb(23, 24, 28);
        private static readonly System.Drawing.Color DefaultHover = System.Drawing.Color.FromArgb(244, 245, 247);
        private readonly System.Drawing.Color _hoverBack;
        private readonly System.Drawing.Color _hoverFore;
        private bool _hover;

        public TrayMenuItem(string text, System.Drawing.Color hoverBack,
                            System.Drawing.Color hoverFore)
        {
            Text = text;
            ForeColor = Ink;
            Font = new System.Drawing.Font("Microsoft YaHei UI", 9.75f);
            Cursor = Cursors.Hand;
            BackColor = System.Drawing.Color.White;
            _hoverBack = hoverBack.IsEmpty ? DefaultHover : hoverBack;
            _hoverFore = hoverFore.IsEmpty ? Ink : hoverFore;
            SetStyle(ControlStyles.UserPaint | ControlStyles.AllPaintingInWmPaint
                     | ControlStyles.OptimizedDoubleBuffer, true);
        }

        protected override void OnMouseEnter(EventArgs e)
        {
            _hover = true;
            Invalidate();
            base.OnMouseEnter(e);
        }

        protected override void OnMouseLeave(EventArgs e)
        {
            _hover = false;
            Invalidate();
            base.OnMouseLeave(e);
        }

        protected override void OnPaint(PaintEventArgs e)
        {
            e.Graphics.SmoothingMode = System.Drawing.Drawing2D.SmoothingMode.AntiAlias;
            if (_hover)
            {
                using (System.Drawing.Drawing2D.GraphicsPath path = CloseHintForm.RoundedPath(
                           new System.Drawing.Rectangle(0, 0, Width, Height), 10))
                using (System.Drawing.SolidBrush brush = new System.Drawing.SolidBrush(_hoverBack))
                {
                    e.Graphics.FillPath(brush, path);
                }
            }
            System.Drawing.Rectangle textBounds = new System.Drawing.Rectangle(
                14, 0, Width - 14, Height);
            TextRenderer.DrawText(e.Graphics, Text, Font, textBounds,
                _hover ? _hoverFore : ForeColor,
                TextFormatFlags.Left | TextFormatFlags.VerticalCenter);
        }
    }

    /// <summary>前端风格提示弹窗：白卡片、20px 圆角、右上角 ✕、整宽深色「确认」。</summary>
    internal sealed class CardDialogForm : Form
    {
        private const int CardWidth = 460;
        private const int Radius = 20;
        private static readonly System.Drawing.Color Ink = System.Drawing.Color.FromArgb(23, 24, 28);
        private static readonly System.Drawing.Color Ink2 = System.Drawing.Color.FromArgb(69, 75, 88);
        private static readonly System.Drawing.Color Ink3 = System.Drawing.Color.FromArgb(135, 142, 157);
        private static readonly System.Drawing.Color Dark = System.Drawing.Color.FromArgb(17, 18, 22);

        internal CardDialogForm(string title, string message)
        {
            FormBorderStyle = FormBorderStyle.None;
            ShowInTaskbar = false;
            TopMost = true;
            StartPosition = FormStartPosition.CenterScreen;
            BackColor = System.Drawing.Color.White;
            DoubleBuffered = true;

            Label close = new Label();
            close.Text = "✕";
            close.Font = new System.Drawing.Font("Microsoft YaHei UI", 10f);
            close.ForeColor = Ink3;
            close.TextAlign = System.Drawing.ContentAlignment.MiddleCenter;
            close.Cursor = Cursors.Hand;
            close.Click += delegate { Close(); };
            close.MouseEnter += delegate { close.ForeColor = Ink2; };
            close.MouseLeave += delegate { close.ForeColor = Ink3; };

            int y = 26;
            if (!string.IsNullOrEmpty(title))
            {
                Label heading = new Label();
                heading.Text = title;
                heading.Font = new System.Drawing.Font("Microsoft YaHei UI", 13f,
                    System.Drawing.FontStyle.Bold);
                heading.ForeColor = Ink;
                heading.Bounds = new System.Drawing.Rectangle(30, y, CardWidth - 100, 30);
                Controls.Add(heading);
                y += 40;
            }

            System.Drawing.Font bodyFont = new System.Drawing.Font("Microsoft YaHei UI", 9.75f);
            int bodyWidth = CardWidth - 60;
            System.Drawing.Size measured = TextRenderer.MeasureText(message, bodyFont,
                new System.Drawing.Size(bodyWidth, int.MaxValue),
                TextFormatFlags.WordBreak | TextFormatFlags.NoPrefix);
            int bodyHeight = Math.Max(measured.Height, 24);
            Label body = new Label();
            body.Text = message;
            body.Font = bodyFont;
            body.ForeColor = Ink2;
            body.AutoSize = false;
            body.TextAlign = System.Drawing.ContentAlignment.TopLeft;
            body.Bounds = new System.Drawing.Rectangle(30, y, bodyWidth, bodyHeight);
            Controls.Add(body);
            y += bodyHeight + 24;

            CardButton confirm = new CardButton();
            confirm.Text = "确认";
            confirm.Font = new System.Drawing.Font("Microsoft YaHei UI", 10.5f);
            confirm.Bounds = new System.Drawing.Rectangle(24, y, CardWidth - 48, 48);
            confirm.BaseColor = Dark;
            confirm.HoverColor = System.Drawing.Color.FromArgb(26, 28, 34);
            confirm.ForeColor = System.Drawing.Color.White;
            confirm.Radius = 14;
            confirm.Click += delegate { Close(); };
            Controls.Add(confirm);
            y += 48 + 24;

            ClientSize = new System.Drawing.Size(CardWidth, y);
            close.Bounds = new System.Drawing.Rectangle(CardWidth - 50, 12, 34, 34);
            Controls.Add(close);
            using (System.Drawing.Drawing2D.GraphicsPath path = CloseHintForm.RoundedPath(
                       new System.Drawing.Rectangle(0, 0, ClientSize.Width, ClientSize.Height),
                       Radius))
            {
                Region = new System.Drawing.Region(path);
            }
        }

        public static void ShowMessage(string title, string message)
        {
            using (CardDialogForm dialog = new CardDialogForm(title, message))
            {
                dialog.ShowDialog();
            }
        }

        protected override CreateParams CreateParams
        {
            get
            {
                CreateParams parameters = base.CreateParams;
                parameters.ClassStyle |= 0x00020000; // CS_DROPSHADOW
                return parameters;
            }
        }
    }

    /// <summary>前端 toast 风格的启动提示：右下角小卡片，几秒后自动消失。</summary>
    internal sealed class CardToastForm : Form
    {
        private const int CardWidth = 360;
        private const int Radius = 16;
        private static readonly System.Drawing.Color Ink = System.Drawing.Color.FromArgb(23, 24, 28);
        private static readonly System.Drawing.Color Ink2 = System.Drawing.Color.FromArgb(69, 75, 88);
        private readonly Timer _timer;

        internal CardToastForm(string title, string message, int milliseconds)
        {
            FormBorderStyle = FormBorderStyle.None;
            ShowInTaskbar = false;
            TopMost = true;
            StartPosition = FormStartPosition.Manual;
            BackColor = System.Drawing.Color.White;
            DoubleBuffered = true;

            Label heading = new Label();
            heading.Text = title;
            heading.Font = new System.Drawing.Font("Microsoft YaHei UI", 10.5f,
                System.Drawing.FontStyle.Bold);
            heading.ForeColor = Ink;
            heading.AutoSize = false;
            heading.Bounds = new System.Drawing.Rectangle(22, 16, CardWidth - 44, 24);

            System.Drawing.Font bodyFont = new System.Drawing.Font("Microsoft YaHei UI", 9.75f);
            int bodyWidth = CardWidth - 44;
            System.Drawing.Size measured = TextRenderer.MeasureText(message, bodyFont,
                new System.Drawing.Size(bodyWidth, int.MaxValue),
                TextFormatFlags.WordBreak | TextFormatFlags.NoPrefix);
            Label body = new Label();
            body.Text = message;
            body.Font = bodyFont;
            body.ForeColor = Ink2;
            body.AutoSize = false;
            body.TextAlign = System.Drawing.ContentAlignment.TopLeft;
            body.Bounds = new System.Drawing.Rectangle(22, 46, bodyWidth,
                Math.Max(measured.Height, 22));

            Controls.Add(heading);
            Controls.Add(body);
            ClientSize = new System.Drawing.Size(CardWidth, 46 + body.Bounds.Height + 20);
            heading.Click += delegate { Close(); };
            body.Click += delegate { Close(); };
            Click += delegate { Close(); };
            using (System.Drawing.Drawing2D.GraphicsPath path = CloseHintForm.RoundedPath(
                       new System.Drawing.Rectangle(0, 0, ClientSize.Width, ClientSize.Height),
                       Radius))
            {
                Region = new System.Drawing.Region(path);
            }
            PositionBottomRight();

            _timer = new Timer();
            _timer.Interval = Math.Max(milliseconds, 2000);
            _timer.Tick += delegate
            {
                _timer.Stop();
                Close();
            };
            _timer.Start();
        }

        private void PositionBottomRight()
        {
            System.Drawing.Rectangle area = Screen.PrimaryScreen.WorkingArea;
            Location = new System.Drawing.Point(
                area.Right - ClientSize.Width - 24,
                area.Bottom - ClientSize.Height - 24);
        }

        public static void ShowToast(string title, string message, int milliseconds)
        {
            new CardToastForm(title, message, milliseconds).Show();
        }

        /// <summary>不抢焦点：开机时浏览器正在打开，提示卡不该把焦点抢走。</summary>
        protected override bool ShowWithoutActivation
        {
            get { return true; }
        }

        protected override CreateParams CreateParams
        {
            get
            {
                CreateParams parameters = base.CreateParams;
                parameters.ClassStyle |= 0x00020000; // CS_DROPSHADOW
                parameters.ExStyle |= 0x08000000; // WS_EX_NOACTIVATE
                return parameters;
            }
        }
    }
}
