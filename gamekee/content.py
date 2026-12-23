from __future__ import annotations

import json
import re
from typing import Any
from urllib.parse import urljoin


class GameKeeContentError(RuntimeError):
    """GameKee 内容接口返回了无法解析的数据。"""


def normalize_url(url: str) -> str:
    """把 GameKee 返回的 ``//cdn...`` 或 ``/path`` 转成完整 URL。"""
    if url.startswith("//"):
        return "https:" + url
    if url.startswith("/"):
        return urljoin("https://www.gamekee.com/", url)
    return url


def parse_content(raw: Any) -> list:
    """把 content 字段（JSON 字符串或列表）解析成 GameKee 节点列表。"""
    if not raw:
        raise GameKeeContentError("文章内容为空")

    if isinstance(raw, str):
        try:
            content = json.loads(raw)
        except json.JSONDecodeError as e:
            raise GameKeeContentError(
                f"文章 content JSON 解析失败: {e}"
            ) from e
    elif isinstance(raw, list):
        content = raw
    else:
        raise GameKeeContentError("文章 content 字段格式异常")

    if not isinstance(content, list):
        raise GameKeeContentError("文章 content 不是节点列表")
    return content


def resolve_content_url(detail: dict, content_id: int) -> str:
    """从 GameKee 文章详情构造 content JSON 的地址。"""
    version = detail.get("version")
    content_cdn = detail.get("content_cdn")

    if not content_cdn:
        game_id = detail.get("game_id")
        if game_id is None or not version:
            raise GameKeeContentError("文章详情缺少 content_cdn / version")
        content_cdn = (
            f"//api-cdn.gamekee.com/wiki2.0/pro/{game_id}/"
            f"content/{content_id}.json?v={version}"
        )

    return normalize_url(str(content_cdn))


def parse_px(value: Any) -> int | None:
    """把 ``8998px``、``8998`` 或数字转换成分辨率整数。"""
    if value is None:
        return None
    if isinstance(value, (int, float)):
        return int(value)
    if isinstance(value, str):
        match = re.search(r"(\d+(?:\.\d+)?)", value)
        if match:
            return int(float(match.group(1)))
    return None


def find_large_images(
    content: Any,
    min_height: int = 2000,
) -> list[dict[str, Any]]:
    """按文档顺序递归找出高度大于 ``min_height`` 的 image 节点。"""
    result: list[dict[str, Any]] = []

    def walk(node: Any):
        if isinstance(node, dict):
            if node.get("type") == "image":
                src = node.get("src")
                if src:
                    style = node.get("style") or {}
                    height = parse_px(style.get("height"))
                    if height is None:
                        height = parse_px(node.get("height"))
                    if height is not None and height > min_height:
                        result.append(
                            {
                                "src": normalize_url(src),
                                "height": height,
                                "width": parse_px(style.get("width")),
                                "node": node,
                            }
                        )

            for value in node.values():
                if isinstance(value, (dict, list)):
                    walk(value)
        elif isinstance(node, list):
            for item in node:
                walk(item)

    walk(content)
    return result


def _normalize_label(value: Any) -> str:
    return re.sub(r"\s+", "", str(value or "")).upper()


def _collect_images(node: Any, result: list[str]) -> None:
    if isinstance(node, dict):
        if node.get("type") == "image":
            src = node.get("src")
            if isinstance(src, str) and src.strip():
                result.append(normalize_url(src.strip()))
        for value in node.values():
            if isinstance(value, (dict, list)):
                _collect_images(value, result)
    elif isinstance(node, list):
        for item in node:
            _collect_images(item, result)


def find_stage_images(content: list, stage_name: str) -> list[str]:
    """在 GameKee JSON 节点中找关卡标题的 ``flod`` 子树里的图片。"""
    target = _normalize_label(stage_name)

    def search(nodes: list) -> list[str] | None:
        for node in nodes:
            if not isinstance(node, dict):
                continue
            if (
                node.get("type") == "flod"
                and _normalize_label(node.get("title")) == target
            ):
                images: list[str] = []
                _collect_images(node.get("children") or [], images)
                return list(dict.fromkeys(images))

            children = node.get("children")
            if isinstance(children, list):
                found = search(children)
                if found is not None:
                    return found
        return None

    return search(content) or []


def list_stage_titles(content: list) -> list[str]:
    """返回文章顶层的关卡标题，用于未找到关卡时的提示。"""
    return [
        str(node.get("title"))
        for node in content
        if isinstance(node, dict)
        and node.get("type") == "flod"
        and node.get("title")
    ]
