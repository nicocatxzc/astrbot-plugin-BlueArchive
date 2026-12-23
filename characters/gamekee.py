"""GameKee 公共抓取逻辑（仅使用 Python 标准库）。

characters 目录下的两个爬虫共用此模块：
- update_characters.py：更新角色别名表；
- update_guides.py：更新角色评价攻略图片。
"""

from __future__ import annotations

import json
import time
from typing import Any, Iterator
from urllib.error import HTTPError, URLError
from urllib.request import Request, urlopen


GAMEKEE_BASE = "https://www.gamekee.com"
GAMEKEE_ENTRY_ID_CHARACTERS = 23941
GAMEKEE_ENTRY_ID_GUIDES = 137392
USER_AGENT = (
    "Mozilla/5.0 (Windows NT 10.0; Win64; x64) "
    "AppleWebKit/537.36 (KHTML, like Gecko) "
    "Chrome/151.0.0.0 Safari/537.36"
)


class GameKeeError(RuntimeError):
    """GameKee 请求或响应解析失败。"""


def normalize_url(url: str) -> str:
    """把 ``//cdn...``、``/path`` 转成 https 完整地址。"""
    if url.startswith("//"):
        return "https:" + url
    if url.startswith("/"):
        return "https://www.gamekee.com" + url
    return url


class GameKeeClient:
    """同步访问 GameKee 的公共客户端，带请求头、重试与解析。"""

    def __init__(self, *, timeout: float = 30, retries: int = 3) -> None:
        self.timeout = timeout
        self.retries = retries
        self.headers = {
            "Accept": "application/json, text/plain, */*",
            "Accept-Language": "zh-CN,zh-TW;q=0.9,zh;q=0.8",
            "Referer": "https://www.gamekee.com/",
            "User-Agent": USER_AGENT,
            "game-alias": "ba",
            "lang": "zh-cn",
            "device-num": "1",
            "X-Requested-With": "XMLHttpRequest",
        }

    def get_json(self, url: str) -> Any:
        """GET JSON，网络或网关错误时重试。"""
        last_error: Exception | None = None
        for attempt in range(self.retries):
            try:
                request = Request(url, headers=self.headers)
                with urlopen(request, timeout=self.timeout) as response:
                    raw = response.read()
                try:
                    return json.loads(raw.decode("utf-8"))
                except (UnicodeDecodeError, json.JSONDecodeError) as exc:
                    raise GameKeeError(f"JSON 解析失败：{url}") from exc
            except (HTTPError, URLError, TimeoutError, OSError, GameKeeError) as exc:
                last_error = exc
                if attempt < self.retries - 1:
                    time.sleep(1.0 + attempt)
        raise GameKeeError(f"请求失败：{url}：{last_error!r}") from last_error

    def get_bytes(self, url: str) -> bytes:
        """下载图片字节（需要带站点根 Referer），失败时重试。"""
        last_error: Exception | None = None
        headers = {
            "Accept": "image/avif,image/webp,image/apng,image/*,*/*;q=0.8",
            "Referer": "https://www.gamekee.com/",
            "User-Agent": USER_AGENT,
        }
        for attempt in range(self.retries):
            try:
                request = Request(url, headers=headers)
                with urlopen(request, timeout=self.timeout) as response:
                    return response.read()
            except (HTTPError, URLError, TimeoutError, OSError) as exc:
                last_error = exc
                if attempt < self.retries - 1:
                    time.sleep(1.0 + attempt)
        raise GameKeeError(f"图片下载失败：{url}：{last_error!r}") from last_error

    @staticmethod
    def _data(payload: Any, label: str) -> Any:
        if not isinstance(payload, dict) or payload.get("code") != 0:
            code = payload.get("code") if isinstance(payload, dict) else None
            message = payload.get("msg") if isinstance(payload, dict) else None
            raise GameKeeError(f"{label}返回异常：code={code!r}, msg={message!r}")
        data = payload.get("data")
        if data is None:
            raise GameKeeError(f"{label}响应缺少 data")
        return data

    def get_tree(self, entry_id: int) -> dict[str, Any]:
        """获取图鉴树，返回 data 节点。"""
        payload = self.get_json(
            f"{GAMEKEE_BASE}/v1/entry/treesByPidV1?pid={entry_id}"
        )
        return self._data(payload, "GameKee 树")

    def get_filter(self, entry_id: int) -> dict[str, Any]:
        """获取 entry 的筛选定义及每个树节点的筛选值。"""
        payload = self.get_json(
            f"{GAMEKEE_BASE}/v1/entryFilter/getEntryFilter?entry_id={entry_id}"
        )
        return self._data(payload, "GameKee 筛选")

    def get_detail(self, content_id: int) -> dict[str, Any]:
        """获取文章详情（含 version、content_cdn 等字段）。"""
        payload = self.get_json(
            f"{GAMEKEE_BASE}/v1/content/detail/{content_id}"
        )
        data = self._data(payload, "GameKee 文章详情")
        if not isinstance(data, dict):
            raise GameKeeError("GameKee 文章详情的 data 不是对象")
        return data

    @staticmethod
    def content_url(detail: dict[str, Any], content_id: int) -> str:
        """从 detail 中构造 content JSON 地址。"""
        content_cdn = detail.get("content_cdn")
        if not content_cdn:
            game_id = detail.get("game_id")
            version = detail.get("version")
            if game_id is None or version is None:
                raise GameKeeError("文章详情缺少 content_cdn")
            content_cdn = (
                f"//api-cdn.gamekee.com/wiki2.0/pro/{game_id}/"
                f"content/{content_id}.json?v={version}"
            )
        return normalize_url(str(content_cdn))

    def get_content(self, detail: dict[str, Any], content_id: int) -> list[Any]:
        """下载并解析文章 content 节点列表。"""
        payload = self.get_json(self.content_url(detail, content_id))
        if not isinstance(payload, dict):
            raise GameKeeError(f"文章 {content_id} 的 content 响应不是对象")
        raw = payload.get("content")
        if isinstance(raw, str):
            try:
                raw = json.loads(raw)
            except json.JSONDecodeError as exc:
                raise GameKeeError(f"文章 {content_id} 的 content JSON 解析失败") from exc
        if not isinstance(raw, list):
            raise GameKeeError(f"文章 {content_id} 的 content 不是节点列表")
        return raw

    def get_content_by_id(self, content_id: int) -> tuple[dict[str, Any], list[Any]]:
        detail = self.get_detail(content_id)
        return detail, self.get_content(detail, content_id)


