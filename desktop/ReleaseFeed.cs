using System.Net;
using System.Net.Http.Headers;
using System.Net.Http.Json;
using System.Security.Cryptography;
using System.Text.Json.Serialization;

namespace SubStudio;

internal sealed record Release(Version Version, Uri Download, long Size, byte[] Digest);

internal static class ReleaseFeed
{
    const string Repository = "lym23312/Sub-Studio";
    const string Latest = $"https://api.github.com/repos/{Repository}/releases/latest";
    const string FileName = "SubStudio-win-x64.zip";
    const long SizeLimit = 2L * 1024 * 1024 * 1024;

    sealed record Asset(string? Name, [property: JsonPropertyName("browser_download_url")] string? Url, long Size, string? Digest);
    sealed record Publication([property: JsonPropertyName("tag_name")] string? Tag, bool Draft, bool Prerelease, Asset[]? Assets);

    internal static HttpClient CreateClient()
    {
        var client = new HttpClient(new SocketsHttpHandler
        {
            AllowAutoRedirect = false, UseCookies = false, ConnectTimeout = TimeSpan.FromSeconds(10),
            PooledConnectionLifetime = TimeSpan.FromMinutes(5)
        }) { Timeout = Timeout.InfiniteTimeSpan };
        client.DefaultRequestHeaders.UserAgent.Add(new ProductInfoHeaderValue("SubStudio", Current.ToString(3)));
        return client;
    }

    internal static Version Current { get; } = typeof(ReleaseFeed).Assembly.GetName().Version!;

    internal static async Task<Release?> CheckAsync(HttpClient client, Version current, CancellationToken cancel)
    {
        using var timeout = CancellationTokenSource.CreateLinkedTokenSource(cancel);
        timeout.CancelAfter(TimeSpan.FromSeconds(15));
        using var request = new HttpRequestMessage(HttpMethod.Get, Latest);
        request.Headers.Accept.ParseAdd("application/vnd.github+json");
        using var response = await client.SendAsync(request, HttpCompletionOption.ResponseHeadersRead, timeout.Token);
        if (response.StatusCode == HttpStatusCode.NotFound) return null;
        if (response.StatusCode is HttpStatusCode.Forbidden or HttpStatusCode.TooManyRequests)
            throw new InvalidDataException("GitHub 暂时限制了检查次数，请稍后重试。");
        response.EnsureSuccessStatusCode();
        var release = await response.Content.ReadFromJsonAsync<Publication>(timeout.Token)
            ?? throw new InvalidDataException("GitHub 未返回版本信息。");
        if (release.Draft || release.Prerelease) return null;
        var tag = release.Tag ?? "";
        var digits = tag.StartsWith('v') ? tag[1..] : tag;
        if (!Version.TryParse(digits, out var number) || number.Build < 0 || digits != number.ToString())
            throw new InvalidDataException("无法识别 GitHub 发行版本。");
        var version = new Version(number.Major, number.Minor, number.Build, Math.Max(0, number.Revision));
        if (version <= new Version(current.Major, current.Minor, Math.Max(0, current.Build), Math.Max(0, current.Revision))) return null;
        var asset = release.Assets?.FirstOrDefault(x => x.Name == FileName);
        var expected = $"https://github.com/{Repository}/releases/download/{tag}/{FileName}";
        if (asset == null || asset.Url != expected || asset.Size is <= 0 or > SizeLimit)
            throw new InvalidDataException("新版 Windows 发行包尚未就绪。");
        if (asset.Digest is not { Length: 71 } digest || !digest.StartsWith("sha256:", StringComparison.Ordinal) ||
            !digest.Skip(7).All(char.IsAsciiHexDigit))
            throw new InvalidDataException("发行包缺少有效的 SHA-256 校验值。");
        return new Release(version, new Uri(expected), asset.Size, Convert.FromHexString(digest.AsSpan(7)));
    }

    static async Task<HttpResponseMessage> OpenAsync(HttpClient client, Uri uri, CancellationToken cancel)
    {
        for (int i = 0; i <= 4; ++i)
        {
            var response = await client.GetAsync(uri, HttpCompletionOption.ResponseHeadersRead, cancel);
            if (response.StatusCode == HttpStatusCode.OK) return response;
            using (response)
            {
                if ((int)response.StatusCode is < 300 or >= 400 || response.Headers.Location is not Uri next)
                    throw new HttpRequestException("无法下载发行包。", null, response.StatusCode);
                uri = new Uri(uri, next);
                if (uri.Scheme != Uri.UriSchemeHttps || !uri.IsDefaultPort || uri.UserInfo.Length != 0 ||
                    uri.Host is not ("github.com" or "release-assets.githubusercontent.com" or "objects.githubusercontent.com"))
                    throw new InvalidDataException("发行包下载地址异常，已停止更新。");
            }
        }
        throw new InvalidDataException("GitHub 下载重定向次数过多。");
    }

    internal static async Task DownloadAsync(HttpClient client, Release release, string file,
        IProgress<int> progress, CancellationToken cancel)
    {
        using var timeout = CancellationTokenSource.CreateLinkedTokenSource(cancel);
        var idle = TimeSpan.FromSeconds(75);
        timeout.CancelAfter(idle);
        using var response = await OpenAsync(client, release.Download, timeout.Token).ConfigureAwait(false);
        if (response.Content.Headers.ContentLength is long size && size != release.Size)
            throw new InvalidDataException("下载大小与发行包不符。");
        using var hash = IncrementalHash.CreateHash(HashAlgorithmName.SHA256);
        await using var input = await response.Content.ReadAsStreamAsync(timeout.Token).ConfigureAwait(false);
        var buffer = new byte[128 * 1024];
        long total = 0;
        int percent = -1;
        await using var output = new FileStream(file, FileMode.CreateNew, FileAccess.Write, FileShare.None, buffer.Length, true);
        while (true)
        {
            int count = await input.ReadAsync(buffer, timeout.Token).ConfigureAwait(false);
            if (count == 0) break;
            timeout.CancelAfter(idle);
            total += count;
            if (total > release.Size) throw new InvalidDataException("下载数据超过发行包大小。");
            hash.AppendData(buffer, 0, count);
            await output.WriteAsync(buffer.AsMemory(0, count), timeout.Token).ConfigureAwait(false);
            int pct = (int)(total * 100 / release.Size);
            if (pct != percent) progress.Report(percent = pct);
        }
        if (total != release.Size || !hash.GetHashAndReset().AsSpan().SequenceEqual(release.Digest))
            throw new InvalidDataException("发行包校验失败，请重新下载。");
    }
}
