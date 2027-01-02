import os
import shutil
import stat
import subprocess
import unittest
from pathlib import Path
from tempfile import TemporaryDirectory
from time import monotonic, sleep
from zipfile import ZipFile, ZipInfo


PROJECT = """<Project Sdk="Microsoft.NET.Sdk">
  <PropertyGroup>
    <TargetFramework>net8.0-windows</TargetFramework>
    <OutputType>Exe</OutputType>
    <AssemblyName>SubStudio</AssemblyName>
    <UseWindowsForms>true</UseWindowsForms>
    <Nullable>enable</Nullable>
    <ImplicitUsings>enable</ImplicitUsings>
  </PropertyGroup>
</Project>
"""

PROGRAM = """
using SubStudio;

if (UpdatePackage.RunInstaller(args)) return 0;
if (args.Length == 0 || UpdatePackage.AwaitingStartup)
{
    if (UpdatePackage.AwaitingStartup && File.Exists("startup"))
    {
        if (File.ReadAllText("startup") == "slow") Thread.Sleep(1000);
        File.WriteAllText("stopped", typeof(UpdatePackage).Assembly.GetName().Version!.ToString());
        return 0;
    }
    File.AppendAllText("opened", typeof(UpdatePackage).Assembly.GetName().Version!.ToString());
    UpdatePackage.CleanPrevious();
    UpdatePackage.ConfirmStartup();
    for (int i = 0; i < 100 && Directory.GetDirectories(".", ".substudio-update-*").Length > 0; i++)
        Thread.Sleep(20);
    return 0;
}
if (args[0] == "-E") return File.Exists("server.py") && !File.Exists("broken") ? 0 : 1;
try
{
    if (args[0] == "cleanup") UpdatePackage.Cleanup(args[1]);
    else if (args[0] == "fail")
        UpdatePackage.Install(args[1], () => throw new IOException("launch failed"));
    else if (args[0] is "early" or "slow")
    {
        File.WriteAllText("startup", args[0]);
        string exe = Path.Combine(AppContext.BaseDirectory, "SubStudio.exe");
        var wait = TimeSpan.FromMilliseconds(args[0] == "early" ? 5000 : 200);
        UpdatePackage.Install(args[1], () => UpdatePackage.Restart(exe, wait));
    }
    else if (args[0] == "lock")
    {
        using var file = File.OpenRead("Agent.cmd");
        UpdatePackage.Install(args[1], () => throw new Exception("expected a file lock"));
    }
    else
    {
        var stage = UpdatePackage.CreateStage();
        try
        {
            File.Copy("input.zip", Path.Combine(stage, "package.zip"));
            UpdatePackage.Extract(stage, new Version(args[1]), new CancellationToken(args[0] == "cancel"));
            if (args[0] == "remove") File.Delete(Path.Combine(stage, "SubStudio/app/renderer.py"));
            if (args[0] == "extract") Console.WriteLine(stage);
            else UpdatePackage.Launch(stage, args[0] != "exit");
        }
        catch
        {
            UpdatePackage.Cleanup(stage);
            throw;
        }
    }
    return 0;
}
catch (Exception ex)
{
    Console.WriteLine(ex.GetType().Name + ": " + ex.Message);
    return 1;
}
"""


