from __future__ import annotations

import io

try:
    from PIL import Image
except ImportError:  # 依赖未安装时仍然可以回退到原图发送
    Image = None


def to_webp(data: bytes, quality: int = 80, max_width: int = 1600) -> bytes:
    """把图片字节转换为 WebP。max_width <= 0 表示保持原尺寸。"""
    if Image is None:
        raise RuntimeError("未安装 Pillow，无法转换为 WebP")

    quality = min(max(int(quality), 1), 100)
    max_width = max(int(max_width), 0)

    with Image.open(io.BytesIO(data)) as image:
        image.load()

        if max_width and image.width > max_width:
            height = max(1, round(image.height * max_width / image.width))
            image = image.resize((max_width, height), Image.Resampling.LANCZOS)

        if image.mode not in ("RGB", "RGBA"):
            has_alpha = "transparency" in image.info or image.mode in ("LA", "PA")
            image = image.convert("RGBA" if has_alpha else "RGB")

        output = io.BytesIO()
        image.save(output, format="WEBP", quality=quality, method=4)
        return output.getvalue()
