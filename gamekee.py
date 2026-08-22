from __future__ import annotations

import asyncio
import json
import re
import time
from pathlib import Path
from typing import Any
from urllib.parse import urljoin

import aiohttp


class GameKeeArticleFetcher:
    """
    GameKee 文章图片获取器。

    流程：
    1. 请求 /v1/content/detail/{content_id}
    2. 从响应中获取 version / content_cdn
    3. 请求 content_cdn
    4. 递归解析 content JSON
    5. 找出 height > 2000px 的图片
    6. 取前两张：
       - 第一张 -> actor-{时间戳}.png
       - 第二张 -> active-{时间戳}.png
    7. 本地缓存 1 小时
    """

    DETAIL_API = "https://www.gamekee.com/v1/content/detail/{content_id}"

    CACHE_EXPIRE = 60 * 60  # 1小时

    def __init__(self, cache_dir: str | Path = "cache"):
        self.cache_dir = Path(cache_dir)
        self.cache_dir.mkdir(parents=True, exist_ok=True)

        # GameKee EdgeOne 防火墙要求的 Referer
        self.headers = {
            "Accept": "application/json, text/plain, */*",
            "Accept-Language": "zh-CN,zh-TW;q=0.9,zh;q=0.8",
            "Referer": "https://www.gamekee.com/",
            "User-Agent": (
                "Mozilla/5.0 (Windows NT 10.0; Win64; x64) "
                "AppleWebKit/537.36 (KHTML, like Gecko) "
                "Chrome/151.0.0.0 Safari/537.36"
            ),
        }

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

        # ---------------------------------------------------------
        # 1. 优先检查 1 小时内的缓存
        # ---------------------------------------------------------
        cached = self._get_valid_cache()

        if cached is not None:
            return cached

        # ---------------------------------------------------------
        # 2. 创建 HTTP Session
        # ---------------------------------------------------------
        timeout = aiohttp.ClientTimeout(
            total=30,
            connect=10,
            sock_read=20,
        )

        async with aiohttp.ClientSession(
            timeout=timeout,
            headers=self.headers,
        ) as session:

            # -----------------------------------------------------
            # 3. 获取文章详情
            # -----------------------------------------------------
            detail_url = self.DETAIL_API.format(content_id=content_id)

            # game-alias 是原请求中的重要参数/请求头
            detail_headers = {
                "game-alias": game_alias,
                "lang": "zh-cn",
                "device-num": "1",
                "X-Requested-With": "XMLHttpRequest",
                "Referer": f"https://www.gamekee.com/{game_alias}/{content_id}.html",
            }

            detail = await self._get_json(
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

            # -----------------------------------------------------
            # 4. 获取文章版本
            # -----------------------------------------------------
            version = data.get("version")

            if not version:
                raise RuntimeError("文章详情中没有找到 version")

            # 优先使用 API 返回的 content_cdn
            content_cdn = data.get("content_cdn")

            if not content_cdn:
                # 如果以后接口字段变化，可以自己重新构造
                content_cdn = (
                    f"//api-cdn.gamekee.com/"
                    f"wiki2.0/pro/{data['game_id']}/"
                    f"content/{content_id}.json?v={version}"
                )

            content_url = self._normalize_url(content_cdn)

            # -----------------------------------------------------
            # 5. 请求文章实际内容
            # -----------------------------------------------------
            content_response = await self._get_json(
                session,
                content_url,
            )

            content_raw = content_response.get("content")

            if not content_raw:
                raise RuntimeError("文章内容为空")

            # content 字段本身是 JSON 字符串
            if isinstance(content_raw, str):
                try:
                    content = json.loads(content_raw)
                except json.JSONDecodeError as e:
                    raise RuntimeError(
                        f"文章 content JSON 解析失败: {e}"
                    ) from e
            elif isinstance(content_raw, list):
                content = content_raw
            else:
                raise RuntimeError("文章 content 字段格式异常")

            # -----------------------------------------------------
            # 6. 递归查找图片
            # -----------------------------------------------------
            images = self._find_large_images(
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

            # -----------------------------------------------------
            # 7. 下载图片
            # -----------------------------------------------------
            timestamp = int(time.time())

            first_path = self.cache_dir / f"actor-{timestamp}.png"
            second_path = self.cache_dir / f"active-{timestamp}.png"

            await asyncio.gather(
                self._download_image(
                    session,
                    first_image["src"],
                    first_path,
                ),
                self._download_image(
                    session,
                    second_image["src"],
                    second_path,
                ),
            )

            # -----------------------------------------------------
            # 8. 清理旧缓存
            # -----------------------------------------------------
            self._cleanup_old_cache()

            return first_path, second_path

    # =============================================================
    # HTTP
    # =============================================================

    async def _get_json(
        self,
        session: aiohttp.ClientSession,
        url: str,
        headers: dict[str, str] | None = None,
    ) -> dict[str, Any]:
        """
        GET JSON。
        """

        async with session.get(
            url,
            headers=headers,
        ) as response:

            if response.status != 200:
                text = await response.text()

                raise RuntimeError(
                    f"HTTP {response.status}: {url}\n"
                    f"{text[:500]}"
                )

            try:
                return await response.json(content_type=None)

            except Exception as e:
                text = await response.text()

                raise RuntimeError(
                    f"JSON 解析失败: {url}\n"
                    f"{text[:500]}"
                ) from e

    async def _download_image(
        self,
        session: aiohttp.ClientSession,
        url: str,
        output_path: Path,
    ):
        """
        下载图片。

        同样携带：
            Referer: https://www.gamekee.com/
        """

        headers = {
            "Referer": "https://www.gamekee.com/",
            "Accept": "image/avif,image/webp,image/apng,image/svg+xml,image/*,*/*;q=0.8",
        }

        async with session.get(
            url,
            headers=headers,
        ) as response:

            if response.status != 200:
                raise RuntimeError(
                    f"图片下载失败 HTTP {response.status}: {url}"
                )

            # 先写临时文件，避免下载过程中留下损坏缓存
            temp_path = output_path.with_suffix(".tmp")

            with open(temp_path, "wb") as f:
                async for chunk in response.content.iter_chunked(1024 * 128):
                    f.write(chunk)

            temp_path.replace(output_path)

    # =============================================================
    # JSON 解析
    # =============================================================

    def _find_large_images(
        self,
        obj: Any,
        min_height: int = 2000,
    ) -> list[dict[str, Any]]:
        """
        递归遍历文章 JSON。

        只寻找类似：

        {
            "type": "image",
            "src": "...",
            "style": {
                "width": "2720px",
                "height": "8998px"
            }
        }

        的节点。

        按文章中的出现顺序返回。
        """

        result: list[dict[str, Any]] = []

        def walk(node: Any):
            if isinstance(node, dict):

                # 判断是否是图片节点
                if node.get("type") == "image":
                    src = node.get("src")

                    if src:
                        style = node.get("style") or {}

                        height = self._parse_px(
                            style.get("height")
                        )

                        # 有些情况下 height 可能直接存在节点上
                        if height is None:
                            height = self._parse_px(
                                node.get("height")
                            )

                        if height is not None and height > min_height:
                            result.append(
                                {
                                    "src": self._normalize_url(src),
                                    "height": height,
                                    "width": self._parse_px(
                                        style.get("width")
                                    ),
                                    "node": node,
                                }
                            )

                # 继续递归所有字段
                for value in node.values():
                    walk(value)

            elif isinstance(node, list):
                for item in node:
                    walk(item)

        walk(obj)

        return result

    @staticmethod
    def _parse_px(value: Any) -> int | None:
        """
        把：
            "8998px"
            "8998"
            8998

        转成：
            8998
        """

        if value is None:
            return None

        if isinstance(value, (int, float)):
            return int(value)

        if isinstance(value, str):
            match = re.search(r"(\d+(?:\.\d+)?)", value)

            if match:
                return int(float(match.group(1)))

        return None

    @staticmethod
    def _normalize_url(url: str) -> str:
        """
        GameKee 图片/API 经常返回 //cdn.xxx.com/xxx 的形式。

        转成 https://...
        """

        if url.startswith("//"):
            return "https:" + url

        if url.startswith("/"):
            return urljoin(
                "https://www.gamekee.com/",
                url,
            )

        return url

    # =============================================================
    # Cache
    # =============================================================

    def _get_valid_cache(
        self,
    ) -> tuple[Path, Path] | None:
        """
        检查：

            cache/actor-*.png
            cache/active-*.png

        是否存在 1 小时内的缓存。

        时间戳从文件名读取。
        """

        actor_files = list(
            self.cache_dir.glob("actor-*.png")
        )

        active_files = list(
            self.cache_dir.glob("active-*.png")
        )

        if not actor_files or not active_files:
            return None

        actor = self._get_latest_file(actor_files)
        active = self._get_latest_file(active_files)

        if actor is None or active is None:
            return None

        now = time.time()

        actor_age = now - actor.stat().st_mtime
        active_age = now - active.stat().st_mtime

        # 两个文件都必须在 1 小时内
        if (
            actor_age <= self.CACHE_EXPIRE
            and active_age <= self.CACHE_EXPIRE
        ):
            return actor, active

        return None

    @staticmethod
    def _get_latest_file(
        files: list[Path],
    ) -> Path | None:
        if not files:
            return None

        return max(
            files,
            key=lambda p: p.stat().st_mtime,
        )

    def _cleanup_old_cache(self):
        """
        删除超过 1 小时的缓存文件。
        """

        now = time.time()

        for path in self.cache_dir.glob(
            "actor-*.png"
        ):
            try:
                if now - path.stat().st_mtime > self.CACHE_EXPIRE:
                    path.unlink()
            except OSError:
                pass

        for path in self.cache_dir.glob(
            "active-*.png"
        ):
            try:
                if now - path.stat().st_mtime > self.CACHE_EXPIRE:
                    path.unlink()
            except OSError:
                pass