@unittest.skipUnless(os.name == "nt" and shutil.which("dotnet"), "需要 Windows 与 .NET SDK。")
class UpdatePackageTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.build = Path(cls.enterClassContext(TemporaryDirectory()))
        (cls.build / "Probe.csproj").write_text(PROJECT, encoding="utf8")
        (cls.build / "Program.cs").write_text(PROGRAM, encoding="utf8")
        shutil.copyfile(Path(__file__).resolve().parents[1] / "desktop/UpdatePackage.cs", cls.build / "UpdatePackage.cs")
        for version in (1, 2):
            subprocess.run(
                ["dotnet", "publish", "-c", "Release", "-r", "win-x64", "-o", f"v{version}",
                 "--no-self-contained", "-p:PublishSingleFile=true", f"-p:Version={version}.0.0", "--nologo"],
                cwd=cls.build, check=True, timeout=120,
            )
        cls.old = (cls.build / "v1/SubStudio.exe").read_bytes()
        cls.new = (cls.build / "v2/SubStudio.exe").read_bytes()

    def setUp(self):
        self.home = Path(self.enterContext(TemporaryDirectory())) / "深海 SubStudio"
        self.home.mkdir()
        self.files = {
            "SubStudio.exe": self.new,
            "Agent.cmd": b"new agent",
            "app/runtime/python.exe": self.new,
            "app/runtime/browsers/chromium_headless_shell-1/bin/chrome-headless-shell.exe": b"browser",
            "app/web/index.html": b"html",
            "app/web/studio.js": b"studio",
            **{f"app/{name}.py": b"new" for name in (
                "agent", "server", "installation", "studio", "renderer", "campaign_import", "save_reader"
            )},
        }
        manifest = "\n".join(key[4:] for key in self.files if key.startswith("app/"))
        self.files["app/.package-files"] = manifest.encode()
        for name, value in {**self.files, "SubStudio.exe": self.old, "Agent.cmd": b"old agent",
                            "app/server.py": b"old", "app/obsolete.py": b"removed",
                            "app/.package-files": (manifest + "\nobsolete.py").encode()}.items():
            self.put(name, value)
        self.user_files = ["Projects/旗舰.sub", "Save/sub/原艇.sub", ".editor.json", "备忘录.txt", "app/自建/设备.xml"]
        for name in self.user_files:
            self.put(name, name.encode())

    def put(self, name, data):
        path = self.home / name
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_bytes(data)

    def package(self, extra=None):
        with ZipFile(self.home / "input.zip", "w") as archive:
            for name, value in self.files.items():
                archive.writestr("SubStudio/" + name, value)
            if extra is not None:
                archive.writestr(extra, b"invalid")

    def execute(self, action, value="2.0.0", *, fail=False):
        result = subprocess.run([self.home / "SubStudio.exe", action, value], cwd=self.home,
                                capture_output=True, encoding="utf8", errors="replace", timeout=30)
        self.assertEqual(result.returncode, int(fail), result.stdout + result.stderr)
        return result.stdout.strip()

    def check_user_files(self):
        for name in self.user_files:
            self.assertEqual((self.home / name).read_bytes(), name.encode())

    def check_installed(self, *, restarted):
        end = monotonic() + 12
        while any(self.home.glob(".substudio-update-*")) and monotonic() < end:
            sleep(.05)
        self.assertFalse(list(self.home.glob(".substudio-update-*")))
        self.assertEqual((self.home / "SubStudio.exe").read_bytes(), self.new)
        self.assertEqual((self.home / "app/server.py").read_bytes(), b"new")
        self.assertEqual((self.home / "Agent.cmd").read_bytes(), b"new agent")
        self.assertFalse((self.home / "app/obsolete.py").exists())
        if restarted:
            self.assertEqual((self.home / "opened").read_text(), "2.0.0.0")
        else:
            self.assertFalse((self.home / "opened").exists())
        self.check_user_files()

    def test_install_and_restart(self):
        self.package()
        self.execute("restart")
        self.check_installed(restarted=True)

    def test_install_from_short_path(self):
        import win32api

        alias = Path(win32api.GetShortPathName(str(self.home)))
        if alias == self.home.resolve():
            self.skipTest("当前卷未生成短文件名。")
        self.home = alias
        self.package()
        self.execute("restart")
        self.check_installed(restarted=True)

    def test_install_on_exit_without_reopening(self):
        (self.home / "app/自建/设备.xml").chmod(stat.S_IREAD)
        self.package()
        self.execute("exit")
        self.check_installed(restarted=False)
        self.assertFalse(os.access(self.home / "app/自建/设备.xml", os.W_OK))

    def test_rollback_after_locked_file_or_failed_launch(self):
        self.package()
        for action in ("lock", "fail", "early"):
            with self.subTest(action=action):
                stage = self.execute("extract")
                result = self.execute(action, stage, fail=True)
                self.assertIn("IOException", result)
                if action == "fail":
                    self.assertIn("launch failed", result)
                if action == "early":
                    self.assertEqual((self.home / "stopped").read_text(), "2.0.0.0")
                self.assertEqual((self.home / "SubStudio.exe").read_bytes(), self.old)
                self.assertEqual((self.home / "app/server.py").read_bytes(), b"old")
                self.assertEqual((self.home / "Agent.cmd").read_bytes(), b"old agent")
                self.assertTrue((self.home / "app/obsolete.py").is_file())
                self.check_user_files()
                self.execute("cleanup", stage)
                self.assertFalse(Path(stage).exists())

    def test_timeout_keeps_running_program_and_recovery_directory(self):
        self.package()
        stage = Path(self.execute("extract"))
        self.assertIn("TimeoutException", self.execute("slow", stage, fail=True))
        self.execute("cleanup", str(stage))
        self.assertFalse((stage / "package.zip").exists())
        self.assertEqual((stage / "previous/SubStudio.exe").read_bytes(), self.old)
        self.assertEqual((self.home / "SubStudio.exe").read_bytes(), self.new)
        end = monotonic() + 6
        while not (self.home / "stopped").exists() and monotonic() < end:
            sleep(.05)
        self.assertEqual((self.home / "stopped").read_text(), "2.0.0.0")
        self.check_user_files()

    def test_reject_incomplete_changed_or_cancelled_update(self):
        self.put("input.zip", b"not a package")
        self.execute("extract", fail=True)
        self.package()
        self.assertIn("OperationCanceled", self.execute("cancel", fail=True))
        self.execute("extract", "2.0.1", fail=True)
        self.execute("remove", fail=True)
        self.files["app/broken"] = b"runtime"
        self.files["app/.package-files"] += b"\nbroken"
        self.package()
        self.assertIn("InvalidDataException", self.execute("restart", fail=True))
        self.files["app/.package-files"] += b"\nmissing.py"
        self.package()
        self.execute("extract", fail=True)
        self.assertFalse(list(self.home.glob(".substudio-update-*")))

    def test_keep_user_file_when_release_adds_a_file_with_same_name(self):
        self.files["app/自建/设备.xml"] = b"new file"
        self.files["app/.package-files"] += "\n自建/设备.xml".encode()
        self.package()
        stage = self.execute("extract")
        self.assertIn("IOException", self.execute("fail", stage, fail=True))
        self.check_user_files()
        self.assertEqual((self.home / "SubStudio.exe").read_bytes(), self.old)
        self.execute("cleanup", stage)

    def test_cleanup_skips_recovery_and_foreign_directories(self):
        self.package()
        stage = Path(self.execute("extract"))
        self.assertTrue((stage / "package.zip").is_file())
        previous = stage / "previous"
        previous.mkdir()
        self.execute("--clean-update", stage.name)
        self.assertTrue(previous.is_dir())
        previous.rmdir()
        self.execute("--clean-update", stage.name)
        self.assertFalse(stage.exists())
        decoy = self.home / (".substudio-update-" + "1" * 32)
        decoy.mkdir()
        (decoy / "package.zip").write_bytes(b"user archive")
        self.execute("--clean-update", decoy.name)
        self.assertEqual((decoy / "package.zip").read_bytes(), b"user archive")

    def test_reject_unsafe_paths_and_unknown_installation(self):
        symlink = ZipInfo("SubStudio/app/link")
        symlink.external_attr = (stat.S_IFLNK | 0o777) << 16
        for entry in ("SubStudio/app/../../escape", "SubStudio/app/bin:stream", "SubStudio/app/AUX.txt",
                      "SubStudio/app/../Agent.cmd", "SubStudio/app/agent.PY", "SubStudio/Projects/旗舰.sub",
                      "SubStudio/app/dir. /test.py", "SubStudio/app/C:\\out", symlink):
            with self.subTest(path=entry):
                self.package(entry)
                self.execute("extract", fail=True)
                self.assertFalse(list(self.home.glob(".substudio-update-*")))
        self.execute("cleanup", str(self.home / "Projects"))
        self.check_user_files()
        self.put("server.py", b"development")
        self.package()
        self.execute("extract", fail=True)
