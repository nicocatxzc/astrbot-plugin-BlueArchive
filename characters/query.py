"""角色名反查与角色评价图片路径查询工具（不依赖 AstrBot）。"""

from __future__ import annotations

import json
import re
import unicodedata
from collections import defaultdict
from difflib import SequenceMatcher
from functools import lru_cache
from pathlib import Path


ROOT_DIR = Path(__file__).resolve().parent.parent
DATA_DIR = ROOT_DIR / "data"
CHARACTERS_FILE = DATA_DIR / "characters.json"
GUIDE_INDEX_FILE = DATA_DIR / "guide_index.json"
STAGE_INDEX_FILE = DATA_DIR / "stage_index.json"
FUZZY_MIN_CONFIDENCE = 0.75
NO_DATA_MESSAGE = "无相关攻略数据，请联系管理员下载数据包"


class CharacterLookupError(LookupError):
    """无法把用户输入唯一地反推为角色正式名。

    ``candidates`` 是按置信度从高到低排列的候选角色名（最多 ``limit`` 个）；
    没有可靠候选时为空列表。完全匹配的候选置信度为 1.0，模糊候选为
    SequenceMatcher 相似度。
    """

    def __init__(
        self,
        query: str,
        candidates: list[str] | tuple[str, ...] = (),
        confidences: list[float] | tuple[float, ...] = (),
    ) -> None:
        self.query = query
        self.candidates = list(candidates)
        self.confidences = list(confidences)
        if self.candidates:
            message = f"无法确定角色「{query}」，最可能的角色：" + "、".join(self.candidates)
        else:
            message = f"没有找到与「{query}」匹配的角色"
        super().__init__(message)


def normalize_name(raw_name: str) -> str:
    """将用户输入的学生名规范化为 Arona 常见写法：
    - x（泳装）→ 泳装x
    - x（制服）→ 制服x
    - 新年x / x（正月）→ 正月x
    - 其他关键词同理，括号内为别名
    """
    raw_name = raw_name.strip()
    if not raw_name:
        return raw_name

    # 别名映射
    alias_map = {
        "泳装": ["泳装"],
        "制服": ["制服"],
        "正月": ["正月", "新年"],
        "偶像": ["偶像"],
        "女仆": ["女仆"],
        "兔女郎": ["兔女郎"],
        "体操服": ["体操服", "运动服"],
        "睡衣": ["睡衣"],
        "打工": ["打工"],
        "礼服": ["礼服"],
        "私服": ["私服"],
        "温泉": ["温泉"],
        "临战": ["临战", "武装"],
        "野营": ["野营"],
        "乐队": ["乐队"],
        "骑行": ["骑行", "自行车", "单车"],
        "魔法": ["魔法少女", "魔法"],
        "优香": ["邮箱"],
        "魔法玲纱": ["魔芋"],
        "魔法玲美": ["魔闪"],
        "玲纱": ["芋泥"],
        "薄叶律": ["抹茶"],
    }

    # 建立别名→标准词的反向映射
    alias_to_std = {}
    for std, aliases in alias_map.items():
        for a in aliases:
            alias_to_std[a] = std

    # 匹配末尾的（别名）
    m = re.search(r'[（(](.+?)[）)]$', raw_name)
    if m:
        inside = m.group(1)
        base = raw_name[:m.start()].strip()
        if inside in alias_to_std:
            std = alias_to_std[inside]
            return std + base

    # 检查是否以别名开头
    for alias, std in alias_to_std.items():
        if raw_name.startswith(alias):
            rest = raw_name[len(alias):]
            if rest:   # 确保后面还有名字
                return std + rest

    # 检查是否以别名结尾
    for alias, std in alias_to_std.items():
        if raw_name.endswith(alias) and len(raw_name) > len(alias):
            base = raw_name[:-len(alias)]
            return std + base

    # 无匹配，返回原样
    return raw_name


def _loose_name(value: str) -> str:
    """角色名匹配用的宽松形式：去空白、标点、全半角统一、忽略大小写。"""
    text = unicodedata.normalize("NFKC", str(value or "")).casefold()
    return "".join(
        char for char in text if unicodedata.category(char)[0] in ("L", "N")
    )


@lru_cache(maxsize=1)
def _character_index():
    """从 characters.json 建立正式名、别名及游戏内常用叫法的索引。"""
    try:
        data = json.loads(CHARACTERS_FILE.read_text(encoding="utf-8"))
    except (OSError, json.JSONDecodeError):
        return {}, {}, ()

    official_exact: dict[str, set[str]] = defaultdict(set)
    form_to_names: dict[str, set[str]] = defaultdict(set)
    forms_by_name: dict[str, set[str]] = {}

    if not isinstance(data, dict):
        return {}, {}, ()
    for characters in data.values():
        if not isinstance(characters, dict):
            continue
        for name, aliases in characters.items():
            if not isinstance(name, str) or not isinstance(aliases, list):
                continue
            forms: set[str] = set()
            raw_forms = [name]
            raw_forms.extend(alias for alias in aliases if isinstance(alias, str))
            for raw in raw_forms:
                forms.add(_loose_name(raw))
                # 旧版 normalize_name 的倒装形式（泳装星野、临战星野……）
                # 也是玩家常用的查询写法。
                forms.add(_loose_name(normalize_name(raw)))
            forms.discard("")
            if not forms:
                continue
            forms_by_name[name] = forms
            official_exact[_loose_name(name)].add(name)
            for form in forms:
                form_to_names[form].add(name)

    entries = tuple((name, tuple(forms)) for name, forms in forms_by_name.items())
    return official_exact, form_to_names, entries


