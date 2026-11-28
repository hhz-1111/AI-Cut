using System;
using System.Diagnostics;
using System.IO;
using System.Threading;
using System.Windows.Forms;

namespace CutLauncher
{
    /// <summary>
    /// Cut 桌面启动器。
    ///
    /// 职责只有一个：让同事双击就能用，不用开黑窗口、不用懂端口、不用管 Python。
    ///   · 单实例：重复双击只是把浏览器再叫到前台；
    ///   · 自动挑空闲端口（前端全是相对路径，换端口不影响）；
    ///   · 把日志落到 logs\server.log，出问题能看；
    ///   · 托盘常驻，菜单里能打开界面 / 数据目录 / 日志 / 退出。
    /// </summary>
    static class Program
    {
        private static Mutex _mutex;

        [STAThread]
        private static void Main(string[] args)
        {
            Paths.Init();
            Options options = Options.Parse(args);

            bool createdNew;
            _mutex = new Mutex(true, Paths.MutexName, out createdNew);
            if (!createdNew)
            {
                Ui.OpenRunningInstance(options);
                return;
            }

            try
            {
                if (options.SelfTest)
                {
                    Environment.ExitCode = SelfTest(options) ? 0 : 1;
                    return;
                }
                RunNormal(options);
            }
            finally
            {
                try { _mutex.ReleaseMutex(); }
                catch (ApplicationException) { }
            }
        }

        private static void RunNormal(Options options)
        {
            LogWriter.Init(Paths.ServerLog, Paths.LauncherLog);
            Directory.CreateDirectory(Paths.Logs);
            ServerHost host = new ServerHost();
            try
            {
                try { File.Delete(Paths.PortFile); }
                catch (IOException) { }
                host.Start(options.Port);
                if (!host.WaitUntilReady(45))
                {
                    Ui.ShowError("Cut 服务没起来。\n\n日志：" + Paths.ServerLog);
                    host.Stop();
                    return;
                }
                File.WriteAllText(Paths.PortFile, host.Port.ToString());
                if (!options.NoBrowser)
                {
                    Ui.OpenInterface(host.BaseUrl);
                }
                LogWriter.Launcher("已启动：端口 " + host.Port);
                Ui.RunTray(host, options);
            }
            catch (Exception exc)
            {
                LogWriter.Launcher("启动失败：" + exc);
                Ui.ShowError("Cut 启动失败：" + exc.Message + "\n\n日志：" + Paths.ServerLog);
                host.Stop();
            }
            finally
            {
                try { File.Delete(Paths.PortFile); }
                catch (IOException) { }
            }
        }

        /// <summary>构建机上的自动自检：起服务、打健康检查、停掉，结果写文件。</summary>
        private static bool SelfTest(Options options)
        {
            Directory.CreateDirectory(Paths.Logs);
            LogWriter.Init(Paths.ServerLog, Paths.LauncherLog);
            ServerHost host = new ServerHost();
            bool ok = false;
            string detail;
            try
            {
                host.Start(options.Port);
                ok = host.WaitUntilReady(45)
                     && host.Status("/") == 200
                     && host.Status("/api/system/health") == 200;
                detail = "port=" + host.Port + " home=" + host.Status("/")
                         + " health=" + host.Status("/api/system/health");
            }
            catch (Exception exc)
            {
                detail = "exception=" + exc.GetType().Name + ":" + exc.Message;
            }
            finally
            {
                host.Stop();
            }
            File.WriteAllText(Paths.SelfTestFile, (ok ? "OK " : "FAIL ") + detail);
            return ok;
        }
    }

    internal sealed class Options
    {
        public int Port;
        public bool NoBrowser;
        public bool SelfTest;

        public static Options Parse(string[] args)
        {
            Options options = new Options();
            for (int index = 0; index < args.Length; index++)
            {
                switch (args[index])
                {
                    case "--no-browser":
                        options.NoBrowser = true;
                        break;
                    case "--selftest":
                        options.SelfTest = true;
                        break;
                    case "--port":
                        if (index + 1 < args.Length)
                        {
                            int port;
                            if (int.TryParse(args[index + 1], out port)) { options.Port = port; }
                            index++;
                        }
                        break;
                }
            }
            return options;
        }
    }
}
