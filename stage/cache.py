from __future__ import annotations

import asyncio
import json
from pathlib import Path

from ..common.cache import (
    atomic_write_bytes,
    atomic_write_text,
    clear_directory,
)

_IMAGE_SUFFIXES = {".webp", ".png", ".jpg", ".jpeg"}


class StageCache:
    """GameKee 主线关卡攻略的永久缓存（只能手动清空）。

    每个关卡的图片放在 ``stage/<关卡名>/``，例如
    ``stage/30-1/1.webp``、``stage/H30-1/1.webp``。
    """

    _locks: dict[str, asyncio.Lock] = {}

    def __init__(self, cache_root: str | Path):
        self.dir = Path(cache_root) / "stage"
        self.chapters_path = self.dir / "chapters.json"
        self.dir.mkdir(parents=True, exist_ok=True)

        key = str(self.dir.resolve())
        if key not in self._locks:
            self._locks[key] = asyncio.Lock()
        self.lock = self._locks[key]

    @staticmethod
    def _read_json(path: Path, default):
        try:
            data = json.loads(path.read_text(encoding="utf-8"))
        except (OSError, ValueError):
            return default
        return data if isinstance(data, type(default)) else default

    @staticmethod
    def _write_json(path: Path, data) -> None:
        atomic_write_text(
            path,
            json.dumps(data, ensure_ascii=False),
        )

    def get_chapters(self) -> dict[int, int]:
        """读取缓存的 第N章 -> content_id 映射。"""
        data = self._read_json(self.chapters_path, {})
        chapters: dict[int, int] = {}
        for key, value in data.items():
            try:
                chapters[int(key)] = int(value)
            except (TypeError, ValueError):
                continue
        return chapters

    def save_chapters(self, chapters: dict[int, int]) -> None:
        self._write_json(
            self.chapters_path,
            {str(key): int(value) for key, value in chapters.items()},
        )

    def get_chapter(self, chapter: int) -> dict | None:
        """读取某章的 content 节点列表（包含来源和版本信息）。"""
        data = self._read_json(
            self.dir / f"chapter-{chapter}.json",
            {},
        )
        if not isinstance(data.get("content"), list):
            return None
        return data

    def save_chapter(
        self,
        chapter: int,
        content_id: int,
        version: str,
        content: list,
    ) -> None:
        self._write_json(
            self.dir / f"chapter-{chapter}.json",
            {
                "chapter": chapter,
                "content_id": content_id,
                "version": version,
                "content": content,
            },
        )

    def _stage_dir(self, stage_name: str) -> Path | None:
        if (
            not stage_name
            or stage_name in (".", "..")
            or "/" in stage_name
            or "\\" in stage_name
        ):
            return None
        return self.dir / stage_name

    def get_stage(self, stage_name: str) -> list[Path] | None:
        """读取某关卡的缓存图片；没有过期时间。"""
        stage_dir = self._stage_dir(stage_name)
        if stage_dir is None or not stage_dir.is_dir():
            return None

        paths = sorted(
            (
                path
                for path in stage_dir.iterdir()
                if path.is_file() and path.suffix.lower() in _IMAGE_SUFFIXES
            ),
            key=lambda path: (
                int(path.stem) if path.stem.isdigit() else 10**9,
                path.name,
            ),
        )
        return paths or None

    def save_stage(
        self,
        stage_name: str,
        images: list[tuple[bytes, str]],
    ) -> list[Path]:
        stage_dir = self._stage_dir(stage_name)
        if stage_dir is None:
            raise ValueError(f"非法关卡名：{stage_name!r}")
        stage_dir.mkdir(parents=True, exist_ok=True)

        paths: list[Path] = []
        new_names: set[str] = set()
        for i, (data, extension) in enumerate(images, 1):
            extension = extension.lstrip(".").lower()
            filename = f"{i}.{extension}"
            path = stage_dir / filename
            atomic_write_bytes(path, data)
            paths.append(path)
            new_names.add(filename)

        for child in stage_dir.iterdir():
            if child.is_file() and child.name not in new_names:
                try:
                    child.unlink()
                except OSError:
                    pass

        return paths

    def clear(self) -> int:
        return clear_directory(self.dir)
