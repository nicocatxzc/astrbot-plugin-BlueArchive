#!/usr/bin/env python3
"""独立抓取 GameKee「角色评价」攻略图片。

入口：https://www.gamekee.com/ba/second/137392
范围：从「格黑娜角评」到「联动角评」的有序列表。

图片按 GameKee 角色正式名保存在数据的学院文件夹中，例如：
    <仓库>/data/格黑娜/日奈.png
下载完成后会把角色正式名到图片相对路径的查询索引写入：
    <仓库>/data/guide_index.json

支持断点续传：每下载完一张图片，都会把进度原子写入
``<输出根目录>/.cache/gamekee-guides/state.json``。

用法：
    uv run characters/update_guides.py
    uv run characters/update_guides.py --output ./data
    uv run characters/update_guides.py --restart

只依赖 Python 标准库。
"""

from __future__ import annotations

import argparse
import hashlib
import json
import os
import re
import sys
import unicodedata
from collections import defaultdict
from pathlib import Path
from typing import Any, Iterable

try:
    from .gamekee import (
        GAMEKEE_ENTRY_ID_CHARACTERS,
        GAMEKEE_ENTRY_ID_GUIDES,
        GameKeeClient,
        GameKeeError,
        format_timestamp,
        iter_events,
        load_image_index,
        node_text,
        original_image_name,
        update_image_index,
    )
except ImportError:  # 作为独立脚本直接运行时
    from gamekee import (  # type: ignore[no-redef]
        GAMEKEE_ENTRY_ID_CHARACTERS,
        GAMEKEE_ENTRY_ID_GUIDES,
        GameKeeClient,
        GameKeeError,
        format_timestamp,
        iter_events,
        load_image_index,
        node_text,
        original_image_name,
        update_image_index,
    )


STATE_SCHEMA = 2
REVIEW_START = "格黑娜角评"
REVIEW_END = "联动角评"
INDEX_FILENAME = "guide_index.json"
REPO_ROOT = Path(__file__).resolve().parent.parent
DEFAULT_OUTPUT = REPO_ROOT / "data"
IMAGE_EXTENSIONS = {"png", "jpg", "jpeg", "webp", "gif"}
FILENAME_TRANS = str.maketrans(
    {'<': '＜', '>': '＞', ':': '：', '"': '＂', '/': '／', '\\': '＼', '|': '｜', '?': '？', '*': '＊'}
)


def normalize(value: Any) -> str:
    """用于名称匹配：全半角统一、去空白/BOM、小写。"""
    text = unicodedata.normalize("NFKC", str(value or ""))
    text = text.replace("\ufeff", "").replace("\u200b", "")
    return re.sub(r"\s+", "", text).casefold()


def split_aliases(value: Any) -> list[str]:
    if not value:
        return []
    return [part.strip() for part in re.split(r"[,，]", str(value)) if part.strip()]


