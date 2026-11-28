using System;
using System.Diagnostics;
using System.IO;
using System.Net;
using System.Net.Sockets;
using System.Security.Cryptography;
using System.Text;
using System.Threading;

namespace CutLauncher
{
    /// <summary>包内所有固定路径。只认 exe 自己所在目录，不认“当前目录”。</summary>
    internal static class Paths
    {
        public static string Base;
        public static string Python;
        public static string Ffmpeg;
        public static string Ffprobe;
        public static string Apps;
        public static string Workspace;
        public static string Config;
        public static string Logs;
        public static string ServerLog;
        public static string LauncherLog;
        public static string SelfTestFile;
        public static string PortFile;
        public static string MutexName;

        public static void Init()
        {
            Base = AppDomain.CurrentDomain.BaseDirectory.TrimEnd('\\');
            Python = Path.Combine(Base, @"runtime\python\python.exe");
            Ffmpeg = Path.Combine(Base, @"runtime\ffmpeg\ffmpeg.exe");
            Ffprobe = Path.Combine(Base, @"runtime\ffmpeg\ffprobe.exe");
            Apps = Path.Combine(Base, "apps");
            Workspace = Path.Combine(Base, "workspace");
            Config = Path.Combine(Base, "config");
            Logs = Path.Combine(Base, "logs");
            ServerLog = Path.Combine(Logs, "server.log");
            LauncherLog = Path.Combine(Logs, "launcher.log");
            SelfTestFile = Path.Combine(Logs, "selftest.txt");
            PortFile = Path.Combine(Logs, "port.txt");
            MutexName = "CutLauncher_" + Hash(Base);
        }

        /// <summary>同一条安装路径只能开一个实例；用路径哈希做互斥名。</summary>
        private static string Hash(string text)
        {
            using (MD5 md5 = MD5.Create())
            {
                byte[] bytes = md5.ComputeHash(Encoding.UTF8.GetBytes(text.ToLowerInvariant()));
                StringBuilder builder = new StringBuilder();
                for (int index = 0; index < 8; index++) { builder.Append(bytes[index].ToString("x2")); }
                return builder.ToString();
            }
        }
    }

    /// <summary>最简单的日志：追加写、超过 8MB 轮转一次、从不抛异常影响主流程。</summary>
    internal static class LogWriter
    {
        private static readonly object Sync = new object();
        private static string _serverPath;
        private static string _launcherPath;

        public static void Init(string serverPath, string launcherPath)
        {
            _serverPath = serverPath;
            _launcherPath = launcherPath;
            try { Directory.CreateDirectory(Path.GetDirectoryName(serverPath)); }
            catch (IOException) { }
        }

        public static void Server(string line) { Write(_serverPath, line); }
        public static void Launcher(string line) { Write(_launcherPath, DateTime.Now.ToString("yyyy-MM-dd HH:mm:ss") + " " + line); }

        private static void Write(string path, string line)
        {
            if (string.IsNullOrEmpty(path) || line == null) { return; }
            lock (Sync)
            {
                try
                {
                    FileInfo info = new FileInfo(path);
                    if (info.Exists && info.Length > 8 * 1024 * 1024)
                    {
                        File.Delete(path + ".1");
                        File.Move(path, path + ".1");
                    }
                    File.AppendAllText(path, line + Environment.NewLine, Encoding.UTF8);
                }
                catch (IOException) { }
                catch (UnauthorizedAccessException) { }
            }
        }
    }

    /// <summary>托管 runtime\python 起的 uvicorn 子进程。</summary>
    internal sealed class ServerHost
    {
        private Process _process;

        public int Port { get; private set; }
        public string BaseUrl { get { return "http://127.0.0.1:" + Port; } }

