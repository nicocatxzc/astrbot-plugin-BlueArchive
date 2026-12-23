#!/usr/bin/env python3
"""抓取 GameKee「主线关卡」攻略图片并建立本地查询索引。

入口：https://www.gamekee.com/ba/second/50284

图片保存到 ``<仓库>/data/stage/<关卡名>.<ext>``；同一关卡的后续图片依次
使用 ``<关卡名>_2.<ext>``、``<关卡名>_3.<ext>``……。下载完成后生成
``data/stage_index.json``（关卡名 -> 相对 data 的图片路径列表）与
``data/image_index.json``（原图文件名 -> 共享图片路径）。

支持断点续传：章节最后更新时间、版本号和 content 指纹记录在
``<输出目录>/.cache/gamekee-stage/state.json``；更新时间未变时跳过整章，
已经下载的图片（按原图文件名识别）跨章节共用。

用法：
    uv run characters/update_stage.py
    uv run characters/update_stage.py --output ./data
    uv run characters/update_stage.py --restart

只依赖 Python 标准库。
"""

from __future__ import annotations

import argparse
import hashlib
import json
import os
import re
from pathlib import Path
from typing import Any
from urllib.parse import urlsplit

try:
    from .gamekee import (
        GAMEKEE_ENTRY_ID_STAGES,
        GameKeeClient,
        GameKeeError,
        format_timestamp,
        iter_events,
        load_image_index,
        original_image_name,
        update_image_index,
    )
except ImportError:  # 作为独立脚本直接运行时
    from gamekee import (  # type: ignore[no-redef]
        GAMEKEE_ENTRY_ID_STAGES,
        GameKeeClient,
        GameKeeError,
        format_timestamp,
        iter_events,
        load_image_index,
        original_image_name,
        update_image_index,
    )


STATE_SCHEMA = 1
INDEX_FILENAME = "stage_index.json"
REPO_ROOT = Path(__file__).resolve().parent.parent
DEFAULT_OUTPUT = REPO_ROOT / "data"
STAGE_TITLE_PATTERN = re.compile(r"^H?\d+-\d+$", re.IGNORECASE)
IMAGE_EXTENSIONS = {"png", "jpg", "jpeg", "webp", "gif"}


def extract_chapters(tree: dict[str, Any]) -> list[dict[str, Any]]:
    """递归读取 50284 章节树，返回按章节编号排序的章节列表。"""
    chapters: dict[int, dict[str, Any]] = {}

    def walk(node: Any) -> None:
        if not isinstance(node, dict):
            return
        name = str(node.get("name") or "").strip()
        match = re.search(r"第\s*(\d+)\s*章", name)
        if match and node.get("content_id") is not None:
            chapter = int(match.group(1))
            chapters[chapter] = {
                "chapter": chapter,
                "name": name,
                "content_id": int(node["content_id"]),
            }
        for child in node.get("child") or []:
            walk(child)

    walk(tree)
    if not chapters:
        raise GameKeeError("GameKee 章节树里没有找到关卡章节")
    return [chapters[number] for number in sorted(chapters)]


def extract_stages(content: list[Any]) -> list[tuple[str, list[str]]]:
    """返回按文档顺序排列的 (关卡名, 图片 URL 列表)。"""
    stages: list[tuple[str, list[str]]] = []
    for node in content:
        if not isinstance(node, dict) or node.get("type") != "flod":
            continue
        title = str(node.get("title") or "").strip()
        if not STAGE_TITLE_PATTERN.fullmatch(title):
            continue
        urls = list(
            dict.fromkeys(
                value
                for kind, value in iter_events(node.get("children") or [])
                if kind == "image"
            )
        )
        if not urls:
            continue
        stages.append((title.upper(), urls))
    if not stages:
        raise GameKeeError("章节 content 中没有找到关卡")
    return stages


def image_kind(data: bytes, url: str) -> str:
    """按文件魔数判断图片扩展名，失败时回退到 URL 形态。"""
    if data.startswith(b"\x89PNG\r\n\x1a\n"):
        return "png"
    if data.startswith(b"\xff\xd8\xff"):
        return "jpg"
    if data[:4] == b"RIFF" and data[8:12] == b"WEBP":
        return "webp"
    if data[:6] in (b"GIF87a", b"GIF89a"):
        return "gif"
    suffix = Path(urlsplit(url).path).suffix.lower().lstrip(".")
    if suffix == "jpeg":
        suffix = "jpg"
    return suffix if suffix in IMAGE_EXTENSIONS else "png"


def content_digest(content: list[Any]) -> str:
    serialized = json.dumps(content, ensure_ascii=False, separators=(",", ":"))
    return hashlib.sha256(serialized.encode("utf-8")).hexdigest()


