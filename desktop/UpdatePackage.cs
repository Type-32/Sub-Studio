using System.Diagnostics;
using System.IO.Compression;
using System.Security.Cryptography;
using System.Text;
using System.Text.RegularExpressions;

namespace SubStudio;

internal static class UpdatePackage
{
    const string Prefix = ".substudio-update-";
    const string Owner = ".substudio-owner";
    const string Manifest = ".package-files";
    const string Exe = "SubStudio.exe";
    const string Helper = "Install.exe";
    const string StartupEvent = "SubStudio.Startup.";
    static EventWaitHandle? startup;
    internal static bool AwaitingStartup => startup != null;
    internal static readonly string Home = Path.TrimEndingDirectorySeparator(Path.GetFullPath(AppContext.BaseDirectory));
    static readonly string[] Required = [Exe, "Agent.cmd", "app/server.py", "app/agent.py", "app/installation.py",
        "app/studio.py", "app/renderer.py", "app/web/index.html", "app/web/studio.js", "app/runtime/python.exe",
        "app/campaign_import.py", "app/save_reader.py"];
    static readonly char[] Invalid = Path.GetInvalidFileNameChars();
    static readonly Regex Reserved = new(@"^(CON|PRN|AUX|NUL|CONIN\$|CONOUT\$|COM[1-9¹²³]|LPT[1-9¹²³]) *(?:\.|$)",
        RegexOptions.IgnoreCase | RegexOptions.CultureInvariant);

    static bool Linked(string path) => (File.GetAttributes(path) & FileAttributes.ReparsePoint) != 0;

    internal static bool RunsFrom(Process process, string executable) =>
        process.MainModule?.FileName is string file &&
        string.Equals(Path.GetFullPath(file), executable, StringComparison.OrdinalIgnoreCase);

    internal static bool Portable(string root) =>
        !File.Exists(Path.Combine(root, "server.py")) && !Directory.Exists(Path.Combine(root, ".git")) &&
        File.Exists(Path.Combine(root, Exe)) && File.Exists(Path.Combine(root, "Agent.cmd")) &&
        File.Exists(Path.Combine(root, "app/server.py")) && File.Exists(Path.Combine(root, "app/runtime/python.exe")) &&
        !Linked(root) && !Linked(Path.Combine(root, "app")) && !Linked(Path.Combine(root, Exe)) &&
        !Linked(Path.Combine(root, "Agent.cmd"));

    static int OwnerId(string root, string stage)
    {
        var dir = new DirectoryInfo(stage);
        var marker = new FileInfo(Path.Combine(stage, Owner));
        if (!dir.Exists || !string.Equals(dir.Parent?.FullName, root, StringComparison.OrdinalIgnoreCase) ||
            !dir.Name.StartsWith(Prefix, StringComparison.Ordinal) ||
            !Guid.TryParseExact(dir.Name[Prefix.Length..], "N", out _) || Linked(stage) ||
            !marker.Exists || marker.Length > 128 || Linked(marker.FullName)) return 0;
        var lines = File.ReadAllLines(marker.FullName);
        return lines.Length == 2 && lines[0] == dir.Name && int.TryParse(lines[1], out int id) && id > 0 ? id : 0;
    }

    static void Claim(string stage) => File.WriteAllLines(Path.Combine(stage, Owner),
        [Path.GetFileName(stage), Environment.ProcessId.ToString()]);

    internal static string CreateStage()
    {
        if (!Portable(Home)) throw new InvalidOperationException("请在完整解压的 SubStudio 发行版中更新。");
        var stage = Directory.CreateDirectory(Path.Combine(Home, Prefix + Guid.NewGuid().ToString("N"))).FullName;
        try
        {
            Claim(stage);
            return stage;
        }
        catch
        {
            Directory.Delete(stage);
            throw;
        }
    }

    static Version ProgramVersion(string path)
    {
        var info = FileVersionInfo.GetVersionInfo(path);
        if (info.ProductName != "SubStudio") throw new InvalidDataException("更新包内的程序不是 SubStudio。");
        return new Version(info.FileMajorPart, info.FileMinorPart, info.FileBuildPart, info.FilePrivatePart);
    }