class CharacterNameResolver:
    """利用 GameKee 角色树中的正式名和 name_alias 识别评价正文里的名称。"""

    def __init__(self, students: list[dict[str, Any]]) -> None:
        self.official: dict[str, str] = {}
        self.aliases: dict[str, set[str]] = defaultdict(set)
        self.official_list: list[str] = []
        for student in students:
            name = str(student.get("name") or "").strip()
            if not name:
                continue
            norm_name = normalize(name)
            self.official[norm_name] = name
            self.official_list.append(name)
            for alias in split_aliases(student.get("name_alias")):
                self.aliases[normalize(alias)].add(name)
        self.candidates = sorted(
            set(self.official) | set(self.aliases), key=len, reverse=True
        )
        self.official_by_prefix: dict[str, set[str]] = defaultdict(set)
        for name in self.official_list:
            norm_name = normalize(name)
            base = norm_name.split("(", 1)[0]
            self.official_by_prefix[base].add(name)

    @staticmethod
    def _suffix(name: str) -> str:
        match = re.search(r"\(([^()]*)\)$", normalize(name))
        return match.group(1) if match else ""

    def _names_for_candidate(self, candidate: str) -> set[str]:
        # 官方名优先：别的角色可能在 name_alias 里误挂了同一个词（例如
        # 柯伊的别名含「爱丽丝」），不能让它污染官方精确命中的结果。
        if candidate in self.official:
            return {self.official[candidate]}
        return set(self.aliases.get(candidate, ()))

    def resolve(self, text: str) -> set[str]:
        cleaned = str(text or "").strip().strip("\ufeff\u200b")
        if not cleaned:
            return set()
        if cleaned.startswith("菫"):
            # 评价正文使用「菫」，GameKee 正式词条是「堇」。
            return self.resolve(cleaned.replace("菫", "堇", 1))
        compact = normalize(cleaned)
        prefix = next(
            (candidate for candidate in self.candidates if compact.startswith(candidate)),
            None,
        )
        if prefix is None:
            return set()
        names = self._names_for_candidate(prefix)
        if not names:
            return set()

        rest = compact[len(prefix):]
        suffix_match = re.match(r"\(([^()]+)\)", rest)
        if suffix_match:
            suffix = suffix_match.group(1)
            # 「美弥(偶像)」等别名同时挂了多个候选时，用括号中的服装区分。
            if any(suffix in self._suffix(name) for name in names):
                names = {name for name in names if suffix in self._suffix(name)}
            elif len(names) == 1:
                # 「星野(临战)」在 GameKee 拆成攻击型/防御型，正文只有一个
                # 统称；返回全部匹配的正式词条，由调用方决定如何保存。
                expanded = {
                    name
                    for name in self.official_by_prefix.get(prefix, ())
                    if suffix in self._suffix(name)
                }
                if expanded:
                    names = expanded

        if len(names) > 1:
            # 不带括号的词条优先（如「美弥」→「美祢」而非「美祢(偶像)」）。
            base_names = {name for name in names if not self._suffix(name)}
            if len(base_names) == 1:
                names = base_names
        return names


def get_review_nodes(tree: dict[str, Any]) -> list[dict[str, Any]]:
    """读取 137392 入口中从格黑娜角评到联动角评的有序数组。"""
    content_root = tree.get("child") or []
    reviews_root = next(
        (node for node in content_root if node.get("name") == "角色评价和千里眼"),
        None,
    )
    if reviews_root is None:
        raise GameKeeError("GameKee 入口 137392 中找不到「角色评价和千里眼」")
    nodes = [node for node in (reviews_root.get("child") or []) if isinstance(node, dict)]
    start = next((i for i, node in enumerate(nodes) if node.get("name") == REVIEW_START), None)
    end = next((i for i, node in enumerate(nodes) if node.get("name") == REVIEW_END), None)
    if start is None or end is None or start > end:
        raise GameKeeError(f"GameKee 评价列表中没有找到 {REVIEW_START}..{REVIEW_END}")
    return nodes[start : end + 1]


def get_star_sections(content: list[Any]) -> list[tuple[str, dict[str, Any]]]:
    """找顶层 “X星” 标题后紧邻的 flod 折叠块。"""
    sections: list[tuple[str, dict[str, Any]]] = []
    for index, node in enumerate(content):
        if not isinstance(node, dict) or node.get("type") != "header1":
            continue
        title = node_text(node).strip()
        if "星" not in title or index + 1 >= len(content):
            continue
        next_node = content[index + 1]
        if isinstance(next_node, dict) and next_node.get("type") == "flod":
            sections.append((title, next_node))
    return sections


def extract_review_items(
    content: list[Any],
    resolver: CharacterNameResolver,
    content_id: int,
) -> list[dict[str, Any]]:
    """按文档顺序取出每张图片及其角色名。

    图片与名称的绑定方式：按文本/图片事件流累积“自上一张图以来”的文字；
    到图片时优先解析这段文字；若图片前没有文字，则沿用上一张图的名称。
    """
    items: list[dict[str, Any]] = []
    last_targets: tuple[str, ...] | None = None
    for section_title, flod in get_star_sections(content):
        pending = ""
        for kind, value in iter_events(flod.get("children") or []):
            if kind == "text":
                pending += value
                continue

            raw_label = pending.strip()
            pending = ""
            if raw_label:
                targets = resolver.resolve(raw_label)
                if not targets:
                    raise GameKeeError(
                        f"文章 {content_id}「{section_title}」无法识别图片名称："
                        f"{raw_label[:80]!r}"
                    )
                target_tuple = tuple(sorted(targets))
                last_targets = target_tuple
            else:
                if last_targets is None:
                    raise GameKeeError(
                        f"文章 {content_id}「{section_title}」有图片前没有可用名称"
                    )
                target_tuple = last_targets

            items.append(
                {
                    "section": section_title,
                    "url": value,
                    "targets": target_tuple,
                    "label": raw_label,
                }
            )
    return items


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
    path = url.split("?", 1)[0].lower()
    for ext in ("png", "jpg", "jpeg", "webp", "gif"):
        if path.endswith("." + ext) or path.endswith(ext):
            return ext
    return "png"