def load_state(path: Path) -> dict[str, Any]:
    try:
        state = json.loads(path.read_text(encoding="utf-8"))
    except FileNotFoundError:
        return {"schema": STATE_SCHEMA, "entry_id": GAMEKEE_ENTRY_ID_STAGES, "chapters": {}, "images": {}}
    except (OSError, json.JSONDecodeError) as exc:
        raise RuntimeError(f"进度文件无法读取：{path}：{exc}") from exc
    if not isinstance(state, dict):
        raise RuntimeError(f"进度文件格式异常：{path}")
    state.setdefault("chapters", {})
    state.setdefault("images", {})
    return state


def save_state(path: Path, state: dict[str, Any]) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    temp_path = path.with_name(path.name + ".tmp")
    temp_path.write_text(
        json.dumps(state, ensure_ascii=False, indent=2) + "\n",
        encoding="utf-8",
        newline="\n",
    )
    os.replace(temp_path, path)


def write_image(output_root: Path, relative: str, data: bytes) -> None:
    path = output_root / relative
    path.parent.mkdir(parents=True, exist_ok=True)
    temp_path = path.with_name(path.name + ".part")
    temp_path.write_bytes(data)
    os.replace(temp_path, path)


def valid_image_record(output_root: Path, record: dict[str, Any]) -> bool:
    relative = record.get("path")
    if not isinstance(relative, str):
        return False
    path = output_root / relative
    try:
        if path.stat().st_size != record.get("bytes"):
            return False
        return hashlib.sha256(path.read_bytes()).hexdigest() == record.get("sha256")
    except OSError:
        return False


def find_existing_image(
    original: str,
    state: dict[str, Any],
    shared_index: dict[str, str],
    output_root: Path,
) -> dict[str, Any] | None:
    """按原始文件名查找已有图片；返回含相对 path 的记录。"""
    record = state.get("images", {}).get(original)
    if isinstance(record, dict) and valid_image_record(output_root, record):
        return record
    relative = shared_index.get(original)
    if relative:
        path = output_root / relative
        try:
            data = path.read_bytes()
        except OSError:
            return None
        return {
            "url": record.get("url") if isinstance(record, dict) else "",
            "original_name": original,
            "path": relative,
            "bytes": len(data),
            "sha256": hashlib.sha256(data).hexdigest(),
        }
    return None


def build_stage_index(state: dict[str, Any], output_root: Path) -> dict[str, list[str]]:
    """把章节进度转换为 {关卡名: [相对 data 的图片路径, ...]}。"""
    index: dict[str, list[str]] = {}
    images = state.get("images") or {}
    chapter_keys = sorted(
        state.get("chapters", {}),
        key=lambda key: int(key) if str(key).isdigit() else 10**9,
    )
    for chapter_key in chapter_keys:
        chapter_state = state["chapters"][chapter_key]
        if not chapter_state.get("completed"):
            continue
        for stage_name, originals in (chapter_state.get("stages") or {}).items():
            paths: list[str] = []
            for original in originals:
                record = images.get(original)
                if not isinstance(record, dict):
                    paths = []
                    break
                relative = str(record.get("path") or "")
                if not relative or not (output_root / relative).is_file():
                    paths = []
                    break
                paths.append(relative)
            if paths:
                index[stage_name] = paths
    return index


def write_stage_index(output_root: Path, state: dict[str, Any]) -> Path:
    """原子写入关卡查询索引，并更新跨爬虫共用的原图名索引。"""
    output_root.mkdir(parents=True, exist_ok=True)
    index_path = output_root / INDEX_FILENAME
    temp_path = index_path.with_name(index_path.name + ".tmp")
    temp_path.write_text(
        json.dumps(build_stage_index(state, output_root), ensure_ascii=False, indent=2) + "\n",
        encoding="utf-8",
        newline="\n",
    )
    os.replace(temp_path, index_path)
    update_image_index(
        output_root,
        {
            str(original): str(record["path"])
            for original, record in (state.get("images") or {}).items()
            if isinstance(record, dict) and record.get("path")
            and (output_root / str(record["path"])).is_file()
        },
    )
    return index_path


