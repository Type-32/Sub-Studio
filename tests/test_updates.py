import http.client
import shutil
import subprocess
import unittest
from pathlib import Path
from tempfile import TemporaryDirectory

from installation import BASE
from tests import test_editor as editor


class ReleaseTests(unittest.TestCase):
    @unittest.skipUnless(shutil.which("dotnet"), "需要 .NET SDK。")
    def test_release_selection_and_download(self):
        dest = Path(self.enterContext(TemporaryDirectory()))
        shutil.copyfile(BASE / "desktop/ReleaseFeed.cs", dest / "ReleaseFeed.cs")
        (dest / "Check.csproj").write_text("""<Project Sdk="Microsoft.NET.Sdk">
  <PropertyGroup>
    <OutputType>Exe</OutputType>
    <TargetFramework>net8.0</TargetFramework>
    <Nullable>enable</Nullable>
    <ImplicitUsings>enable</ImplicitUsings>
  </PropertyGroup>
</Project>
""", encoding="utf-8")
        shutil.copyfile(BASE / "tests/CheckRelease.cs", dest / "Program.cs")
        subprocess.run(["dotnet", "run", "-c", "Release"], cwd=dest, timeout=120, check=True)


@unittest.skipIf(getattr(editor.EditorTests, "__unittest_skip__", False), "需要本机游戏。")
class UpdateUITests(unittest.TestCase):
    setUpClass = classmethod(editor.EditorTests.setUpClass.__func__)
    wait_for_workspace = editor.EditorTests.wait_for_workspace
    state = editor.EditorTests.state
    call = editor.EditorTests.call
    wait_state = editor.EditorTests.wait_state

    setUp = editor.EditorTests.setUp

    def window(self, query=""):
        if not self.context.pages:
            self.context.add_init_script("""
              window.sent = []
              const host = new EventTarget()
              host.postMessage = msg => window.sent.push(msg)
              window.chrome ??= {}
              window.chrome.webview = host
              window.fromHost = data => host.dispatchEvent(new MessageEvent('message', { data }))
            """)
        p = editor.EditorTests.window(self, query)
        p.wait_for_function("()=>sent.includes('editor-ready')")
        return p

    def notify(self, state, **args):
        data = dict(state=state, current="1.3.0", portable=True, mode="notify", **args)
        self.page.evaluate("update=>fromHost({update})", data)

    def test_download_progress_and_close_decisions(self):
        p = self.page
        p.emulate_media(reduced_motion="reduce")
        self.notify("current")
        p.locator("#updates").click()
        self.assertEqual(p.locator("#update-status").text_content(), "已是最新版本")
        p.locator("#update-mode").select_option("auto")
        self.assertEqual(p.evaluate("sent.at(-1)"), "update-mode:auto")
        self.notify("available", latest="1.4.0", size=1024*1024)
        p.locator("#update-action").click()
        self.assertEqual(p.evaluate("sent.at(-1)"), "update-download")
        self.notify("downloading", latest="1.4.0", progress=43)
        self.assertEqual(p.locator("#update-progress").get_attribute("value"), "43")
        p.locator("#cancel-update").click()
        self.assertEqual(p.evaluate("sent.at(-1)"), "update-cancel")
        self.notify("error", error="网络中断")
        self.assertEqual(p.locator("#update-status").inner_text(), "网络中断")
        p.locator("#update-action").click()
        self.assertEqual(p.evaluate("sent.at(-1)"), "update-check")
        other = self.window()
        self.notify("ready", latest="1.4.0")
        p.locator("#update-action").click()
        self.assertEqual(p.evaluate("sent.at(-1)"), "update-restart")
        p.evaluate("fromHost('request-update')")
        p.wait_for_function("()=>document.querySelector('#toast').textContent.includes('其他 SubStudio')")
        self.assertNotIn("update-approved", p.evaluate("sent"))
        other.close()
        self.call("edit", operations=[{"op":"meta","attrs":{"description":"未保存"}}], dryRun=False)
        p.evaluate("fromHost('request-update')")
        p.locator('#close-document button[value="cancel"]').click()
        self.assertTrue(self.call("status")["dirty"])
        self.assertNotIn("update-approved", p.evaluate("sent"))
        p.evaluate("fromHost('request-update')")
        p.locator('#close-document button[value="save"]').click()
        p.locator("#save-name").fill("升级前保存")
        p.locator("#confirm").click()
        p.wait_for_function("()=>sent.includes('update-approved')")
        self.assertTrue((self.editor.studio.library.projects / "升级前保存.sub").is_file())
        self.assertFalse(self.call("status")["hasDocument"])

    def test_portable_and_development(self):
        p = self.page
        for size in (1440, 850):
            p.set_viewport_size(dict(width=size, height=732))
            p.locator("#theme-toggle").click()
            p.evaluate("fromHost({update:{state:'available',mode:'notify',portable:false,current:'1.3.0',latest:'1.4.0',size:1024}})")
            p.locator("#updates").click()
            self.assertEqual(p.locator("#update-action").inner_text(), "另存发行包")
            self.assertTrue(p.locator('#update-mode [value="auto"]').is_hidden())
            panel = p.locator("#update-panel")
            box = panel.bounding_box()
            self.assertTrue(0 <= box["x"] <= size-box["width"])
            panel.get_by_role("button", name="关闭").click()
        self.assertTrue(self.window("?agent=1").locator("#updates").is_hidden())

    def test_shutdown_refuses_browsers_and_open_design(self):
        def request(headers):
            conn = http.client.HTTPConnection("127.0.0.1", self.editor.port, timeout=5)
            try:
                conn.request("POST", "/api/update/exit", headers=headers)
                return conn.getresponse().status
            finally:
                conn.close()
        self.assertEqual(request({}), 403)
        headers = {"X-SubStudio-Installation": self.editor.installation}
        self.assertEqual(request(dict(headers, Origin=self.url.rstrip("/"))), 403)
        self.assertEqual(request(headers), 409)
        self.assertTrue(self.call("status")["hasDocument"])
