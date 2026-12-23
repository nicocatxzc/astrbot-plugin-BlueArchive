from __future__ import annotations

import asyncio
import re
import time
from pathlib import Path

from ..common.cache import atomic_write_bytes, clear_directory

SCHEDULE_CACHE_TTL = 60 * 60  # 一小时


class ScheduleCache:
    """GameKee 排期图的成对缓存（actor + active）。"""

    TTL = SCHEDULE_CACHE_TTL
    _locks: dict[str, asyncio.Lock] = {}

    def __init__(self, directory: str | Path):
        self.dir = Path(directory)
        self.dir.mkdir(parents=True, exist_ok=True)

        key = str(self.dir.resolve())
        if key not in self._locks:
            self._locks[key] = asyncio.Lock()
        self.lock = self._locks[key]

    def get(self, max_age: float | None = TTL) -> tuple[Path, Path] | None:
        """
        查找最新的成对缓存（actor + active，时间戳和扩展名都相同）。
        max_age 为 None 时忽略有效期，用于数据源失败时的过期缓存回退。
        """
        pairs: dict[tuple[int, str], tuple[Path, Path]] = {}
        for actor in self.dir.glob("actor-*.*"):
            match = re.fullmatch(r"actor-(\d+)\.(png|webp)", actor.name)
            if not match:
                continue
            active = self.dir / (
                f"active-{match.group(1)}.{match.group(2)}"
            )
            if active.is_file():
                pairs[(int(match.group(1)), match.group(2))] = (actor, active)

        if not pairs:
            return None

        pair = pairs[max(pairs)]
        if max_age is not None:
            newest_mtime = max(path.stat().st_mtime for path in pair)
            if time.time() - newest_mtime > max_age:
                return None
        return pair

    def save(
        self,
        first_data: bytes,
        second_data: bytes,
        extension: str,
    ) -> tuple[Path, Path]:
        timestamp = int(time.time())
        first_path = self.dir / f"actor-{timestamp}.{extension}"
        second_path = self.dir / f"active-{timestamp}.{extension}"

        for path, data in (
            (first_path, first_data),
            (second_path, second_data),
        ):
            atomic_write_bytes(path, data)

        return first_path, second_path

    def cleanup(self):
        """删除超过有效期的 actor / active 文件（包括旧的 png 缓存）。"""
        now = time.time()
        for path in self.dir.iterdir():
            if not path.name.startswith(("actor-", "active-")):
                continue
            try:
                if now - path.stat().st_mtime > self.TTL:
                    path.unlink()
            except OSError:
                pass

    def clear(self) -> int:
        return clear_directory(self.dir)