def safe_filename(name: str) -> str:
    """Windows 文件名兼容处理；例如 白子*恐怖 → 白子＊恐怖。"""
    result = name.translate(FILENAME_TRANS).strip()
    while result.endswith("."):
        result = result[:-1]
    return result or "未命名"


def load_state(path: Path) -> dict[str, Any]:
    try:
        state = json.loads(path.read_text(encoding="utf-8"))
    except FileNotFoundError:
        return {"schema": STATE_SCHEMA, "entry_id": GAMEKEE_ENTRY_ID_GUIDES, "reviews": {}}
    except (OSError, json.JSONDecodeError) as exc:
        raise RuntimeError(f"进度文件无法读取：{path}：{exc}") from exc
    if not isinstance(state, dict):
        raise RuntimeError(f"进度文件格式异常：{path}")
    state.setdefault("reviews", {})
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


def content_digest(content: list[Any]) -> str:
    serialized = json.dumps(content, ensure_ascii=False, separators=(",", ":"))
    return hashlib.sha256(serialized.encode("utf-8")).hexdigest()


def image_key(url: str) -> str:
    return hashlib.sha256(url.encode("utf-8")).hexdigest()


def valid_cached_image(output_root: Path, record: dict[str, Any]) -> bool:
    """检查已登记的文件是否仍存在且字节数与 sha256 未变。"""
    paths = record.get("paths")
    if not isinstance(paths, list) or not paths:
        return False
    expected_digest = record.get("sha256")
    expected_bytes = record.get("bytes")
    for relative in paths:
        path = output_root / str(relative)
        try:
            if not path.is_file() or path.stat().st_size != expected_bytes:
                return False
            if hashlib.sha256(path.read_bytes()).hexdigest() != expected_digest:
                return False
        except OSError:
            return False
    return True


def write_image(output_root: Path, relative: str, data: bytes) -> None:
    path = output_root / relative
    path.parent.mkdir(parents=True, exist_ok=True)
    temp_path = path.with_name(path.name + ".part")
    temp_path.write_bytes(data)
    os.replace(temp_path, path)


def build_guide_index(state: dict[str, Any]) -> dict[str, str]:
    """把下载进度转换为 {角色正式名: 相对 data 目录的图片路径}。"""
    index: dict[str, str] = {}
    for review_state in state.get("reviews", {}).values():
        for record in (review_state.get("images") or {}).values():
            targets = record.get("targets") or []
            paths = record.get("paths") or []
            if len(targets) != len(paths):
                raise RuntimeError("进度文件中的 targets 与 paths 数量不一致")
            for target, relative in zip(targets, paths):
                index[str(target)] = str(relative)
    return dict(sorted(index.items()))


def build_original_image_index(state: dict[str, Any]) -> dict[str, str]:
    """把进度转换为 {原图文件名: 首次保存的相对路径}。"""
    index: dict[str, str] = {}
    for review_state in state.get("reviews", {}).values():
        for record in (review_state.get("images") or {}).values():
            original = record.get("original_name") or original_image_name(
                str(record.get("url") or "")
            )
            paths = record.get("paths") or []
            if original and paths:
                index.setdefault(str(original), str(paths[0]))
    return index


def write_guide_index(output_root: Path, state: dict[str, Any]) -> Path:
    """原子写入角色评价图片查询索引。"""
    output_root.mkdir(parents=True, exist_ok=True)
    index_path = output_root / INDEX_FILENAME
    temp_path = index_path.with_name(index_path.name + ".tmp")
    temp_path.write_text(
        json.dumps(build_guide_index(state), ensure_ascii=False, indent=2) + "\n",
        encoding="utf-8",
        newline="\n",
    )
    os.replace(temp_path, index_path)
    update_image_index(output_root, build_original_image_index(state))
    return index_path