        public void Start(int requestedPort)
        {
            EnsureConfig();
            Port = requestedPort > 0 ? requestedPort : FindFreePort(8000, 8020);
            ProcessStartInfo info = new ProcessStartInfo();
            info.FileName = Paths.Python;
            info.Arguments = "-m uvicorn server.api.web:create_web_app --factory --port "
                             + Port + " --app-dir apps";
            info.WorkingDirectory = Paths.Base;
            info.UseShellExecute = false;
            info.CreateNoWindow = true;
            info.RedirectStandardOutput = true;
            info.RedirectStandardError = true;
            info.StandardOutputEncoding = Encoding.UTF8;
            info.StandardErrorEncoding = Encoding.UTF8;
            info.EnvironmentVariables["CUT_FFMPEG"] = Paths.Ffmpeg;
            info.EnvironmentVariables["CUT_FFPROBE"] = Paths.Ffprobe;
            info.EnvironmentVariables["PYTHONUNBUFFERED"] = "1";
            info.EnvironmentVariables["PYTHONIOENCODING"] = "utf-8";
            info.EnvironmentVariables["PATH"] = Path.GetDirectoryName(Paths.Ffmpeg)
                                                + ";" + Environment.GetEnvironmentVariable("PATH");

            _process = new Process();
            _process.StartInfo = info;
            _process.EnableRaisingEvents = true;
            _process.OutputDataReceived += OnOutput;
            _process.ErrorDataReceived += OnOutput;
            _process.Exited += OnExited;
            _process.Start();
            _process.BeginOutputReadLine();
            _process.BeginErrorReadLine();
        }

        public bool WaitUntilReady(int seconds)
        {
            Stopwatch watch = Stopwatch.StartNew();
            while (watch.Elapsed.TotalSeconds < seconds)
            {
                if (_process == null || _process.HasExited) { return false; }
                if (Status("/api/system/health") == 200) { return true; }
                Thread.Sleep(250);
            }
            return false;
        }

        public int Status(string path)
        {
            return GetStatus(BaseUrl + path);
        }

        /// <summary>给"第二个实例"用：端口文件可能是上次强杀留下的，先确认真的活着。</summary>
        public static bool IsHealthy(int port)
        {
            return GetStatus("http://127.0.0.1:" + port + "/api/system/health") == 200;
        }

        private static int GetStatus(string url)
        {
            try
            {
                HttpWebRequest request = (HttpWebRequest)WebRequest.Create(url);
                request.Proxy = null;
                request.Timeout = 2000;
                request.ReadWriteTimeout = 2000;
                request.KeepAlive = false;
                using (HttpWebResponse response = (HttpWebResponse)request.GetResponse())
                {
                    return (int)response.StatusCode;
                }
            }
            catch (WebException exc)
            {
                if (exc.Response != null)
                {
                    int code = (int)((HttpWebResponse)exc.Response).StatusCode;
                    exc.Response.Close();
                    return code;
                }
                return 0;
            }
            catch (Exception) { return 0; }
        }

        /// <summary>停服务要连子进程一起停（渲染时 ffmpeg 是 python 的子进程）。</summary>
        public void Stop()
        {
            if (_process == null || _process.HasExited) { return; }
            int pid = _process.Id;
            try
            {
                ProcessStartInfo info = new ProcessStartInfo("taskkill", "/PID " + pid + " /T /F");
                info.UseShellExecute = false;
                info.CreateNoWindow = true;
                info.RedirectStandardOutput = true;
                using (Process kill = Process.Start(info))
                {
                    kill.WaitForExit(5000);
                }
            }
            catch (Exception) { }
            try
            {
                if (!_process.WaitForExit(3000)) { _process.Kill(); }
            }
            catch (Exception) { }
        }

        private void EnsureConfig()
        {
            string app = Path.Combine(Paths.Config, "app.json");
            string example = Path.Combine(Paths.Base, "config.example.json");
            if (!File.Exists(app) && File.Exists(example))
            {
                Directory.CreateDirectory(Paths.Config);
                File.Copy(example, app);
            }
        }

        private static int FindFreePort(int start, int end)
        {
            for (int port = start; port <= end; port++)
            {
                TcpListener listener = null;
                try
                {
                    listener = new TcpListener(IPAddress.Loopback, port);
                    listener.Start();
                    listener.Stop();
                    return port;
                }
                catch (SocketException) { }
                finally
                {
                    if (listener != null) { try { listener.Stop(); } catch (SocketException) { } }
                }
            }
            throw new InvalidOperationException("8000~8020 都被占用了，没法起服务");
        }

        private void OnOutput(object sender, DataReceivedEventArgs args)
        {
            if (args.Data != null) { LogWriter.Server(args.Data); }
        }

        private void OnExited(object sender, EventArgs args)
        {
            LogWriter.Launcher("服务进程已退出");
        }
    }
}
