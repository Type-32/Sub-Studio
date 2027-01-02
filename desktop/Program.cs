using Microsoft.Web.WebView2.Core;
using Microsoft.Web.WebView2.WinForms;
using System.Runtime.InteropServices;

namespace SubStudio;

internal static class Program
{
    [STAThread]
    static void Main(string[] args)
    {
        ApplicationConfiguration.Initialize();
        if (UpdatePackage.RunInstaller(args)) return;
        UpdatePackage.CleanPrevious();
        string setting = Environment.GetEnvironmentVariable("SUBSTUDIO_PORT") ?? "18470";
        if (!int.TryParse(setting, out int port) || port is < 1 or > 65535)
        {
            MessageBox.Show("SUBSTUDIO_PORT 应为 1 到 65535 之间的整数。", "SubStudio",
                MessageBoxButtons.OK, MessageBoxIcon.Error);
            return;
        }
        Application.Run(new EditorWindow(new Uri($"http://127.0.0.1:{port}/")));
    }
}

internal sealed class EditorWindow : Form
{
    static readonly Color BootColor = Color.FromArgb(9, 10, 13);
    [DllImport("dwmapi.dll")]
    static extern int DwmSetWindowAttribute(IntPtr hwnd, uint attribute, ref int value, uint size);

    void SetFrameTheme(bool dark)
    {
        const uint immersiveDarkMode = 20;
        int enabled = dark ? 1 : 0;
        DwmSetWindowAttribute(Handle, immersiveDarkMode, ref enabled, sizeof(int));
    }

    readonly Uri address;
    readonly EditorService server;
    readonly DesktopUpdates updates;
    readonly WebView2 browser = new() { Dock = DockStyle.Fill, DefaultBackgroundColor = BootColor };
    readonly Label status = new()
    {
        Text = "正在启动 SubStudio…",
        Dock = DockStyle.Fill,
        BackColor = BootColor,
        ForeColor = Color.FromArgb(190, 192, 200),
        Font = new Font("Microsoft YaHei UI", 10, FontStyle.Regular),
        TextAlign = ContentAlignment.MiddleCenter
    };
    bool ready, closeRequested, confirmed, finishing;

    internal EditorWindow(Uri address)
    {
        this.address = address;
        server = new EditorService(address);
        updates = new DesktopUpdates(json =>
        {
            if (IsDisposed || Disposing || browser.IsDisposed || browser.Source != address) return;
            browser.CoreWebView2?.PostWebMessageAsJson(json);
        });
        Text = "SubStudio";
        Icon = Icon.ExtractAssociatedIcon(Application.ExecutablePath);
        AutoScaleDimensions = new SizeF(96, 96);
        AutoScaleMode = AutoScaleMode.Dpi;
        MinimumSize = new Size(850, 600);
        ClientSize = new Size(1280, 800);
        StartPosition = FormStartPosition.CenterScreen;
        WindowState = FormWindowState.Maximized;
        BackColor = BootColor;
        Controls.Add(status);
        status.Paint += (_, e) =>
        {
            int x = status.Width / 2;
            int y = status.Height / 2;
            float scale = DeviceDpi / 96f;
            using var accent = new SolidBrush(Color.FromArgb(220, 29, 51));
            using var line = new Pen(Color.FromArgb(66, 70, 78), scale);
            e.Graphics.DrawLine(line, x - 160 * scale, y - 32 * scale, x + 160 * scale, y - 32 * scale);
            for (int i = 0; i < 3; i++)
                e.Graphics.FillRectangle(accent, x + (i * 9 - 11) * scale, y - 35 * scale, 5 * scale, 7 * scale);
        };
        Controls.Add(browser);
        HandleCreated += (_, _) => SetFrameTheme(true);
        FormClosing += CheckChanges;
        FormClosed += (_, _) =>
        {
            updates.Dispose();
            server.Dispose();
        };
        Shown += Launch;
    }

    async void Launch(object? sender, EventArgs e)
    {
        try
        {
            await server.StartAsync(message => status.Text = message);
            if (IsDisposed) return;
            await OpenAsync();
        }
        catch (Exception ex)
        {
            if (IsDisposed) return;
            if (UpdatePackage.AwaitingStartup)
            {
                Close();
                return;
            }
            string detail = ex is WebView2RuntimeNotFoundException
                ? "未找到 Microsoft Edge WebView2 Runtime。请安装或修复此运行时。"
                : ex.Message;
            MessageBox.Show(this, detail, Text, MessageBoxButtons.OK, MessageBoxIcon.Error);
            Close();
        }
    }

