using System.Net;
using System.Net.Http.Json;
using System.Security.Cryptography;
using SubStudio;

byte[] package = "SubStudio release"u8.ToArray();
string digest = "sha256:" + Convert.ToHexString(SHA256.HashData(package));
const string asset = "SubStudio-win-x64.zip";
const string download = $"https://github.com/lym23312/Sub-Studio/releases/download/v1.10.0/{asset}";
var responses = new Queue<HttpResponseMessage>();
using var http = new HttpClient(new Feed(responses));
var current = new Version(1, 9, 9);

Task<Release?> Check(string tag, bool draft = false, bool prerelease = false, string? url = null, string? hash = null)
{
    var assets = new[] { new { name = asset, browser_download_url = url ?? download, digest = hash ?? digest, size = package.Length } };
    var content = JsonContent.Create(new { tag_name = tag, draft, prerelease, assets });
    responses.Enqueue(new HttpResponseMessage(HttpStatusCode.OK) { Content = content });
    return ReleaseFeed.CheckAsync(http, current, CancellationToken.None);
}

static async Task Fails<T>(Func<Task> test) where T : Exception
{
    try { await test(); }
    catch (T) { return; }
    throw new Exception("Expected " + typeof(T).Name);
}

if (await Check("v1.9.9") != null || await Check("1.8.0") != null ||
    await Check("v1.10.0", draft: true) != null || await Check("v2.0.0-rc.1", prerelease: true) != null)
    throw new Exception("Version comparison failed");
await Fails<InvalidDataException>(() => Check("v1.10.0", hash: "sha256:abc"));
await Fails<InvalidDataException>(() => Check("v1.10.0", url: download.Replace("lym23312", "unrelated")));
var release = await Check("v1.10.0") ?? throw new Exception("Upgrade not found");
var progress = new Progress<int>();
Task Download(string file, CancellationToken cancel = default) =>
    ReleaseFeed.DownloadAsync(http, release, file, progress, cancel);
HttpResponseMessage Content(byte[] bytes) => new(HttpStatusCode.OK) { Content = new ByteArrayContent(bytes) };
responses.Enqueue(new HttpResponseMessage(HttpStatusCode.Redirect) { Headers = { Location = new Uri("https://example.org/download") } });
await Fails<InvalidDataException>(() => Download("redirect.zip"));
responses.Enqueue(Content([1, 2, 3]));
await Fails<InvalidDataException>(() => Download("partial.zip"));
responses.Enqueue(Content(new byte[package.Length]));
await Fails<InvalidDataException>(() => Download("corrupt.zip"));
await Fails<OperationCanceledException>(() => Download("cancelled.zip", new(true)));
responses.Enqueue(new HttpResponseMessage(HttpStatusCode.Redirect) { Headers = { Location = new Uri("https://release-assets.githubusercontent.com/files/asset") } });
responses.Enqueue(Content(package));
await Download("good.zip");
if (!File.ReadAllBytes("good.zip").SequenceEqual(package)) throw new Exception("Different package");

sealed class Feed(Queue<HttpResponseMessage> responses) : HttpMessageHandler
{
    protected override Task<HttpResponseMessage> SendAsync(HttpRequestMessage request, CancellationToken cancel)
    {
        cancel.ThrowIfCancellationRequested();
        if (request.RequestUri!.Scheme != "https") throw new Exception("Not HTTPS");
        return Task.FromResult(responses.Dequeue());
    }
}
