from __future__ import annotations


def get_image_options(config) -> tuple[bool, int, int]:
    """读取图片配置：(是否 WebP, 质量, 最大宽度)。"""
    image_format = str(config.get("image_format", "webp")).lower()
    try:
        quality = min(100, max(1, int(config.get("webp_quality", 80))))
    except (TypeError, ValueError):
        quality = 80
    try:
        max_width = max(0, int(config.get("webp_max_width", 1600)))
    except (TypeError, ValueError):
        max_width = 1600
    return image_format == "webp", quality, max_width