    static string EntryPath(ZipArchiveEntry entry)
    {
        const string prefix = "SubStudio/";
        var name = entry.FullName;
        bool directory = name.EndsWith('/');
        int mode = (entry.ExternalAttributes >> 16) & 0xf000;
        if ((entry.ExternalAttributes & (int)FileAttributes.ReparsePoint) != 0 ||
            mode != 0 && mode != (directory ? 0x4000 : 0x8000) || directory && entry.Length != 0 ||
            !name.StartsWith(prefix, StringComparison.Ordinal))
            throw new InvalidDataException("更新包的目录结构不正确。");
        if (name == prefix) return "";
        var path = directory ? name[prefix.Length..^1] : name[prefix.Length..];
        bool allowed = (directory ? path == "app" : path is Exe or "Agent.cmd" or "使用说明.txt") ||
                       path.StartsWith("app/", StringComparison.Ordinal);
        if (!allowed ||
            path.Split('/').Any(part => part.Length is 0 or > 255 || part.EndsWith(' ') || part.EndsWith('.') ||
                part.IndexOfAny(Invalid) >= 0 || Reserved.IsMatch(part)))
            throw new InvalidDataException("更新包包含无效路径。");
        return path;
    }

    static void Unpack(string package, string target, CancellationToken cancel)
    {
        using var zip = ZipFile.OpenRead(package);
        if (zip.Entries.Count > 50000) throw new InvalidDataException("更新包的文件数量异常。");
        var seen = new HashSet<string>(StringComparer.OrdinalIgnoreCase);
        byte[] buffer = new byte[128 * 1024];
        long remaining = 4L << 30;
        Directory.CreateDirectory(target);
        foreach (var entry in zip.Entries)
        {
            cancel.ThrowIfCancellationRequested();
            string path = EntryPath(entry);
            if (!seen.Add(path)) throw new InvalidDataException("更新包内有重名文件。");
            if (path is "" or "使用说明.txt") continue;
            string file = Path.Combine(target, path);
            if (entry.FullName.EndsWith('/'))
            {
                Directory.CreateDirectory(file);
                continue;
            }
            if (entry.Length < 0 || entry.Length > remaining) throw new InvalidDataException("更新包解压后过大。");
            remaining -= entry.Length;
            Directory.CreateDirectory(Path.GetDirectoryName(file)!);
            using var input = entry.Open();
            using var output = new FileStream(file, FileMode.CreateNew, FileAccess.Write);
            int size;
            while ((size = input.Read(buffer)) != 0)
            {
                cancel.ThrowIfCancellationRequested();
                if (size > entry.Length - output.Position) throw new InvalidDataException("更新包内的文件长度异常。");
                output.Write(buffer, 0, size);
            }
            if (output.Position != entry.Length) throw new InvalidDataException("更新包不完整。");
        }
    }

    internal static void Extract(string stage, Version version, CancellationToken cancel)
    {
        cancel.ThrowIfCancellationRequested();
        var package = Path.Combine(stage, "package.zip");
        var target = Path.Combine(stage, "SubStudio");
        if (OwnerId(Home, stage) != Environment.ProcessId || Directory.Exists(target) || Linked(package))
            throw new IOException("请重新下载更新包。");
        Unpack(package, target, cancel);
        cancel.ThrowIfCancellationRequested();
        CheckFiles(target);
        var actual = ProgramVersion(Path.Combine(target, Exe));
        if (actual != new Version(version.Major, version.Minor, Math.Max(version.Build, 0), Math.Max(version.Revision, 0)))
            throw new InvalidDataException("程序版本与发布版本不符。");
        File.WriteAllText(Path.Combine(stage, ".ready"), actual.ToString());
    }

    static IEnumerable<string> Files(string folder)
    {
        foreach (var entry in new DirectoryInfo(folder).EnumerateFileSystemInfos("*", SearchOption.AllDirectories))
        {
            if ((entry.Attributes & FileAttributes.ReparsePoint) != 0)
                throw new IOException("程序目录包含链接，请另行解压更新包。");
            if (entry is FileInfo) yield return Path.GetRelativePath(folder, entry.FullName).Replace('\\', '/');
        }
    }

    static void CheckFiles(string folder)
    {
        var app = Path.Combine(folder, "app");
        if (!Portable(folder) || Required.Any(p => new FileInfo(Path.Combine(folder, p)) is not { Exists: true, Length: > 0 }))
            throw new InvalidDataException("更新包缺少程序或运行环境。");
        var files = Files(app).ToHashSet(StringComparer.OrdinalIgnoreCase);
        if (!files.Any(p => p.StartsWith("runtime/browsers/", StringComparison.Ordinal) &&
                           p.EndsWith("/chrome-headless-shell.exe", StringComparison.Ordinal) &&
                           new FileInfo(Path.Combine(app, p)).Length > 0))
            throw new InvalidDataException("更新包缺少蓝图渲染程序。");
        if (files.Remove(Manifest) && !files.SetEquals(File.ReadLines(Path.Combine(app, Manifest))))
            throw new InvalidDataException("更新包与文件清单不符。");
    }

