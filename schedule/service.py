from __future__ import annotations

from pathlib import Path

from astrbot.api import logger

from ..common.options import get_image_options
from ..common.reply import Reply
from .cache import ScheduleCache
from .gamekee import GameKeeArticleFetcher

SCHEDULE_CONFIG = {
    "国际服千里眼": {
        "content_id": 150045,
        "cache_dir": "global",
        "image_index": 0,
        "arona_name": "国际服未来视",
    },
    "国际服活动": {
        "content_id": 150045,
        "cache_dir": "global",
        "image_index": 1,
        "arona_name": "国际服活动",
    },
    "国服千里眼": {
        "content_id": 712953,
        "cache_dir": "cn",
        "image_index": 0,
        "arona_name": "国服未来视",
    },
    "国服活动": {
        "content_id": 712953,
        "cache_dir": "cn",
        "image_index": 1,
        "arona_name": "国服活动",
    },
}


class ScheduleService:
    """GameKee 国服/国际服卡池与活动排期，缓存有效期一小时。"""

    def __init__(self, cache_root: str | Path, config):
        self.cache_root = Path(cache_root)
        self.config = config

    async def query(self, name: str) -> Reply | None:
        info = SCHEDULE_CONFIG.get(name)
        if info is None:
            return None

        try:
            use_webp, quality, max_width = get_image_options(self.config)
            fetcher = GameKeeArticleFetcher(
                cache_dir=self.cache_root / info["cache_dir"],
                use_webp=use_webp,
                webp_quality=quality,
                webp_max_width=max_width,
            )
            actor, active = await fetcher.fetch(
                content_id=info["content_id"],
                game_alias="ba",
            )

            image_path = actor if info["image_index"] == 0 else active
            if not image_path.is_file():
                raise FileNotFoundError(f"GameKee 图片不存在：{image_path}")
            return Reply(image_path=image_path)

        except Exception as e:
            # GameKee 失败时由 main.py 回退到 Arona
            logger.error(f"[GameKee] 获取「{name}」失败：{e!r}")
            return None

    @staticmethod
    def arona_name(name: str) -> str:
        return SCHEDULE_CONFIG.get(name, {}).get("arona_name", name)

    def clear_cache(self) -> int:
        count = 0
        for region in {info["cache_dir"] for info in SCHEDULE_CONFIG.values()}:
            count += ScheduleCache(self.cache_root / region).clear()
        return count
