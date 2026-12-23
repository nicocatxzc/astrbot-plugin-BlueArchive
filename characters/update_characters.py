#!/usr/bin/env python3
"""独立更新人物速查数据 data/characters.json。

数据来源：
1. GameKee「游戏图鉴」中的「实装学生」树（入口 23941）及“就读学校”筛选；
2. Kivo 学生列表接口（用于补充角色的三语完整姓名）。

用法（默认输出到仓库的 data/characters.json）：
    uv run characters/update_characters.py
    uv run characters/update_characters.py --output D:/path/characters.json

只依赖 Python 标准库。
"""

from __future__ import annotations

import argparse
import json
import random
import re
import time
import unicodedata
from collections import defaultdict
from pathlib import Path
from typing import Any, Iterable
from urllib.error import HTTPError, URLError
from urllib.parse import urlencode
from urllib.request import Request, urlopen

try:
    from .gamekee import (
        GameKeeClient,
        GameKeeError,
        CRAWL_DELAY_RANGE,
        USER_AGENT,
        walk_options,
    )
except ImportError:  # 作为独立脚本直接运行时
    from gamekee import (  # type: ignore[no-redef]
        GameKeeClient,
        GameKeeError,
        CRAWL_DELAY_RANGE,
        USER_AGENT,
        walk_options,
    )


KIVO_STUDENTS_URL = "https://api.kivo.wiki/api/v1/data/students/"
KIVO_PAGE_SIZE = 50
REPO_ROOT = Path(__file__).resolve().parent.parent
DEFAULT_OUTPUT = REPO_ROOT / "data" / "characters.json"

KIVO_HEADERS = {
    "Accept": "application/json",
    "User-Agent": USER_AGENT,
}


class CrawlError(RuntimeError):
    """接口请求或解析失败。"""


def fetch_kivo_json(url: str, *, timeout: float = 30, retries: int = 3) -> Any:
    """访问非 GameKee 的 Kivo 接口。"""
    last_error: Exception | None = None
    for attempt in range(retries):
        time.sleep(random.uniform(*CRAWL_DELAY_RANGE))
        try:
            request = Request(url, headers=KIVO_HEADERS)
            with urlopen(request, timeout=timeout) as response:
                raw = response.read()
            try:
                return json.loads(raw.decode("utf-8"))
            except (UnicodeDecodeError, json.JSONDecodeError) as exc:
                raise CrawlError(f"JSON 解析失败：{url}") from exc
        except (HTTPError, URLError, TimeoutError, OSError, CrawlError) as exc:
            last_error = exc
            if attempt < retries - 1:
                time.sleep(1.0 + attempt)
    raise CrawlError(f"请求失败：{url}：{last_error!r}") from last_error


def fetch_kivo_students() -> list[dict[str, Any]]:
    """读取 Kivo 的全部学生列表。"""
    students: list[dict[str, Any]] = []
    page = 1
    max_page = 1
    while page <= max_page:
        query = urlencode({"page": page, "page_size": KIVO_PAGE_SIZE})
        payload = fetch_kivo_json(f"{KIVO_STUDENTS_URL}?{query}")
        if payload.get("code") != 2000 or not payload.get("success", True):
            raise CrawlError(f"Kivo 接口返回异常：code={payload.get('code')!r}")
        data = payload.get("data") or {}
        batch = data.get("students") or []
        students.extend(student for student in batch if isinstance(student, dict))
        max_page = int(data.get("max_page") or 1)
        page += 1
    return students


def normalize(value: Any) -> str:
    """用于匹配的宽松形式：全半角统一、去空白和 BOM、小写。"""
    text = unicodedata.normalize("NFKC", str(value or ""))
    text = text.replace("\ufeff", "").replace("\u200b", "")
    return re.sub(r"\s+", "", text).casefold()


def split_aliases(value: Any) -> list[str]:
    """拆分 GameKee 的逗号分隔 name_alias，并保持原顺序去重。"""
    if not value:
        return []
    result: list[str] = []
    seen: set[str] = set()
    for raw in re.split(r"[,，]", str(value)):
        alias = raw.strip()
        if alias and alias not in seen:
            seen.add(alias)
            result.append(alias)
    return result


def parse_school_filter(filter_data: dict[str, Any]) -> tuple[int, list[str]]:
    """返回 (filter_id, 学校名称列表)。"""
    filters = filter_data.get("entry_filter") or []
    school_filter = next(
        (item for item in filters if item.get("name") == "就读学校"), None
    )
    if school_filter is None:
        raise CrawlError("GameKee 筛选接口中没有找到“就读学校”")
    school_options = walk_options(school_filter.get("children") or [])
    school_names = [str(item["name"]) for item in school_options if item.get("name")]
    return int(school_filter["id"]), school_names


