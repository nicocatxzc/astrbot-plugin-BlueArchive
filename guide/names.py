from __future__ import annotations

import re


def normalize_name(raw_name: str) -> str:
    """将用户输入的学生名规范化：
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
        "魔法": ["魔法少女","魔法"],
        "优香": ["邮箱"],
        "魔法玲纱": ["魔芋"],
        "魔法玲美": ["魔闪"],
        "玲纱":["芋泥"],
        "薄叶律":["抹茶"],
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
