import os
import secrets
import shutil
import subprocess
from dataclasses import dataclass
from pathlib import Path

import save_reader
from blueprint import decode
from campaign_output import CampaignOutput
from installation import BASE, PORTABLE
from scene import Scene

TOOL = BASE / "desktop/ReadCampaign.ps1"
READER_ENV = "SUBSTUDIO_CAMPAIGN_READER"


def read_campaign(path: Path, game: Path):
    """读取 .save 战役存档。默认用纯 Python 解析；设为 powershell 可回退到内置脚本。"""
    reader = os.environ.get(READER_ENV, "python").strip().casefold()
    if reader in ("", "python"):
        return save_reader.read_save(path)
    if reader == "powershell":
        return _read_with_powershell(path, game)
    raise ValueError(f"未知的战役存档读取器「{reader}」，{READER_ENV} 只能设为 python 或 powershell。")


def _read_with_powershell(path: Path, game: Path):
    bundled = BASE / "runtime/powershell/pwsh.exe"
    if PORTABLE and not bundled.is_file():
        raise ValueError("缺少内置 PowerShell，请完整解压 SubStudio。")
    shell = str(bundled) if PORTABLE else shutil.which("pwsh.exe")
    if not shell:
        raise ValueError("提取战役潜艇需要 PowerShell 7.4 或更高版本。")
    if not TOOL.is_file():
        raise ValueError(f"找不到战役存档读取工具 {TOOL.name}，请检查 SubStudio 的安装目录。")
    stage = path.parent / "submarine"
    proc = subprocess.run(
        [
            shell, "-NoLogo", "-NoProfile", "-NonInteractive", "-File", TOOL,
            "-SavePath", path, "-GameDir", game, "-SubDir", stage,
        ],
        capture_output=True,
        encoding="utf-8",
        creationflags=subprocess.CREATE_NO_WINDOW,
    )
    if proc.returncode:
        detail = proc.stderr.strip()
        raise ValueError(detail or "无法读取战役存档。")
    return proc.stdout.strip(), (stage / "main.sub").read_bytes()


@dataclass
class Pending:
    save: str
    ship: bytes
    plan: dict


class CampaignImports:
    def __init__(self, studio, desktop=None):
        self.studio = studio
        self.output = CampaignOutput(studio.library, studio.version, desktop)
        self.pending: dict[str, Pending] = {}

    def inspect(self, path, name):
        mode, ship = read_campaign(path, self.studio.game)
        plan = self.output.plan(name, ship)
        token = secrets.token_urlsafe(18)
        with self.studio.lock:
            self.pending[token] = Pending(name, ship, plan)
        return dict(token=token, mode=mode, save=name, **plan)

    def cancel(self, token):
        with self.studio.lock:
            self.pending.pop(token, None)

    def _get(self, token):
        if token not in self.pending:
            raise ValueError("找不到这份存档，请重新选择。")
        return self.pending[token]

    def preview(self, token):
        with self.studio.lock:
            record = self._get(token)
            catalog = self.studio.catalog
            revision = self.studio.revision
            catalog_revision = self.studio.catalog_revision
        return dict(Scene(decode(record.ship), catalog).data(), revision=revision, catalogRevision=catalog_revision)

    def extract(self, token, destination):
        if destination not in ("desktop", "local"):
            raise ValueError("请选择桌面或本地 Mod。")
        with self.studio.lock:
            record = self._get(token)
            self.studio.index.result()
            result = self.output.extract(record.save, record.ship, destination, record.plan)
            self.pending.pop(token)
            library = self.studio.library
            library.refresh(self.studio.catalog)
            target = Path(result["path"] if destination == "local" else result["reference"])
            result["key"] = next((key for key, path in library.paths.items() if path == target), None)
            return result