def values_from_filter_attr(attr: dict[str, Any]) -> list[Any]:
    value = attr.get("value")
    if isinstance(value, (list, tuple)):
        return list(value)
    if value is None:
        return []
    return [value]


def build_school_groups(
    tree_data: dict[str, Any],
    filter_data: dict[str, Any],
    school_names: list[str],
    filter_id: int,
) -> tuple[dict[str, dict[str, list[str]]], list[dict[str, Any]]]:
    """建立 {学院: {正式名: []}}，并返回学生节点列表（用于校验）。"""
    children = tree_data.get("child") or []
    student_node = next(
        (item for item in children if item.get("name") == "实装学生"), None
    )
    if student_node is None:
        raise CrawlError("GameKee 树中没有找到“实装学生”")
    students = [item for item in (student_node.get("child") or []) if isinstance(item, dict)]
    if not students:
        raise CrawlError("GameKee 树中没有学生")

    school_ids = {
        int(item["id"]): str(item["name"])
        for item in walk_options(
            next(
                f
                for f in filter_data.get("entry_filter") or []
                if f.get("name") == "就读学校"
            ).get("children") or []
        )
        if item.get("id") is not None and item.get("name")
    }
    groups: dict[str, dict[str, list[str]]] = {name: {} for name in school_names}
    attrs = filter_data.get("entry_filter_attr") or {}
    for student in students:
        name = str(student.get("name") or "").strip()
        if not name:
            continue
        student_id = str(student.get("id"))
        school_name = "其他"
        for attr in attrs.get(student_id) or []:
            if attr.get("input_id") != filter_id:
                continue
            for raw_id in values_from_filter_attr(attr):
                try:
                    candidate_id = int(str(raw_id).strip())
                except (TypeError, ValueError):
                    continue
                if candidate_id in school_ids:
                    school_name = school_ids[candidate_id]
                    break
            if school_name != "其他":
                break
        groups.setdefault(school_name, {})
        groups[school_name][name] = split_aliases(student.get("name_alias"))
    return groups, students


def kivo_forms(student: dict[str, Any]):
    """返回 (语言后缀, 姓, 名, 服装名) 的可用组合。"""
    default_skin = str(student.get("skin") or "").strip()
    for suffix in ("", "_cn", "_jp"):
        given = str(student.get("given_name" + suffix) or "").strip()
        if not given:
            continue
        family = str(student.get("family_name" + suffix) or "").strip()
        skin = str(student.get("skin" + suffix) or "").strip()
        yield suffix, family, given, skin or default_skin


def has_variant_suffix(name: str) -> bool:
    return re.search(r"\([^()]*\)$", name) is not None


def skin_compatible(official_name: str, skin: str) -> bool:
    """判断 GameKee 名称中的括号后缀是否可能对应 Kivo 的某套服装。"""
    match = re.search(r"\(([^()]*)\)$", official_name)
    if match is None:
        return not skin
    suffix = match.group(1)
    if not skin:
        return False
    return skin in suffix or suffix in skin or (skin == "西装" and suffix == "礼服")


def match_kivo_records(
    kivo_students: list[dict[str, Any]],
    students: list[dict[str, Any]],
    groups: dict[str, dict[str, list[str]]],
) -> dict[str, set[str]]:
    """把 Kivo 学生记录尽量稳定地对应到 GameKee 的正式角色名。

    返回 {Kivo 记录 id: {GameKee 正式名, ...}}。只有在证据足够时才写入，
    无法确定时宁可忽略，不向错误角色塞别名。
    """
    official: dict[str, str] = {}
    alias_index: dict[str, set[str]] = defaultdict(set)
    for student in students:
        official_name = str(student.get("name") or "").strip()
        if not official_name:
            continue
        official[normalize(official_name)] = official_name
        alias_index[normalize(official_name)].add(official_name)
        for alias in split_aliases(student.get("name_alias")):
            alias_index[normalize(alias)].add(official_name)

    result: dict[str, set[str]] = {}
    for record in kivo_students:
        record_id = str(record.get("id"))
        official_hits: set[str] = set()
        for _, family, given, skin in kivo_forms(record):
            variants = [given + (f"({skin})" if skin else "")]
            if family:
                variants.append(family + variants[0])
            for variant in variants:
                hit = official.get(normalize(variant))
                if hit:
                    official_hits.add(hit)
        if official_hits:
            # 正常情况是一个；如多个，也保留了所有候选供调用方判断。
            result[record_id] = official_hits
            continue

        skin = str(record.get("skin") or "").strip()
        strong: set[str] = set()
        weak: set[str] = set()
        for _, family, given, form_skin in kivo_forms(record):
            if form_skin:
                for variant in (
                    f"{given}({form_skin})",
                    f"{family}{given}({form_skin})",
                ):
                    strong.update(alias_index.get(normalize(variant), ()))
            for variant in (given, family + given):
                weak.update(alias_index.get(normalize(variant), ()))

        if strong:
            pool = {name for name in strong if skin_compatible(name, skin)}
            if not pool:
                pool = strong
            if len(pool) > 1:
                # 典型情况：Kivo 的「星野 临战」同时对应攻击型/防御型两个正式词条。
                stems = {name.split("(", 1)[0] for name in pool}
                if len(stems) != 1:
                    continue
            result[record_id] = pool
            continue

        pool = set(weak)
        if len(pool) > 1:
            if skin:
                filtered = {name for name in pool if skin_compatible(name, skin)}
                if filtered:
                    pool = filtered
                else:
                    # 该服装在 GameKee 还没有独立词条时，只回落到唯一的无服装名。
                    bases = {name for name in pool if not has_variant_suffix(name)}
                    if len(bases) == 1:
                        pool = bases
            else:
                bases = {name for name in pool if not has_variant_suffix(name)}
                if bases:
                    pool = bases
        if len(pool) == 1:
            result[record_id] = pool

    # 手动消歧：Kivo 649「云林院 丽 / ウララ」与 莱伊 共享别名「丽」；
    # ウララ 对应 乌拉拉，而 342「野正 莱依 / レイ」才对应 莱伊。
    result["649"] = {"乌拉拉"}
    return result


