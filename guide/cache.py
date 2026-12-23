from __future__ import annotations

import json
import time
from pathlib import Path

from ..common.cache import atomic_write_bytes, atomic_write_text, clear_directory

GUIDE_CACHE_TTL = 7 * 24 * 60 * 60  # 一周


class GuideCache:
    """Arona 攻略图缓存：按 hash 存图，并记录名称到缓存文件的映射。"""

    TTL = GUIDE_CACHE_TTL

    def __init__(self, cache_root: str | Path):
        self.dir = Path(cache_root) / "arona"
        self.index_path = self.dir / "index.json"
        self.dir.mkdir(parents=True, exist_ok=True)

    def _load_index(self) -> dict:
        try:
            data = json.loads(self.index_path.read_text(encoding="utf-8"))
        except (OSError, ValueError):
            return {}
        return data if isinstance(data, dict) else {}

    def _save_index(self, index: dict):
        atomic_write_text(
            self.index_path,
            json.dumps(index, ensure_ascii=False),
        )

    def get(self, name: str) -> Path | None:
        entry = self._load_index().get(name)
        if not isinstance(entry, dict):
            return None

        timestamp = entry.get("ts")
        if not isinstance(timestamp, (int, float)):
            return None
        if time.time() - timestamp > self.TTL:
            return None

        filename = entry.get("file")
        if not isinstance(filename, str) or Path(filename).name != filename:
            return None

        path = self.dir / filename
        return path if path.is_file() else None

    def save_image(self, filename: str, data: bytes) -> Path:
        path = self.dir / filename
        if not path.is_file():
            atomic_write_bytes(path, data)
        return path

    def put(self, name: str, path: Path):
        """更新名称映射，并顺带清理过期条目和不再被引用的图片。"""
        now = time.time()
        index = self._load_index()
        index[name] = {"file": path.name, "ts": int(now)}

        fresh: dict = {}
        for key, entry in index.items():
            if not isinstance(entry, dict):
                continue
            timestamp = entry.get("ts")
            filename = entry.get("file")
            if not isinstance(timestamp, (int, float)):
                continue
            if not isinstance(filename, str) or Path(filename).name != filename:
                continue
            if now - timestamp > self.TTL:
                continue
            if not (self.dir / filename).is_file():
                continue
            fresh[key] = entry

        self._save_index(fresh)

        referenced = {entry["file"] for entry in fresh.values()}
        for file in self.dir.iterdir():
            if file.is_dir() or file.name == "index.json":
                continue
            if file.name not in referenced:
                try:
                    file.unlink()
                except OSError:
                    pass

    def clear(self) -> int:
        return clear_directory(self.dir)