    async Task OpenAsync()
    {
        string profile = Path.Combine(EditorService.Data, "WebView2");
        var environment = await CoreWebView2Environment.CreateAsync(userDataFolder: profile);
        await browser.EnsureCoreWebView2Async(environment);
        var core = browser.CoreWebView2;
        core.Settings.AreBrowserAcceleratorKeysEnabled = false;
        core.Settings.AreDefaultContextMenusEnabled = false;
        core.Settings.AreDevToolsEnabled = false;
        core.NavigationStarting += RestrictNavigation;
        core.FrameNavigationStarting += RestrictNavigation;
        core.WebMessageReceived += EditorMessage;
        core.NewWindowRequested += (_, e) => e.Handled = true;
        core.DownloadStarting += SaveDownload;
        core.NavigationCompleted += (_, e) =>
        {
            if (e.WebErrorStatus == CoreWebView2WebErrorStatus.OperationCanceled) return;
            if (e.IsSuccess && e.HttpStatusCode < 400)
            {
                status.Hide();
                browser.Focus();
            }
            else
            {
                if (UpdatePackage.AwaitingStartup)
                {
                    BeginInvoke(Close);
                    return;
                }
                status.Text = $"无法载入编辑器（{e.HttpStatusCode}，{e.WebErrorStatus}）。请检查本地服务。";
                status.Show();
            }
        };
        core.Navigate(address.AbsoluteUri);
    }

    void RestrictNavigation(object? sender, CoreWebView2NavigationStartingEventArgs e)
    {
        e.Cancel = !Uri.TryCreate(e.Uri, UriKind.Absolute, out var target) ||
                   target.Scheme != address.Scheme || target.Host != address.Host || target.Port != address.Port;
    }

    void SaveDownload(object? sender, CoreWebView2DownloadStartingEventArgs e)
    {
        var deferral = e.GetDeferral();
        e.Handled = true;
        BeginInvoke(() =>
        {
            using (deferral)
            using (var dialog = new SaveFileDialog { FileName = Path.GetFileName(e.ResultFilePath) })
            {
                var core = browser.CoreWebView2;
                if (dialog.ShowDialog(this) != DialogResult.OK)
                {
                    e.Cancel = true;
                    core.PostWebMessageAsString("download-cancelled");
                    return;
                }
                e.ResultFilePath = dialog.FileName;
                var download = e.DownloadOperation;
                download.StateChanged += ReportResult;
                void ReportResult(object? sender, object args)
                {
                    if (download.State == CoreWebView2DownloadState.InProgress) return;
                    download.StateChanged -= ReportResult;
                    if (IsDisposed || core.Source != address.AbsoluteUri) return;
                    if (download.State == CoreWebView2DownloadState.Completed)
                        core.PostWebMessageAsJson(System.Text.Json.JsonSerializer.Serialize(
                            new { downloadPath = download.ResultFilePath }));
                    else core.PostWebMessageAsString("download-failed");
                }
            }
        });
    }

    void CheckChanges(object? sender, FormClosingEventArgs e)
    {
        if (confirmed || e.CloseReason != CloseReason.UserClosing) return;
        if (!ready)
        {
            if (UpdatePackage.AwaitingStartup && server.StartedHere)
            {
                e.Cancel = true;
                if (!finishing) BeginInvoke(async () => await FinishAsync(false, false));
            }
            return;
        }
        e.Cancel = true;
        if (finishing) return;
        closeRequested = true;
        browser.CoreWebView2.PostWebMessageAsString("request-close");
    }

    async void ChooseCampaignFolder()
    {
        using var picker = new FolderBrowserDialog
        {
            Description = "选择包含一份战役存档的文件夹",
            UseDescriptionForTitle = true,
            ShowNewFolderButton = false
        };
        if (picker.ShowDialog(this) == DialogResult.OK)
            await ReadCampaignFolderAsync(picker.SelectedPath);
    }

    async Task ReadCampaignFolderAsync(string folder)
    {
        try
        {
            var saves = await Task.Run(() => Directory.EnumerateFiles(folder, "*.save", new EnumerationOptions
            {
                RecurseSubdirectories = true,
                MatchCasing = MatchCasing.CaseInsensitive,
                AttributesToSkip = FileAttributes.ReparsePoint,
                IgnoreInaccessible = false
            }).Take(2).ToArray());
            if (!IsDisposed) Invoke(() => SendCampaignFile(saves));
        }
        catch (Exception ex) when (ex is IOException or UnauthorizedAccessException)
        {
            if (!IsDisposed) Invoke(() => browser.CoreWebView2.PostWebMessageAsString("campaign-folder-error"));
        }
    }

