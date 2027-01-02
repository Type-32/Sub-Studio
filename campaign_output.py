import os
from datetime import date
from functools import cached_property
from itertools import count
from pathlib import Path

from blueprint import Library, atomic_save, validate_name
from save_reader import decode_player, valid_filename


def _desktop_directory() -> Path:
    import pywintypes
    from win32com.shell import shell, shellcon

    try:
        return Path(shell.SHGetKnownFolderPath(shellcon.FOLDERID_Desktop, shellcon.KF_FLAG_DONT_VERIFY, None))
    except (pywintypes.com_error, pywintypes.error) as exc:
        raise OSError("无法获取当前用户的桌面目录。") from exc


def _units(text):
    return len(text.encode("utf-16-le")) // 2


def _shorten(text, limit):
    return text.encode("utf-16-le")[: 2 * limit].decode("utf-16-le", "ignore").rstrip(" .")


def _available(folder, save, stamp, boat, *, package=False, original=None):
    for i in count(1):
        suffix = (f" ({i})" if i > 1 else "") + ("" if package else ".sub")
        available = (30 if package else 255) - _units(suffix + stamp + " ")
        label = save
        if _units(label) + _units(boat[0]) > available:
            label = _shorten(save, available - min(_units(boat), 8))
        stem = _shorten(boat, available - _units(label))
        name = f"{label}{stamp} {stem}{suffix}"
        path = folder / name
        if not os.path.lexists(path):
            return name
        if original is not None and not path.is_symlink() and path.is_file():
            if path.stat().st_size == len(original) and path.read_bytes() == original:
                return name


class CampaignOutput:
    def __init__(self, library: Library, version: str, desktop: Path | None = None):
        self.library = library
        self.version = version
        self._desktop = desktop

    @cached_property
    def desktop(self):
        return Path(self._desktop).resolve() if self._desktop is not None else _desktop_directory()

    def _prepare(self, save_name, ship):
        if not isinstance(save_name, str) or not save_name.lower().endswith(".save"):
            raise ValueError("请选择 .save 战役存档。")
        save = save_name[:-5]
        root = decode_player(ship)
        boat = root.get("name", "")
        if not valid_filename(save, ".save") or not valid_filename(boat, ".sub"):
            raise ValueError("存档名或主艇名称无效，请检查文件名。")
        today = date.today()
        stamp = f"{today:%y}.{today.month}.{today.day}"
        return root, dict(
            name=boat,
            desktopName=_available(self.desktop, save, stamp, boat),
            modName=validate_name(_available(self.library.locals, save, stamp, boat, package=True)),
            referenceName=_available(self.library.extracted, save, stamp, boat, original=ship),
        )

    def plan(self, save_name: str, ship: bytes) -> dict:
        return self._prepare(save_name, ship)[1]

    def extract(self, save_name: str, ship: bytes, destination: str, plan: dict | None = None) -> dict:
        if destination not in ("desktop", "local"):
            raise ValueError("请选择桌面或本地 Mod。")
        root, names = self._prepare(save_name, ship)
        keys = ("desktopName" if destination == "desktop" else "modName", "referenceName")
        if plan is not None and any(plan[key] != names[key] for key in keys):
            raise ValueError("目标文件名已变化，请重新选择存档。")

        reference = self.library.extracted / names["referenceName"]
        reference.parent.mkdir(parents=True, exist_ok=True)
        created = not reference.exists()
        if created:
            atomic_save(reference, ship)
        try:
            if destination == "desktop":
                path = self.desktop / names["desktopName"]
                self.desktop.mkdir(parents=True, exist_ok=True)
                atomic_save(path, ship)
            else:
                root.set("name", names["modName"])
                path = self.library.publish(root, self.version)
        except (OSError, ValueError):
            if created:
                reference.unlink(missing_ok=True)
            raise
        return dict(path=str(path), reference=str(reference), folder=str(path.parent), name=root.get("name"))
