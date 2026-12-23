from __future__ import annotations

import asyncio
import re
from pathlib import Path
from urllib.parse import urlsplit

import aiohttp
from astrbot.api import logger

from ..common.image import to_webp
from ..common.options import get_image_options
from ..common.reply import Reply
from ..gamekee import find_stage_images
from .cache import StageCache
from .gamekee import GameKeeStageFetcher, StageNotFoundError

STAGE_PATTERN = re.compile(
    r"^(H?)\s*(\d+)\s*[-－—–]\s*(\d+)$",
    re.IGNORECASE,
)


def parse_stage_name(raw_name: str) -> tuple[int, str] | None:
    """识别 ``X-X`` / ``HX-X``，返回 (章节号, 规范化关卡名)。"""
    match = STAGE_PATTERN.fullmatch(raw_name.strip())
    if not match:
        return None

    chapter = int(match.group(2))
    stage = int(match.group(3))
    if chapter <= 0 or stage <= 0:
        return None

    prefix = match.group(1).upper()
    return chapter, f"{prefix}{chapter}-{stage}"


class StageService:
    """GameKee 主线关卡攻略，缓存永久保存，只能手动清空。"""

    def __init__(self, cache_root: str | Path, config):
        self.config = config
        self.cache = StageCache(cache_root)
        self.fetcher = GameKeeStageFetcher()

    async def query(self, chapter: int, stage_name: str) -> Reply | None:
        """返回关卡图片；GameKee 请求失败时返回 None 供上层回退 Arona。"""
        cached = self.cache.get_stage(stage_name)
        if cached is not None:
            logger.info(
                f"[GameKee-Stage] 命中关卡缓存「{stage_name}」：共 {len(cached)} 张"
            )
            return Reply(image_paths=cached)

        # 同一缓存目录的并发请求只获取一次，避免重复下载
        async with self.cache.lock:
            cached = self.cache.get_stage(stage_name)
            if cached is not None:
                return Reply(image_paths=cached)

            try:
                paths = await self._fetch_stage(chapter, stage_name)
            except StageNotFoundError as e:
                logger.info(f"[GameKee-Stage] {e}")
                return Reply(text=str(e))
            except Exception as e:
                logger.error(
                    f"[GameKee-Stage] 获取「{stage_name}」失败：{e!r}"
                )
                return None

            logger.info(
                f"[GameKee-Stage] 已缓存关卡「{stage_name}」：{len(paths)} 张"
            )
            return Reply(image_paths=paths)

    async def _fetch_stage(self, chapter: int, stage_name: str) -> list[Path]:
        chapters = self.cache.get_chapters()
        if not chapters:
            chapters = await self.fetcher.fetch_chapter_tree()
            self.cache.save_chapters(chapters)

        content_id = chapters.get(chapter)
        if content_id is None:
            raise StageNotFoundError("不存在该主线章节")

        chapter_data = self.cache.get_chapter(chapter)
        if chapter_data is None:
            chapter_data = await self.fetcher.fetch_chapter_content(content_id)
            self.cache.save_chapter(
                chapter,
                chapter_data["content_id"],
                chapter_data["version"],
                chapter_data["content"],
            )

        content = chapter_data["content"]
        image_urls = find_stage_images(content, stage_name)
        if not image_urls:
            raise StageNotFoundError("不存在该主线章节")

        return await self._download_images(image_urls, stage_name)

    async def _download_images(
        self,
        image_urls: list[str],
        stage_name: str,
    ) -> list[Path]:
        timeout = aiohttp.ClientTimeout(
            total=60,
            connect=10,
            sock_read=30,
        )
        async with self.fetcher.client.session(timeout=timeout) as session:
            raw_images = await asyncio.gather(
                *(
                    self.fetcher.client.download_bytes(session, url)
                    for url in image_urls
                )
            )

        use_webp, quality, max_width = get_image_options(self.config)
        images: list[tuple[bytes, str]] = []
        for url, data in zip(image_urls, raw_images):
            suffix = Path(urlsplit(url).path).suffix.lower()
            if suffix not in (".png", ".jpg", ".jpeg", ".webp"):
                suffix = ".png"
            extension = suffix.lstrip(".")

            if use_webp:
                try:
                    data = await asyncio.to_thread(
                        to_webp,
                        data,
                        quality,
                        max_width,
                    )
                    extension = "webp"
                except Exception as e:
                    logger.warning(
                        f"[GameKee-Stage] WebP 转换失败，回退原图：{e!r}"
                    )

            images.append((data, extension))

        return self.cache.save_stage(stage_name, images)

    def clear_cache(self) -> int:
        return self.cache.clear()