def download_stages(
    client: GameKeeClient,
    output_root: Path,
    state_path: Path,
    *,
    restart: bool = False,
) -> tuple[int, int]:
    """返回 (源图片数, 新下载并写入的文件数)。"""
    if restart and state_path.exists():
        state_path.unlink()
    state = load_state(state_path)
    state["schema"] = STATE_SCHEMA
    state["entry_id"] = GAMEKEE_ENTRY_ID_STAGES
    state.setdefault("chapters", {})
    state.setdefault("images", {})

    tree = client.get_tree(GAMEKEE_ENTRY_ID_STAGES)
    chapters = extract_chapters(tree)
    # --restart 表示不复用上次的索引记录，强制重新下载并覆盖原图。
    shared_image_index = {} if restart else load_image_index(output_root)
    used_paths: dict[str, str] = {}
    for original, record in state["images"].items():
        if isinstance(record, dict) and record.get("path"):
            used_paths[str(record["path"])] = str(original)

    source_image_count = 0
    written_file_count = 0
    for chapter_index, chapter_info in enumerate(chapters, 1):
        chapter = int(chapter_info["chapter"])
        content_id = int(chapter_info["content_id"])
        detail = client.get_detail(content_id)
        version = str(detail.get("version") or "")
        updated_at = detail.get("updated_at")
        try:
            updated_at = int(updated_at) if updated_at is not None else None
        except (TypeError, ValueError):
            updated_at = None
        updated_at_iso = format_timestamp(updated_at)
        print(
            f"[{chapter_index}/{len(chapters)}] {chapter_info['name']}"
            f"（v{version}，更新于 {updated_at_iso or '未知'}）"
        )

        old_state = state["chapters"].get(str(chapter))
        if (
            isinstance(old_state, dict)
            and old_state.get("completed") is True
            and old_state.get("version") == version
            and old_state.get("updated_at") == updated_at
            and old_state.get("content_sha256")
        ):
            source_image_count += sum(
                len(originals) for originals in (old_state.get("stages") or {}).values()
            )
            print("  → 最后更新时间未变，跳过已获取内容")
            continue

        content = client.get_content(detail, content_id)
        digest = content_digest(content)
        stages = extract_stages(content)
        source_image_count += sum(len(urls) for _, urls in stages)

        chapter_state: dict[str, Any] = {
            "name": chapter_info["name"],
            "content_id": content_id,
            "version": version,
            "updated_at": updated_at,
            "updated_at_iso": updated_at_iso,
            "content_sha256": digest,
            "completed": False,
            "stages": {},
        }
        state["chapters"][str(chapter)] = chapter_state
        save_state(state_path, state)
        print(f"  → 获取到 {len(stages)} 个关卡 / {sum(len(u) for _, u in stages)} 张源图片")

        for stage_index, (stage_name, urls) in enumerate(stages, 1):
            originals: list[str] = []
            for position, url in enumerate(urls, 1):
                original = original_image_name(url)
                originals.append(original)
                existing = find_existing_image(
                    original, state, shared_image_index, output_root
                )
                if existing is not None:
                    state["images"][original] = existing
                    shared_image_index[original] = str(existing["path"])
                    used_paths[str(existing["path"])] = original
                    continue

                data = client.get_bytes(url)
                if not data:
                    raise GameKeeError(f"图片内容为空：{url}")
                extension = image_kind(data, url)
                if extension not in IMAGE_EXTENSIONS:
                    extension = "png"
                filename = (
                    f"{stage_name}.{extension}"
                    if position == 1
                    else f"{stage_name}_{position}.{extension}"
                )
                relative = (Path("stage") / filename).as_posix()
                owner = used_paths.get(relative)
                if owner is not None and owner != original:
                    raise GameKeeError(f"不同图片指向同一个输出文件：{relative}")
                write_image(output_root, relative, data)
                record = {
                    "url": url,
                    "original_name": original,
                    "path": relative,
                    "bytes": len(data),
                    "sha256": hashlib.sha256(data).hexdigest(),
                }
                state["images"][original] = record
                shared_image_index[original] = relative
                used_paths[relative] = original
                save_state(state_path, state)
                written_file_count += 1
                print(f"  [{stage_index}/{len(stages)}] {stage_name} [{position}/{len(urls)}]")

            chapter_state["stages"][stage_name] = originals
            save_state(state_path, state)

        chapter_state["completed"] = True
        save_state(state_path, state)

    write_stage_index(output_root, state)
    return source_image_count, written_file_count


def main() -> None:
    parser = argparse.ArgumentParser(description="抓取 GameKee 主线关卡攻略图片")
    parser.add_argument(
        "--output",
        default=str(DEFAULT_OUTPUT),
        help="输出根目录（默认：仓库的 data 目录）",
    )
    parser.add_argument(
        "--state",
        default=None,
        help="进度文件路径（默认：<输出根目录>/.cache/gamekee-stage/state.json）",
    )
    parser.add_argument(
        "--restart",
        action="store_true",
        help="删除旧进度，从头抓取（不会删除旧图片，仍会被覆盖）",
    )
    args = parser.parse_args()

    output_root = Path(args.output).resolve()
    state_path = (
        Path(args.state).resolve()
        if args.state
        else output_root / ".cache" / "gamekee-stage" / "state.json"
    )
    client = GameKeeClient()
    source_count, written_count = download_stages(
        client, output_root, state_path, restart=args.restart
    )
    print(
        f"完成：共 {source_count} 张源图片，"
        f"本次新下载并写入 {written_count} 个文件；输出：{output_root}；"
        f"索引：{output_root / INDEX_FILENAME}"
    )


if __name__ == "__main__":
    main()
