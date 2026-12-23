from __future__ import annotations

import re
from typing import Any

from ..gamekee import (
    GameKeeClient,
    parse_content,
    resolve_content_url,
)


class StageFetchError(RuntimeError):
    """GameKee 关卡数据获取失败。"""


class StageNotFoundError(StageFetchError):
    """章节或关卡不存在。"""


class GameKeeStageFetcher:
    """GameKee 主线关卡攻略接口客户端。

    主页面 /ba/second/50284 使用章节树接口；每个章节页先请求
    /v1/content/detail/{content_id}，再请求 content_cdn 指向的 JSON。
    """

    MAIN_PAGE_URL = GameKeeClient.MAIN_PAGE_URL
    TREE_API = "https://www.gamekee.com/v1/entry/treesByPidV1"
    TREE_PID = 50284
    DETAIL_API = "https://www.gamekee.com/v1/content/detail/{content_id}"

    def __init__(self, client: GameKeeClient | None = None):
        self.client = client or GameKeeClient()

    async def fetch_chapter_tree(self) -> dict[int, int]:
        """从主页面使用的章节树接口取 ``第N章 -> content_id``。"""
        async with self.client.session() as session:
            tree = await self.client.get_json(
                session,
                self.TREE_API,
                params={"pid": str(self.TREE_PID)},
                headers={"Referer": self.MAIN_PAGE_URL},
            )

        if tree.get("code") != 0:
            raise StageFetchError(
                f"GameKee 章节树请求失败：{tree.get('msg', '未知错误')}"
            )

        data = tree.get("data")
        if not isinstance(data, dict):
            raise StageFetchError("GameKee 章节树数据格式异常")

        chapters: dict[int, int] = {}

        def walk(node: Any):
            if not isinstance(node, dict):
                return
            content_id = node.get("content_id")
            name = node.get("name")
            if content_id and isinstance(name, str):
                match = re.search(r"第\s*(\d+)\s*章", name)
                if match:
                    chapters[int(match.group(1))] = int(content_id)
            for child in node.get("child") or []:
                walk(child)

        walk(data)
        if not chapters:
            raise StageFetchError("GameKee 章节树里没有找到章节")
        return chapters

    async def fetch_chapter_content(self, content_id: int) -> dict:
        """获取章节详情和序列化的 content JSON。"""
        article_url = f"https://www.gamekee.com/ba/{content_id}.html"
        detail_headers = {"Referer": article_url}

        async with self.client.session() as session:
            detail = await self.client.get_json(
                session,
                self.DETAIL_API.format(content_id=content_id),
                headers=detail_headers,
            )
            if detail.get("code") != 0:
                raise StageFetchError(
                    f"GameKee 章节详情请求失败："
                    f"{detail.get('msg', '未知错误')}"
                )

            data = detail.get("data")
            if not isinstance(data, dict):
                raise StageFetchError("GameKee 章节详情数据格式异常")

            content_url = resolve_content_url(data, content_id)
            content_response = await self.client.get_json(session, content_url)
            content = parse_content(content_response.get("content"))

            return {
                "content_id": content_id,
                "version": str(data.get("version") or ""),
                "content": content,
            }
