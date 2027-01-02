using System.Text.Json;
using System.Security.Cryptography;

namespace SubStudio;

internal sealed class DesktopUpdates : IDisposable
{
    readonly HttpClient client = ReleaseFeed.CreateClient();
    readonly System.Windows.Forms.Timer repeat = new() { Interval = (int)TimeSpan.FromHours(6).TotalMilliseconds };
    readonly string setting = Path.Combine(EditorService.Data, "updates.txt");
    static readonly string Pending = Path.Combine(AppContext.BaseDirectory, ".substudio-pending.zip");
    readonly bool portable = UpdatePackage.Portable(AppContext.BaseDirectory);
    readonly Action<string> send;
    CancellationTokenSource? request;
    Task work = Task.CompletedTask;
    Release? release;
    string? stage;
    string mode = "notify";
    string state = "idle";
    string? error;
    int progress;

    internal bool Ready => state == "ready" && stage != null;

    internal DesktopUpdates(Action<string> send)
    {
        this.send = send;
        try
        {
            if (File.Exists(setting))
            {
                var value = File.ReadAllText(setting).Trim();
                if (value is "manual" or "notify" or "auto") mode = value;
            }
        }
        catch (Exception ex) when (ex is IOException or UnauthorizedAccessException) { }
        if (!portable && mode == "auto") mode = "notify";
        repeat.Tick += (_, _) => AutomaticCheck();
    }

    static string Format(Version v) => v.ToString(v.Revision > 0 ? 4 : 3);

    void Show(string? status = null, string? problem = null)
    {
        if (status != null) state = status;
        error = problem;
        send(JsonSerializer.Serialize(new
        {
            update = new
            {
                state, mode, portable, current = Format(ReleaseFeed.Current),
                latest = release == null ? null : Format(release.Version),
                size = release?.Size, progress, error
            }
        }));
    }

    internal void Start()
    {
        Show(null, error);
        if (repeat.Enabled) return;
        repeat.Start();
        AutomaticCheck();
    }

    void AutomaticCheck()
    {
        if (mode != "manual" && !Ready && work.IsCompleted) Begin(check: true);
    }

    internal void Receive(string command, Form owner)
    {
        switch (command)
        {
            case "update-mode:auto" when portable:
            case "update-mode:notify":
            case "update-mode:manual":
                var choice = command["update-mode:".Length..];
                try
                {
                    Directory.CreateDirectory(EditorService.Data);
                    File.WriteAllText(setting, choice);
                    mode = choice;
                    Show(null, error);
                    if (mode == "manual" && state == "checking") request?.Cancel();
                    else if (mode == "auto" && state == "available") Begin(check: false);
                    else if (mode != "manual" && state is "error" or "idle") AutomaticCheck();
                }
                catch (Exception ex) when (ex is IOException or UnauthorizedAccessException)
                {
                    Show(null, "无法保存更新设置。");
                }
                break;
            case "update-check":
                if (!Ready) Begin(check: true);
                break;
            case "update-cancel":
                if (Ready)
                {
                    work = CancelStageAsync();
                }
                else request?.Cancel();
                break;
            case "update-download" when release != null && state == "available" && work.IsCompleted:
                if (portable) Begin(check: false);
                else
                {
                    using var dialog = new SaveFileDialog
                    {
                        FileName = $"SubStudio-{Format(release.Version)}-win-x64.zip",
                        Filter = "ZIP 压缩包 (*.zip)|*.zip"
                    };
                    if (dialog.ShowDialog(owner) == DialogResult.OK)
                        Begin(check: false, destination: dialog.FileName);
                }
                break;
        }
    }

    void Begin(bool check, string? destination = null)
    {
        if (!work.IsCompleted || Ready) return;
        request = new CancellationTokenSource();
        work = RunAsync(check, destination, request.Token);
    }

