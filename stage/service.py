from __future__ import annotations

import re

from astrbot.api import logger

from ..characters.query import NO_DATA_MESSAGE, get_stage_image_paths
from ..common.reply import Reply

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
    """从 ``data/stage_index.json`` 查询本地关卡攻略图片。"""

    def __init__(self, cache_root=None, config=None):
        # 参数保留为兼容旧调用；本地数据不再使用在线缓存。
        del cache_root, config

    async def query(self, chapter: int, stage_name: str) -> Reply:
        """返回本地关卡攻略图片；无数据时返回固定的数据包提示。"""
        del chapter
        paths = get_stage_image_paths(stage_name)
        if paths is None:
            logger.info(f"[GameKee-Stage] 本地没有关卡「{stage_name}」的数据")
            return Reply(text=NO_DATA_MESSAGE)
        logger.info(f"[GameKee-Stage] 命中本关卡数据「{stage_name}」：共 {len(paths)} 张")
        return Reply(image_paths=paths)

    def clear_cache(self) -> int:
        """关卡数据由爬虫写入 data/stage，不再是可清空的在线缓存。"""
        return 0
