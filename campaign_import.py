import secrets
from dataclasses import dataclass
from pathlib import Path

from campaign_output import CampaignOutput
from save_reader import decode_player, read_save
from scene import Scene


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
        mode, ship = read_save(path)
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
        return dict(Scene(decode_player(record.ship), catalog).data(), revision=revision, catalogRevision=catalog_revision)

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