    static void Verify(string root, string stage)
    {
        var next = Path.Combine(stage, "SubStudio");
        if (OwnerId(root, stage) == 0 || !Portable(root) || !Portable(next) ||
            !Version.TryParse(File.ReadAllText(Path.Combine(stage, ".ready")), out var version) ||
            version != ProgramVersion(Path.Combine(next, Exe)) || version <= ProgramVersion(Path.Combine(root, Exe)))
            throw new InvalidOperationException("安装目录或版本已变化，请重新检查更新。");
        CheckFiles(next);
    }

    static void KeepLocalFiles(string current, string next)
    {
        var list = Path.Combine(current, Manifest);
        if (File.Exists(list) && Linked(list)) throw new IOException("安装清单不能使用链接。");
        var installed = File.Exists(list)
            ? File.ReadLines(list).ToHashSet(StringComparer.OrdinalIgnoreCase) : null;
        foreach (var relative in Files(current))
        {
            var target = Path.Combine(next, relative);
            if (relative == Manifest || (installed?.Contains(relative) ?? File.Exists(target))) continue;
            if (File.Exists(target)) throw new IOException($"新版本与自建文件 {relative} 重名，请先移出该文件。");
            Directory.CreateDirectory(Path.GetDirectoryName(target)!);
            File.Copy(Path.Combine(current, relative), target);
        }
    }

    static void Move(string from, string to)
    {
        if (Directory.Exists(from)) Directory.Move(from, to);
        else File.Move(from, to);
    }

    internal static void Install(string stage, Action restart)
    {
        string root = Directory.GetParent(stage)!.FullName;
        Verify(root, stage);
        File.Delete(Path.Combine(stage, "package.zip"));
        var next = Path.Combine(stage, "SubStudio");
        var previous = Path.Combine(stage, "previous");
        if (Directory.Exists(previous)) throw new IOException("请检查上次更新留下的恢复目录。");
        KeepLocalFiles(Path.Combine(root, "app"), Path.Combine(next, "app"));
        var undo = new Stack<(string From, string To)>();
        void Swap(string a, string b, string name)
        {
            string from = Path.Combine(a, name), to = Path.Combine(b, name);
            Move(from, to);
            undo.Push((to, from));
        }
        Directory.CreateDirectory(previous);
        try
        {
            foreach (var name in new[] { Exe, "Agent.cmd", "app" }) Swap(root, previous, name);
            foreach (var name in new[] { "app", "Agent.cmd", Exe }) Swap(next, root, name);
            restart();
        }
        catch (TimeoutException ex)
        {
            throw new TimeoutException($"新版编辑器尚未就绪。原文件保留在 {previous}。", ex);
        }
        catch
        {
            Exception? failure = null;
            foreach (var (from, to) in undo)
            {
                try { Move(from, to); }
                catch (IOException ex) { failure = ex; }
                catch (UnauthorizedAccessException ex) { failure = ex; }
            }
            if (failure != null) throw new IOException($"无法完整还原，原文件保留在 {previous}。", failure);
            Directory.Delete(previous);
            throw;
        }
        try { Directory.Move(previous, Path.Combine(stage, "retired")); }
        catch (Exception ex) when (ex is IOException or UnauthorizedAccessException) { }
    }

    static Process Start(string file, params string[] args)
    {
        var info = new ProcessStartInfo(file)
        {
            UseShellExecute = false, CreateNoWindow = true, WorkingDirectory = Path.GetDirectoryName(file)!
        };
        foreach (var arg in args) info.ArgumentList.Add(arg);
        return Process.Start(info) ?? throw new IOException("无法启动 SubStudio。");
    }

    internal static void ConfirmStartup()
    {
        using var ready = Interlocked.Exchange(ref startup, null);
        ready?.Set();
    }

    internal static void Restart(string exe, TimeSpan timeout)
    {
        string token = Guid.NewGuid().ToString("N");
        using var ready = new EventWaitHandle(false, EventResetMode.ManualReset, StartupEvent + token);
        using var process = Start(exe, "--confirm-update", token);
        var elapsed = Stopwatch.StartNew();
        while (!ready.WaitOne(100))
        {
            if (process.HasExited)
            {
                if (ready.WaitOne(0)) return;
                throw new IOException("新版程序在编辑器就绪前退出。");
            }
            if (elapsed.Elapsed >= timeout) throw new TimeoutException();
        }
    }

