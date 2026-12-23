from __future__ import annotations

import asyncio
from pathlib import Path

from astrbot.api import logger

from ..common.image import to_webp
from ..gamekee import (
    GameKeeClient,
    find_large_images,
    parse_content,
    resolve_content_url,
)
from .cache import ScheduleCache


class GameKeeArticleFetcher:
    """
    GameKee 文章图片获取器。

    流程：
    1. 请求 /v1/content/detail/{content_id}
    2. 从响应中获取 version / content_cdn
    3. 请求 content_cdn
    4. 递归解析 content JSON
    5. 找出 height > 2000px 的图片
    6. 取前两张，按配置转换为 WebP
    7. 本地缓存 1 小时；刷新失败时继续使用旧缓存
    """

    DETAIL_API = "https://www.gamekee.com/v1/content/detail/{content_id}"

    def __init__(
        self,
        cache_dir: str | Path = "cache",
        use_webp: bool = True,
        webp_quality: int = 80,
        webp_max_width: int = 1600,
        cache: ScheduleCache | None = None,
        client: GameKeeClient | None = None,
    ):
        self.cache = cache if cache is not None else ScheduleCache(cache_dir)
        self.cache_dir = self.cache.dir
        self.use_webp = use_webp
        self.webp_quality = webp_quality
        self.webp_max_width = webp_max_width
        self.client = client or GameKeeClient()

    async def fetch(
        self,
        content_id: int = 150045,
        game_alias: str = "ba",
    ) -> tuple[Path, Path]:
        """
        获取文章中的前两张 height > 2000 的图片。

        返回：
            (actor图片路径, active图片路径)
        """

        cached = self.cache.get()
        if cached is not None:
            return cached

        # 同一缓存目录的并发请求只刷新一次，避免同时写坏缓存文件
        async with self.cache.lock:
            cached = self.cache.get()
            if cached is not None:
                return cached

            try:
                return await self._fetch_remote(content_id, game_alias)
            except Exception as e:
                # 数据源暂时不可用时，过期缓存比直接报错更有用
                stale = self.cache.get(max_age=None)
                if stale is None:
                    raise
                logger.warning(f"[GameKee] 刷新失败，使用过期缓存：{e!r}")
                return stale

    async def _fetch_remote(
        self,
        content_id: int,
        game_alias: str,
    ) -> tuple[Path, Path]:
        async with self.client.session() as session:

            detail_url = self.DETAIL_API.format(content_id=content_id)

            detail_headers = {
                "game-alias": game_alias,
                "Referer": (
                    f"https://www.gamekee.com/{game_alias}/{content_id}.html"
                ),
            }

            detail = await self.client.get_json(
                session,
                detail_url,
                headers=detail_headers,
            )

            if detail.get("code") != 0:
                raise RuntimeError(
                    f"GameKee 文章详情请求失败: "
                    f"{detail.get('msg', '未知错误')}"
                )

            data = detail.get("data")

            if not isinstance(data, dict):
                raise RuntimeError("GameKee 返回的数据格式异常")

            content_url = resolve_content_url(data, content_id)
            content_response = await self.client.get_json(session, content_url)
            content = parse_content(content_response.get("content"))

            images = find_large_images(
                content,
                min_height=2000,
            )

            if len(images) < 2:
                raise RuntimeError(
                    f"文章中只找到 {len(images)} 张高度超过 2000px 的图片，"
                    f"无法获取前两张"
                )

            first_image = images[0]
            second_image = images[1]

            first_data, second_data = await asyncio.gather(
                self.client.download_bytes(session, first_image["src"]),
                self.client.download_bytes(session, second_image["src"]),
            )

            extension = "png"
            if self.use_webp:
                try:
                    first_data, second_data = await asyncio.gather(
                        asyncio.to_thread(
                            to_webp,
                            first_data,
                            self.webp_quality,
                            self.webp_max_width,
                        ),
                        asyncio.to_thread(
                            to_webp,
                            second_data,
                            self.webp_quality,
                            self.webp_max_width,
                        ),
                    )
                    extension = "webp"
                except Exception as e:
                    logger.warning(f"[GameKee] WebP 转换失败，回退原图：{e!r}")

            first_path, second_path = self.cache.save(
                first_data,
                second_data,
                extension,
            )
            self.cache.cleanup()

            return first_path, second_path