@lru_cache(maxsize=1)
def _guide_index() -> dict[str, str]:
    """读取 update_guides.py 生成的 {角色正式名: 相对 data 目录路径}。"""
    try:
        data = json.loads(GUIDE_INDEX_FILE.read_text(encoding="utf-8"))
    except (OSError, json.JSONDecodeError):
        return {}
    if not isinstance(data, dict):
        return {}
    return {
        name: relative
        for name, relative in data.items()
        if isinstance(name, str) and isinstance(relative, str)
    }


@lru_cache(maxsize=1)
def _stage_index() -> dict[str, list[str]]:
    """读取 update_stage.py 生成的 {关卡名: [相对 data 路径, ...]}。"""
    try:
        data = json.loads(STAGE_INDEX_FILE.read_text(encoding="utf-8"))
    except (OSError, json.JSONDecodeError):
        return {}
    if not isinstance(data, dict):
        return {}
    return {
        name: [str(item) for item in relative_paths]
        for name, relative_paths in data.items()
        if isinstance(name, str)
        and isinstance(relative_paths, list)
        and relative_paths
        and all(isinstance(item, str) for item in relative_paths)
    }


def _candidate_scores(raw_name: str, limit: int) -> list[tuple[str, float]]:
    official_exact, form_to_names, entries = _character_index()
    if not entries:
        return []

    queries = [_loose_name(raw_name)]
    normalized = _loose_name(normalize_name(raw_name))
    if normalized and normalized not in queries:
        queries.append(normalized)
    queries = [query for query in queries if query]
    if not queries:
        return []

    for query in queries:
        exact_official = official_exact.get(query)
        if exact_official:
            return [
                (name, 1.0)
                for name in sorted(exact_official, key=lambda name: (len(name), name))[:limit]
            ]

    for query in queries:
        exact_alias = form_to_names.get(query)
        if exact_alias:
            return [
                (name, 1.0)
                for name in sorted(exact_alias, key=lambda name: (len(name), name))[:limit]
            ]

    scores: list[tuple[float, str]] = []
    for name, forms in entries:
        best = 0.0
        for query in queries:
            for form in forms:
                if not form:
                    continue
                if query in form:
                    score = 0.75 + 0.25 * len(query) / len(form)
                elif form in query:
                    score = 0.75 + 0.25 * len(form) / len(query)
                else:
                    score = SequenceMatcher(None, query, form).ratio()
                if score > best:
                    best = score
        if best > 0:
            scores.append((best, name))

    if not scores:
        return []
    scores.sort(key=lambda item: (-item[0], len(item[1]), item[1]))
    best_score = scores[0][0]
    if best_score < 0.45:
        return []

    result: list[tuple[str, float]] = []
    for score, name in scores:
        if score < max(0.45, best_score - 0.08):
            break
        result.append((name, score))
        if len(result) >= limit:
            break
    return result


def resolve_character_name(raw_name: str, limit: int = 5) -> str:
    """把用户输入反推为唯一的 GameKee 正式角色名。

    正式名和别名精确命中优先，其次才做宽松相似度匹配。唯一匹配且置信度达到
    ``FUZZY_MIN_CONFIDENCE`` 时返回角色名；找不到、存在多个候选或置信度不足时
    抛出 :class:`CharacterLookupError`，其中的 ``candidates`` / ``confidences``
    给出置信度最高的几个角色名。
    """
    raw_name = str(raw_name or "").strip()
    candidates = _candidate_scores(raw_name, limit)
    if len(candidates) != 1 or candidates[0][1] < FUZZY_MIN_CONFIDENCE:
        names = [name for name, _ in candidates]
        confidences = [score for _, score in candidates]
        raise CharacterLookupError(raw_name, names, confidences)
    return candidates[0][0]


def get_guide_image_path(name: str) -> Path | None:
    """按角色正式名返回角色评价图片的绝对路径，没有该角色的图片时返回 None。"""
    relative = _guide_index().get(name)
    if relative is None:
        return None
    path = DATA_DIR / relative
    return path if path.is_file() else None


def get_stage_image_paths(stage_name: str) -> list[Path] | None:
    """按关卡名返回本地关卡攻略图片的绝对路径列表；没有数据返回 None。"""
    relative_paths = _stage_index().get(str(stage_name or "").strip().upper())
    if not relative_paths:
        return None
    paths = [DATA_DIR / relative for relative in relative_paths]
    if not all(path.is_file() for path in paths):
        return None
    return paths or None


def reload_character_data() -> None:
    """清除内存索引；更新 data 目录后调用，无需重启即可读取新数据。"""
    _character_index.cache_clear()
    _guide_index.cache_clear()
    _stage_index.cache_clear()


__all__ = [
    "CHARACTERS_FILE",
    "DATA_DIR",
    "FUZZY_MIN_CONFIDENCE",
    "GUIDE_INDEX_FILE",
    "NO_DATA_MESSAGE",
    "STAGE_INDEX_FILE",
    "CharacterLookupError",
    "get_guide_image_path",
    "get_stage_image_paths",
    "normalize_name",
    "reload_character_data",
    "resolve_character_name",
]