def walk_options(options: list[dict[str, Any]]) -> list[dict[str, Any]]:
    """递归展开筛选选项树。"""
    result: list[dict[str, Any]] = []
    for option in options:
        if not isinstance(option, dict):
            continue
        result.append(option)
        children = option.get("children")
        if isinstance(children, list):
            result.extend(walk_options(children))
    return result


def node_text(node: Any) -> str:
    """递归拼出 GameKee 节点内的纯文本（遇到 image 时停止向下）。"""
    if isinstance(node, str):
        return node
    if isinstance(node, list):
        return "".join(node_text(item) for item in node)
    if not isinstance(node, dict) or node.get("type") == "image":
        return ""
    parts: list[str] = []
    text = node.get("text")
    if isinstance(text, str) and text:
        parts.append(text)
    children = node.get("children")
    if isinstance(children, list):
        parts.extend(node_text(child) for child in children)
    return "".join(parts)


def iter_events(nodes: list[Any]) -> Iterator[tuple[str, str]]:
    """按文档顺序产出 ``("text", 文本)`` / ``("image", 绝对地址)`` 事件。"""
    for node in nodes:
        if not isinstance(node, dict):
            continue
        if node.get("type") == "image":
            src = node.get("src")
            if isinstance(src, str) and src.strip():
                yield "image", normalize_url(src.strip())
            continue
        text = node.get("text")
        if isinstance(text, str) and text:
            yield "text", text
        children = node.get("children")
        if isinstance(children, list):
            yield from iter_events(children)
