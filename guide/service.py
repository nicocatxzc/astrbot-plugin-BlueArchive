from __future__ import annotations

import asyncio
import hashlib
import re
import time
from pathlib import Path

import aiohttp

from astrbot.api import logger

from ..common.image import to_webp
from ..common.options import get_image_options
from ..common.reply import Reply
from .arona import AronaClient, image_url
from .cache import GuideCache


class GuideService:
    """Arona 学生/活动攻略查询，缓存有效期一周。"""

    def __init__(self, cache_root: str | Path, config):
        self.config = config
        self.cache = GuideCache(cache_root)
        self.client = AronaClient()

    async def query(self, name: str) -> Reply:
        cached = self.cache.get(name)
        if cached is not None:
            logger.info(f"[Arona] 命中攻略缓存「{name}」：{cached.name}")
            return Reply(image_path=cached)

        async with aiohttp.ClientSession() as session:
            try:
                data = await self.client.query(session, name)
            except Exception as e:
                logger.error(f"[Arona] 查询「{name}」失败：{e!r}")
                return Reply(
                    text="请求失败：攻略数据源 Arona 暂时不可用，请稍后重试。"
                )

            code = data.get("code")

            if code == 200:
                items = data.get("data")
                if not isinstance(items, list) or not items:
                    return Reply(text="攻略查询结果为空，请稍后重试。")

                item = items[0]
                if not isinstance(item, dict):
                    return Reply(text="接口结构异常")

                if item.get("type") == "plain":
                    return Reply(text=str(item.get("content") or ""))

                try:
                    path = await self._cache_image(session, name, item)
                except Exception as e:
                    logger.warning(
                        f"[Arona] 攻略图片处理失败，回退到 URL 发送：{e!r}"
                    )
                    try:
                        return Reply(image_url=image_url(item))
                    except Exception as url_error:
                        logger.error(
                            f"[Arona] 攻略图片 URL 构造失败：{url_error!r}"
                        )
                        return Reply(text="攻略图片获取失败，请稍后重试。")

                return Reply(image_path=path)

            if code == 101:
                items = data.get("data") or []
                if not isinstance(items, list) or not items:
                    return Reply(text=f"没有找到有关「{name}」的攻略喵～")

                lines = [f"⚠️ 没有找到有关「{name}」的攻略，你是否指的是："]
                for i, item in enumerate(items, 1):
                    lines.append(f"  {i}. {item.get('name', '')}")
                lines.append(
                    f"请发送「{self.config.get('guide', '攻略')} 名称」重试。"
                )
                return Reply(text="\n".join(lines))

            logger.error(
                f"[Arona] 查询「{name}」返回异常：code={code}, "
                f"message={data.get('message')!r}"
            )
            return Reply(text=f"查询失败（code={code}）")

    async def _cache_image(self, session, name: str, item: dict) -> Path:
        use_webp, quality, max_width = get_image_options(self.config)
        url = image_url(item)

        digest = str(item.get("hash") or "").strip()
        if not re.fullmatch(r"[0-9a-fA-F]{32}", digest):
            digest = hashlib.md5(url.encode("utf-8")).hexdigest()

        original_suffix = Path(str(item.get("content") or "")).suffix.lower()
        if original_suffix not in (".png", ".jpg", ".jpeg", ".webp"):
            original_suffix = ".png"

        suffix = ".webp" if use_webp else original_suffix
        path = self.cache.dir / f"{digest}{suffix}"

        if not path.is_file():
            data = await self.client.download_image(session, url)
            if use_webp:
                try:
                    data = await asyncio.to_thread(
                        to_webp,
                        data,
                        quality,
                        max_width,
                    )
                except Exception as e:
                    logger.warning(
                        f"[Arona] WebP 转换失败，改为缓存原图：{e!r}"
                    )
                    suffix = original_suffix
                    path = self.cache.dir / f"{digest}{suffix}"

            if not path.is_file():
                path = self.cache.save_image(path.name, data)

        self.cache.put(name, path)
        return path

    def clear_cache(self) -> int:
        return self.cache.clear()
