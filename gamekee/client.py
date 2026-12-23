from __future__ import annotations

import asyncio
from typing import Any

import aiohttp
from astrbot.api import logger


class GameKeeClient:
    """GameKee 公共 HTTP 客户端：请求头、重试、JSON 和图片下载。"""

    SITE_URL = "https://www.gamekee.com/"
    MAIN_PAGE_URL = "https://www.gamekee.com/ba/second/50284"

    def __init__(
        self,
        timeout: aiohttp.ClientTimeout | None = None,
    ):
        self.headers = {
            "Accept": "application/json, text/plain, */*",
            "Accept-Language": "zh-CN,zh-TW;q=0.9,zh;q=0.8",
            "Referer": self.SITE_URL,
            "User-Agent": (
                "Mozilla/5.0 (Windows NT 10.0; Win64; x64) "
                "AppleWebKit/537.36 (KHTML, like Gecko) "
                "Chrome/151.0.0.0 Safari/537.36"
            ),
            "game-alias": "ba",
            "lang": "zh-cn",
            "device-num": "1",
            "X-Requested-With": "XMLHttpRequest",
        }
        self.timeout = timeout or aiohttp.ClientTimeout(
            total=30,
            connect=10,
            sock_read=20,
        )

    def session(
        self,
        timeout: aiohttp.ClientTimeout | None = None,
    ) -> aiohttp.ClientSession:
        """创建带 GameKee 公共请求头的会话。"""
        return aiohttp.ClientSession(
            timeout=timeout or self.timeout,
            headers=self.headers,
        )

    async def get_json(
        self,
        session: aiohttp.ClientSession,
        url: str,
        params: dict | None = None,
        headers: dict[str, str] | None = None,
    ) -> Any:
        """GET JSON，网络错误时重试 2 次。"""
        last_error: Exception | None = None
        for attempt in range(3):
            try:
                async with session.get(
                    url,
                    params=params,
                    headers=headers,
                ) as response:
                    if response.status != 200:
                        text = await response.text()
                        raise RuntimeError(
                            f"HTTP {response.status}: {url}\n"
                            f"{text[:300]}"
                        )

                    try:
                        return await response.json(content_type=None)
                    except Exception as e:
                        text = await response.text()
                        raise RuntimeError(
                            f"JSON 解析失败: {url}\n{text[:300]}"
                        ) from e

            except (aiohttp.ClientError, asyncio.TimeoutError, RuntimeError) as e:
                last_error = e
                if attempt < 2:
                    logger.warning(
                        f"[GameKee] 请求失败，重试（{attempt + 1}/2）：{e!r}"
                    )
                    await asyncio.sleep(1 + attempt)

        raise last_error  # type: ignore[misc]

    async def download_bytes(
        self,
        session: aiohttp.ClientSession,
        url: str,
    ) -> bytes:
        """下载图片字节，网络错误时重试 2 次。"""
        headers = {
            "Referer": "https://www.gamekee.com/",
            "Accept": (
                "image/avif,image/webp,image/apng,image/svg+xml,"
                "image/*,*/*;q=0.8"
            ),
        }
        last_error: Exception | None = None
        for attempt in range(3):
            try:
                async with session.get(url, headers=headers) as response:
                    if response.status != 200:
                        text = await response.text()
                        raise RuntimeError(
                            f"图片下载失败 HTTP {response.status}: {url}\n"
                            f"{text[:200]}"
                        )
                    return await response.read()
            except (aiohttp.ClientError, asyncio.TimeoutError, RuntimeError) as e:
                last_error = e
                if attempt < 2:
                    logger.warning(
                        f"[GameKee] 图片下载失败，重试"
                        f"（{attempt + 1}/2）：{e!r}"
                    )
                    await asyncio.sleep(1 + attempt)

        raise last_error  # type: ignore[misc]