def download_reviews(
    client: GameKeeClient,
    output_root: Path,
    state_path: Path,
    *,
    restart: bool = False,
) -> tuple[int, int]:
    """返回 (源图片数, 写入目标文件数)。"""
    if restart and state_path.exists():
        state_path.unlink()
    state = load_state(state_path)
    state["schema"] = STATE_SCHEMA
    state["entry_id"] = GAMEKEE_ENTRY_ID_GUIDES
    # 兼容旧进度：为旧记录补齐原图名。
    for review_state in state.get("reviews", {}).values():
        for record in (review_state.get("images") or {}).values():
            if not record.get("original_name") and record.get("url"):
                record["original_name"] = original_image_name(record["url"])

    tree = client.get_tree(GAMEKEE_ENTRY_ID_GUIDES)
    review_nodes = get_review_nodes(tree)

    character_tree = client.get_tree(GAMEKEE_ENTRY_ID_CHARACTERS)
    student_node = next(
        (node for node in (character_tree.get("child") or []) if node.get("name") == "实装学生"),
        None,
    )
    if student_node is None:
        raise GameKeeError("GameKee 角色树中没有找到“实装学生”")
    resolver = CharacterNameResolver(student_node.get("child") or [])

    used_paths: dict[str, str] = {}
    original_records: dict[str, list[dict[str, Any]]] = defaultdict(list)
    for review_state in state.get("reviews", {}).values():
        for image_id, record in (review_state.get("images") or {}).items():
            for relative in record.get("paths") or []:
                used_paths[relative] = image_id
            original = record.get("original_name")
            if original:
                original_records[str(original)].append(record)

    # --restart 表示不复用上次的索引记录，强制重新下载并覆盖原图。
    shared_image_index = {} if restart else load_image_index(output_root)

    def find_duplicate_record(original: str) -> dict[str, Any] | None:
        """按原图名找已有且有效的图片记录，供同名图片共用索引。"""
        for candidate in original_records.get(original, []):
            if valid_cached_image(output_root, candidate):
                return candidate
        relative = shared_image_index.get(original)
        if relative:
            path = output_root / relative
            try:
                data = path.read_bytes()
            except OSError:
                return None
            return {
                "paths": [relative],
                "bytes": len(data),
                "sha256": hashlib.sha256(data).hexdigest(),
            }
        return None

    source_image_count = 0
    written_file_count = 0
    for node_index, review_node in enumerate(review_nodes, 1):
        name = str(review_node.get("name") or "")
        content_id = review_node.get("content_id")
        if content_id is None:
            continue
        content_id = int(content_id)
        folder_name = name[:-2] if name.endswith("角评") else name
        detail = client.get_detail(content_id)
        version = str(detail.get("version") or "")
        updated_at = detail.get("updated_at")
        try:
            updated_at = int(updated_at) if updated_at is not None else None
        except (TypeError, ValueError):
            updated_at = None
        updated_at_iso = format_timestamp(updated_at)
        print(
            f"[{node_index}/{len(review_nodes)}] {name}"
            f"（v{version}，更新于 {updated_at_iso or '未知'}）"
        )

        old_state = state["reviews"].get(str(content_id))
        if (
            isinstance(old_state, dict)
            and old_state.get("completed") is True
            and old_state.get("version") == version
            and old_state.get("updated_at") in (None, updated_at)
        ):
            old_state["updated_at"] = updated_at
            old_state["updated_at_iso"] = updated_at_iso
            source_image_count += len(old_state.get("images") or {})
            save_state(state_path, state)
            print("  → 最后更新时间未变，跳过已获取内容")
            continue

        content = client.get_content(detail, content_id)
        digest = content_digest(content)

        items = extract_review_items(content, resolver, content_id)
        source_image_count += len(items)

        same_revision = (
            isinstance(old_state, dict)
            and old_state.get("version") == version
            and old_state.get("content_sha256") == digest
            and old_state.get("updated_at") in (None, updated_at)
        )
        if not same_revision:
            if isinstance(old_state, dict):
                for old_image_id, old_record in (old_state.get("images") or {}).items():
                    for relative in old_record.get("paths") or []:
                        if used_paths.get(relative) == old_image_id:
                            used_paths.pop(relative, None)
            review_state = {
                "name": name,
                "folder": folder_name,
                "version": version,
                "updated_at": updated_at,
                "updated_at_iso": updated_at_iso,
                "content_sha256": digest,
                "images": {},
            }
            state["reviews"][str(content_id)] = review_state
            save_state(state_path, state)
            print(f"  → 新版本/首次抓取，共 {len(items)} 张图片")
        else:
            review_state = old_state
            review_state["updated_at"] = updated_at
            review_state["updated_at_iso"] = updated_at_iso

        images_state = review_state.setdefault("images", {})
        planned_paths: dict[str, str] = {}
        for item_index, item in enumerate(items, 1):
            url = item["url"]
            key = image_key(url)
            cached = images_state.get(key)
            targets = list(item["targets"])
            expected_targets = sorted(targets)
            if (
                isinstance(cached, dict)
                and cached.get("targets") == expected_targets
                and cached.get("url") == url
                and valid_cached_image(output_root, cached)
            ):
                for relative in cached.get("paths") or []:
                    planned_paths[relative] = key
                continue

            original = original_image_name(url)
            duplicate = find_duplicate_record(original)
            if duplicate is not None:
                duplicate_path = str(duplicate["paths"][0])
                record = {
                    "url": url,
                    "original_name": original,
                    "targets": expected_targets,
                    "paths": [duplicate_path for _ in expected_targets],
                    "bytes": duplicate.get("bytes"),
                    "sha256": duplicate.get("sha256"),
                }
                images_state[key] = record
                original_records[original].append(record)
                shared_image_index[original] = duplicate_path
                for relative in record["paths"]:
                    planned_paths[relative] = key
                save_state(state_path, state)
                print(
                    f"  [{item_index}/{len(items)}] {targets[0]}"
                    f"（原图同名，跳过抓取：{original}）"
                )
                continue

            data = client.get_bytes(url)
            if not data:
                raise GameKeeError(f"图片内容为空：{url}")
            extension = image_kind(data, url)
            if extension not in IMAGE_EXTENSIONS:
                extension = "png"
            relative_paths = [
                (Path(folder_name) / f"{safe_filename(target)}.{extension}").as_posix()
                for target in targets
            ]
            for relative in relative_paths:
                owner = planned_paths.get(relative) or used_paths.get(relative)
                if owner is not None and owner != key:
                    raise GameKeeError(f"不同图片指向同一个输出文件：{relative}")
                planned_paths[relative] = key

            for relative in relative_paths:
                write_image(output_root, relative, data)
                used_paths[relative] = key
            images_state[key] = {
                "url": url,
                "original_name": original,
                "targets": expected_targets,
                "paths": relative_paths,
                "bytes": len(data),
                "sha256": hashlib.sha256(data).hexdigest(),
            }
            original_records[original].append(images_state[key])
            shared_image_index[original] = relative_paths[0]
            save_state(state_path, state)
            written_file_count += len(relative_paths)
            print(
                f"  [{item_index}/{len(items)}] {targets[0]}"
                f"{'（共用图，另存：' + '、'.join(targets[1:]) + '）' if len(targets) > 1 else ''}"
            )

        review_state["completed"] = True
        save_state(state_path, state)

    save_state(state_path, state)
    write_guide_index(output_root, state)
    return source_image_count, written_file_count


def main() -> None:
    parser = argparse.ArgumentParser(description="抓取 GameKee 角色评价攻略图片")
    parser.add_argument(
        "--output",
        default=str(DEFAULT_OUTPUT),
        help="输出根目录（默认：仓库的 data 目录）",
    )
    parser.add_argument(
        "--state",
        default=None,
        help="进度文件路径（默认：<输出根目录>/.cache/gamekee-guides/state.json）",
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
        else output_root / ".cache" / "gamekee-guides" / "state.json"
    )
    client = GameKeeClient()
    source_count, written_count = download_reviews(
        client, output_root, state_path, restart=args.restart
    )
    print(
        f"完成：共 {source_count} 张源图片，"
        f"本次新下载并写入 {written_count} 个文件；输出：{output_root}；"
        f"索引：{output_root / INDEX_FILENAME}"
    )


if __name__ == "__main__":
    main()
