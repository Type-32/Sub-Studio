import json
from pathlib import Path

from blueprint import atomic_save

DEFAULTS = {
    "snapping": {
        "grid": True,
        "edges": True,
        "centers": True,
        "equal": True,
        "surfaces": True,
        "wires": True,
        "distances": True,
        "tolerance": 6,
    },
    "arrange": {
        "reference": "selection",
        "basis": "gaps",
        "fixed": False,
        "spacing": 16,
        "centerAxis": "both",
        "axis": "x",
    },
    "circuit": {"columnGap": 32, "rowGap": 16, "route": True},
}

_CHOICES = {
    "reference": ("selection", "first", "last", "room"),
    "basis": ("gaps", "centers"),
    "centerAxis": ("both", "x", "y"),
    "axis": ("x", "y"),
}

_LIMITS = {"tolerance": (2, 14), "spacing": (0, 2147483647), "columnGap": (0, 1024), "rowGap": (0, 1024)}


def _merge(current, changes):
    if not isinstance(changes, dict):
        raise ValueError("设置应按分组提供")
    result = {key: values.copy() for key, values in current.items()}
    for group, values in changes.items():
        if group not in result:
            raise ValueError(f"未知的设置分组 {group}")
        if not isinstance(values, dict):
            raise ValueError(f"{group} 应为设置对象")
        for key, value in values.items():
            name = f"{group}.{key}"
            if key not in result[group]:
                raise ValueError(f"未知设置 {name}")
            if key in _CHOICES:
                if value not in _CHOICES[key]:
                    raise ValueError(f"{name} 可选值为 {', '.join(_CHOICES[key])}")
            elif key in _LIMITS:
                low, high = _LIMITS[key]
                if type(value) is not int or not low <= value <= high:
                    raise ValueError(f"{name} 应为 {low} 至 {high} 之间的整数")
            elif not isinstance(value, bool):
                raise ValueError(f"{name} 应为布尔值")
            result[group][key] = value
    return result


class Preferences:
    def __init__(self, path: Path):
        self.path = path
        self.revision = 0
        stored = json.loads(path.read_text(encoding="utf-8")) if path.is_file() else {}
        self._values = _merge(DEFAULTS, stored)

    def read(self):
        return {key: values.copy() for key, values in self._values.items()}

    def update(self, changes):
        updated = _merge(self._values, changes)
        if updated != self._values:
            self.path.parent.mkdir(parents=True, exist_ok=True)
            atomic_save(self.path, json.dumps(updated, indent=2).encode(), replace=True)
            self._values = updated
            self.revision += 1
        return self.read()