    async Task RunAsync(bool check, string? destination, CancellationToken cancel)
    {
        string? partial = null;
        try
        {
            progress = 0;
            if (check)
            {
                release = null;
                Show("checking");
                release = await ReleaseFeed.CheckAsync(client, ReleaseFeed.Current, cancel);
                cancel.ThrowIfCancellationRequested();
                if (release == null)
                {
                    Show("current");
                    return;
                }
                if (mode != "auto")
                {
                    Show("available");
                    return;
                }
            }

            var next = release!;
            string file;
            if (destination == null)
            {
                stage = UpdatePackage.CreateStage();
                file = Path.Combine(stage, "package.zip");
            }
            else file = partial = destination + "." + Guid.NewGuid().ToString("N") + ".part";
            Show("downloading");
            var reporter = new Progress<int>(value =>
            {
                if (state != "downloading" || request?.Token != cancel) return;
                progress = value;
                Show();
            });
            if (destination != null || !await ReuseAsync(next, file, cancel))
                await ReleaseFeed.DownloadAsync(client, next, file, reporter, cancel);
            cancel.ThrowIfCancellationRequested();
            if (destination != null)
            {
                File.Move(file, destination, true);
                Show("downloaded");
                return;
            }
            Show("preparing");
            await Task.Run(() => UpdatePackage.Extract(stage!, next.Version, cancel), cancel);
            cancel.ThrowIfCancellationRequested();
            Show("ready");
        }
        catch (OperationCanceledException) when (cancel.IsCancellationRequested)
        {
            Show(release == null ? "idle" : "available");
        }
        catch (Exception ex)
        {
            Show("error", ex switch
            {
                OperationCanceledException => "连接超时，请稍后重试。",
                HttpRequestException => "无法连接 GitHub，请检查网络。",
                JsonException => "无法读取 GitHub 发行信息。",
                UnauthorizedAccessException => "无法写入更新文件，请检查文件夹权限。",
                IOException when (ex.HResult & 0xffff) == 112 => "磁盘空间不足。",
                _ => ex.Message
            });
        }
        finally
        {
            if (!Ready && stage != null) await RemoveStageAsync();
            if (partial != null)
            {
                try { File.Delete(partial); }
                catch (Exception ex) when (ex is IOException or UnauthorizedAccessException) { }
            }
            request?.Dispose();
            request = null;
        }
    }

    static async Task<bool> ReuseAsync(Release next, string file, CancellationToken cancel)
    {
        if (!File.Exists(Pending)) return false;
        File.Move(Pending, file);
        await using (var stream = File.OpenRead(file))
        {
            if (stream.Length == next.Size && (await SHA256.HashDataAsync(stream, cancel)).SequenceEqual(next.Digest))
                return true;
        }
        File.Delete(file);
        return false;
    }

    async Task CancelStageAsync()
    {
        Show("cancelling");
        await RemoveStageAsync();
        Show("available");
    }

    internal async Task DeferAsync()
    {
        if (stage == null) return;
        var zip = Path.Combine(stage, "package.zip");
        if (File.Exists(zip)) File.Move(zip, Pending, true);
        await RemoveStageAsync();
    }

    Task RemoveStageAsync()
    {
        if (stage == null) return Task.CompletedTask;
        var path = stage;
        stage = null;
        return Task.Run(() =>
        {
            try { UpdatePackage.Cleanup(path); }
            catch (Exception ex) when (ex is IOException or UnauthorizedAccessException) { }
        });
    }

    internal async Task StopAsync()
    {
        repeat.Stop();
        request?.Cancel();
        await work;
    }

    internal async Task InstallAsync(bool restart)
    {
        var folder = stage ?? throw new InvalidOperationException("请先下载更新。");
        Show("installing");
        try
        {
            await Task.Run(() => UpdatePackage.Launch(folder, restart));
            stage = null;
        }
        catch
        {
            await RemoveStageAsync();
            Show("error", "更新程序启动失败，请重新检查更新。");
            throw;
        }
    }

    public void Dispose()
    {
        repeat.Dispose();
        request?.Cancel();
        client.Dispose();
    }
}