    void SendCampaignFile(string[] saves)
    {
        if (browser.Source != address) return;
        var core = browser.CoreWebView2;
        if (saves.Length != 1)
        {
            core.PostWebMessageAsString("campaign-not-unique");
            return;
        }
        try
        {
            var file = core.Environment.CreateWebFileSystemFileHandle(
                saves[0], CoreWebView2FileSystemHandlePermission.ReadOnly);
            core.PostWebMessageAsJson("\"campaign-file\"", [file]);
        }
        catch (Exception ex) when (ex is System.Runtime.InteropServices.COMException or NotImplementedException)
        {
            core.PostWebMessageAsString("campaign-folder-error");
        }
    }

    async Task FinishAsync(bool install, bool restart)
    {
        if (finishing) return;
        finishing = true;
        try
        {
            await updates.StopAsync();
            if (UpdatePackage.AwaitingStartup && server.StartedHere)
            {
                try { await server.StopForUpdateAsync(); }
                catch (Exception ex) when (ex is InvalidOperationException or HttpRequestException or TimeoutException or OperationCanceledException) { }
            }
            if (install && updates.Ready)
            {
                status.Text = "正在准备安装更新…";
                status.Show();
                status.BringToFront();
                try
                {
                    await server.StopForUpdateAsync();
                    await updates.InstallAsync(restart);
                }
                catch (Exception ex)
                {
                    if (restart)
                    {
                        MessageBox.Show(this, ex.Message, "更新未完成", MessageBoxButtons.OK, MessageBoxIcon.Warning);
                        await server.StartAsync(text => status.Text = text);
                        browser.CoreWebView2.Reload();
                        updates.Start();
                        return;
                    }
                    if (!updates.Ready)
                        MessageBox.Show(this, ex.Message, "更新未完成", MessageBoxButtons.OK, MessageBoxIcon.Warning);
                }
            }
            if (updates.Ready) await updates.DeferAsync();
            confirmed = true;
            Close();
        }
        catch (Exception ex)
        {
            status.Hide();
            MessageBox.Show(this, ex.Message, Text, MessageBoxButtons.OK, MessageBoxIcon.Error);
        }
        finally { finishing = false; }
    }

    async void EditorMessage(object? sender, CoreWebView2WebMessageReceivedEventArgs e)
    {
        if (finishing || e.Source != address.AbsoluteUri || browser.Source != address) return;
        string message = e.TryGetWebMessageAsString();
        if (message is "theme-dark" or "theme-light")
        {
            SetFrameTheme(message == "theme-dark");
            return;
        }
        if (message == "choose-campaign-folder")
        {
            BeginInvoke(ChooseCampaignFolder);
            return;
        }
        if (message == "editor-ready")
        {
            ready = true;
            UpdatePackage.ConfirmStartup();
            updates.Start();
            return;
        }
        if (message == "editor-start-failed" && UpdatePackage.AwaitingStartup)
        {
            BeginInvoke(Close);
            return;
        }
        if (ready && message == "update-restart" && updates.Ready)
        {
            try
            {
                using var service = await server.CheckUpdateAsync();
                if (!IsDisposed && !finishing && updates.Ready)
                    browser.CoreWebView2.PostWebMessageAsString("request-update");
            }
            catch (Exception ex)
            {
                if (!IsDisposed) MessageBox.Show(this, ex.Message, "稍后更新", MessageBoxButtons.OK, MessageBoxIcon.Information);
            }
            return;
        }
        if (ready && message == "update-approved" && updates.Ready)
        {
            await FinishAsync(true, true);
            return;
        }
        if (ready && message.StartsWith("update-", StringComparison.Ordinal))
        {
            BeginInvoke(() =>
            {
                if (!finishing && !IsDisposed) updates.Receive(message, this);
            });
            return;
        }
        if (!closeRequested || message is not ("close-approved" or "close-offline" or "close-window")) return;
        closeRequested = false;
        BeginInvoke(async () =>
        {
            if (message == "close-offline" &&
                MessageBox.Show(this, "无法连接编辑服务，未能确认保存状态。仅关闭窗口吗？", Text,
                    MessageBoxButtons.YesNo, MessageBoxIcon.Warning, MessageBoxDefaultButton.Button2) != DialogResult.Yes)
                return;
            await FinishAsync(message == "close-approved", false);
        });
    }
}
