from __future__ import annotations

import asyncio
import json

import aiohttp

from astrbot.api import logger

ARONA_API = "https://arona.diyigemt.com/api/v2"
ARONA_CDN = "https://arona.cdn.diyigemt.com/image"


def image_url(item: dict) -> str:
    content = str(item.get("content") or "").strip()
    if not content:
        raise ValueError("Arona 返回的图片 content 为空")
    if content.startswith(("http://", "https://")):
        return content
    if content.startswith("//"):
        return "https:" + content
    if content.startswith("/s/"):
        return f"{ARONA_CDN}{content}"
    if not content.startswith("/"):
        content = "/" + content
    return f"{ARONA_CDN}/s{content}"


class AronaClient:
    """Arona 攻略 API 与图片下载。"""

    QUERY_TIMEOUT = aiohttp.ClientTimeout(total=12, connect=4, sock_read=8)
    IMAGE_TIMEOUT = aiohttp.ClientTimeout(total=30, connect=5)

    async def query(self, session: aiohttp.ClientSession, name: str) -> dict:
        last_error = None
        for attempt in range(2):
            try:
                async with session.get(
                    f"{ARONA_API}/image",
                    params={"name": name},
                    timeout=self.QUERY_TIMEOUT,
                ) as response:
                    text = await response.text()
                    if response.status != 200:
                        raise RuntimeError(
                            f"HTTP {response.status}: {text[:200]}"
                        )
                    data = json.loads(text)
                    if not isinstance(data, dict):
                        raise RuntimeError("接口响应不是 JSON 对象")
                    return data
            except Exception as e:
                last_error = e
                if attempt == 0:
                    logger.warning(f"[Arona] 请求失败，重试：{e!r}")
                    await asyncio.sleep(0.5)

        logger.error(f"[Arona] 请求失败：{last_error!r}")
        raise last_error

    async def download_image(
        self,
        session: aiohttp.ClientSession,
        url: str,
    ) -> bytes:
        last_error = None
        for attempt in range(2):
            try:
                async with session.get(
                    url,
                    timeout=self.IMAGE_TIMEOUT,
                ) as response:
                    if response.status != 200:
                        text = await response.text()
                        raise RuntimeError(
                            f"HTTP {response.status}: {text[:200]}"
                        )
                    return await response.read()
            except Exception as e:
                last_error = e
                if attempt == 0:
                    logger.warning(f"[Arona] 图片下载失败，重试：{e!r}")
                    await asyncio.sleep(0.5)

        raise last_error