def make_kivo_alias(family: str, given: str, skin: str) -> str:
    """按约定格式拼接：姓 + LF + 名 + CR + (服装)。"""
    text = f"{family}\n{given}" if family else given
    if skin:
        text += f"\r({skin})"
    return text


def add_kivo_aliases(
    groups: dict[str, dict[str, list[str]]],
    kivo_students: list[dict[str, Any]],
    record_targets: dict[str, set[str]],
) -> int:
    targets = {
        name: aliases
        for school in groups.values()
        for name, aliases in school.items()
    }
    added = 0
    for record in kivo_students:
        target_names = record_targets.get(str(record.get("id")))
        if not target_names:
            continue
        default_family = str(record.get("family_name") or "").strip()
        default_given = str(record.get("given_name") or "").strip()
        default_skin = str(record.get("skin") or "").strip()
        aliases: list[str] = []
        for suffix in ("", "_cn", "_jp"):
            given = str(record.get("given_name" + suffix) or default_given).strip()
            if not given:
                continue
            family = str(record.get("family_name" + suffix) or default_family).strip()
            skin = str(record.get("skin" + suffix) or default_skin).strip()
            aliases.append(make_kivo_alias(family, given, skin))
        for target in target_names:
            alias_list = targets.get(target)
            if alias_list is None:
                continue
            for alias in aliases:
                if alias not in alias_list:
                    alias_list.append(alias)
                    added += 1
    return added


def build_characters() -> tuple[dict[str, dict[str, list[str]]], dict[str, int]]:
    client = GameKeeClient()
    tree_data = client.get_tree(23941)

    student_node = next(
        (item for item in tree_data.get("child") or [] if item.get("name") == "实装学生"),
        None,
    )
    if student_node is None:
        raise CrawlError("GameKee 树中没有找到“实装学生”")
    filter_data = client.get_filter(int(student_node["id"]))

    filter_id, school_names = parse_school_filter(filter_data)
    groups, students = build_school_groups(
        tree_data, filter_data, school_names, filter_id
    )

    kivo_students = fetch_kivo_students()
    targets = match_kivo_records(kivo_students, students, groups)
    added = add_kivo_aliases(groups, kivo_students, targets)
    stats = {
        "students": len(students),
        "kivo_students": len(kivo_students),
        "matched_kivo_records": len(targets),
        "added_aliases": added,
    }
    return groups, stats


def main() -> None:
    parser = argparse.ArgumentParser(description="更新碧蓝档案角色速查表 data/characters.json")
    parser.add_argument(
        "--output",
        default=str(DEFAULT_OUTPUT),
        help="输出文件（默认：仓库的 data/characters.json）",
    )
    args = parser.parse_args()

    characters, stats = build_characters()
    output = Path(args.output)
    output.parent.mkdir(parents=True, exist_ok=True)
    output.write_text(
        json.dumps(characters, ensure_ascii=False, indent=2) + "\n",
        encoding="utf-8",
        newline="\n",
    )
    print(
        f"已写入 {output.resolve()}："
        f"{len(characters)} 个学院，{stats['students']} 名角色；"
        f"Kivo {stats['kivo_students']} 条记录，"
        f"匹配 {stats['matched_kivo_records']} 条，"
        f"新增 {stats['added_aliases']} 个别名。"
    )


if __name__ == "__main__":
    main()
