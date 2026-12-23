from __future__ import annotations

from dataclasses import dataclass
from pathlib import Path


@dataclass
class Reply:
    """服务层返回结果，由 main.py 转换成 AstrBot 消息组件。"""

    text: str | None = None
    image_path: Path | None = None
    image_url: str | None = None
    image_paths: list[Path] | None = None