    internal static void Launch(string stage, bool restart = true)
    {
        Verify(Home, stage);
        var app = Path.Combine(stage, "SubStudio", "app");
        var check = new ProcessStartInfo(Path.Combine(app, "runtime/python.exe"))
        {
            WorkingDirectory = app, UseShellExecute = false, CreateNoWindow = true,
            ArgumentList = { "-E", "-s", "-B", "-X", "utf8", "-c",
                "import server, agent, installation, mcp, playwright, win32api; assert installation.PORTABLE" }
        };
        using var probe = Process.Start(check) ?? throw new IOException("无法启动内置 Python。");
        if (!probe.WaitForExit(30000))
        {
            probe.Kill(entireProcessTree: true);
            throw new IOException("新版运行环境检查超时。");
        }
        if (probe.ExitCode != 0) throw new InvalidDataException("新版运行环境检查失败，请重新下载。");
        var file = Path.Combine(stage, Helper);
        File.Copy(Path.Combine(Home, Exe), file);
        using var ready = new EventWaitHandle(false, EventResetMode.AutoReset, Path.GetFileName(stage));
        using var installer = Start(file, "--install-update", restart ? "restart" : "exit");
        if (!ready.WaitOne(TimeSpan.FromSeconds(10))) throw new IOException("未能启动更新，请关闭其他 SubStudio 窗口后重试。");
    }

    internal static bool RunInstaller(string[] args)
    {
        if (args is ["--confirm-update", var token] && Guid.TryParseExact(token, "N", out _))
        {
            EventWaitHandle.TryOpenExisting(StartupEvent + token, out startup);
            return false;
        }
        if (args is ["--clean-update", var folder] && folder == Path.GetFileName(folder))
        {
            CleanInactive(Path.Combine(Home, folder));
            return true;
        }
        if (args is not ["--install-update", "restart" or "exit"]) return false;
        string stage = Home;
        string? root = Directory.GetParent(stage)?.FullName;
        if (root == null || Path.GetFileName(Environment.ProcessPath) != Helper) return true;
        string exe = Path.Combine(root, Exe);
        bool closed = false;
        try
        {
            using var ready = EventWaitHandle.OpenExisting(Path.GetFileName(stage));
            int id = OwnerId(root, stage);
            if (id == 0) return true;
            using var parent = Process.GetProcessById(id);
            if (!RunsFrom(parent, exe)) return true;
            var key = Convert.ToHexString(SHA256.HashData(Encoding.UTF8.GetBytes(root.ToUpperInvariant())));
            using var gate = new Mutex(true, "SubStudio.Update." + key, out var acquired);
            if (!acquired) return true;
            Claim(stage);
            ready.Set();
            closed = parent.WaitForExit(30000);
            if (!closed) return true;
            Install(stage, () =>
            {
                if (args[1] == "restart") Restart(exe, TimeSpan.FromSeconds(90));
                else Start(exe, "--clean-update", Path.GetFileName(stage)).Dispose();
            });
        }
        catch (Exception ex)
        {
            if (!closed) return true;
            MessageBox.Show($"更新未完成。\n{ex.Message}", "SubStudio", MessageBoxButtons.OK, MessageBoxIcon.Warning);
            if (!Directory.Exists(Path.Combine(stage, "previous")))
            {
                try { Start(exe).Dispose(); }
                catch (Exception error) { MessageBox.Show(error.Message, "SubStudio"); }
            }
        }
        return true;
    }

    internal static void Cleanup(string stage)
    {
        if (OwnerId(Home, stage) == 0 || Directory.Exists(Path.Combine(stage, "previous"))) return;
        foreach (var name in new[] { ".ready", "package.zip", Helper }) File.Delete(Path.Combine(stage, name));
        foreach (var name in new[] { "SubStudio", "retired" })
        {
            var folder = Path.Combine(stage, name);
            if (!Directory.Exists(folder) || Linked(folder)) continue;
            try { Directory.Delete(folder, true); }
            catch (UnauthorizedAccessException)
            {
                foreach (var relative in Files(folder))
                {
                    var file = new FileInfo(Path.Combine(folder, relative));
                    if (file.IsReadOnly) file.IsReadOnly = false;
                }
                Directory.Delete(folder, true);
            }
        }
        File.Delete(Path.Combine(stage, Owner));
        Directory.Delete(stage);
    }

    static void CleanInactive(string stage)
    {
        try
        {
            int pid = OwnerId(Home, stage);
            if (pid == 0) return;
            try
            {
                using var process = Process.GetProcessById(pid);
                if (!RunsFrom(process, Path.Combine(stage, Helper)) || !process.WaitForExit(120000)) return;
            }
            catch (ArgumentException) { }
            Cleanup(stage);
        }
        catch (Exception ex) when (ex is IOException or UnauthorizedAccessException or System.ComponentModel.Win32Exception or InvalidOperationException) { }
    }

    internal static void CleanPrevious()
    {
        _ = Task.Run(() =>
        {
            try
            {
                if (!Portable(Home)) return;
                foreach (var path in Directory.EnumerateDirectories(Home, Prefix + "*")) CleanInactive(path);
            }
            catch (Exception ex) when (ex is IOException or UnauthorizedAccessException) { }
        });
    }
}
