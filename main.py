import aiohttp
import re
import json
import os

from astrbot.api.event import filter, AstrMessageEvent
from astrbot.api.star import Context, Star
from astrbot.api import logger, AstrBotConfig
from astrbot.api.message_components import At, Image, Plain

from .gamekee import GameKeeArticleFetcher

ARONA_API = "https://arona.diyigemt.com/api/v2"
ARONA_CDN = "https://arona.cdn.diyigemt.com/image"

class BaGuidePlugin(Star):
    def __init__(self, context: Context, config: AstrBotConfig):
        super().__init__(context)
        self.config = config

    def normalize_name(self, raw_name: str) -> str:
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

    @filter.event_message_type(filter.EventMessageType.ALL)
    async def router(self, event: AstrMessageEvent):

        msg = event.message_str.strip()

        guide_cmd = self.config.get(
            "guide",
            "攻略"
        )

        global_actors = self.config.get(
            "global_actors",
            [
                "国际服千里眼",
            ]
        )

        cn_actors = self.config.get(
            "cn_actors",
            [
                "国服千里眼",
            ]
        )

        global_acts = self.config.get(
            "global_acts",
            [
                "国际服活动",
            ]
        )

        cn_acts = self.config.get(
            "cn_acts",
            [
                "国服活动",
            ]
        )

        def extract(cmds: list[str]):
            """
            匹配命令别名。

            返回：
                (匹配到的命令, 参数)

            例如：
                国际服千里眼
                    -> ("国际服千里眼", "")

                国际服未来视 abc
                    -> ("国际服未来视", "abc")

                没有匹配
                    -> (None, None)
            """

            # 长命令优先，避免存在前缀关系时产生错误匹配
            print(msg)
            for cmd in sorted(cmds, key=len, reverse=True):

                if msg == cmd:
                    return cmd, ""

                if msg.startswith(cmd + " "):
                    raw = msg[len(cmd):].lstrip()
                    return cmd, raw

            return None, None

        # 攻略
        matched, raw = extract([guide_cmd])

        if matched is not None:
            async for r in self._handle_guide(event, raw):
                yield r
            return

        # 国际服千里眼
        matched, raw = extract(global_actors)

        if matched is not None:
            async for r in self._send_fixed_guide(
                event,
                "国际服千里眼"
            ):
                yield r
            return

        # 国服千里眼
        matched, raw = extract(cn_actors)

        if matched is not None:
            async for r in self._send_fixed_guide(
                event,
                "国服千里眼"
            ):
                yield r
            return

        # 国际服活动
        matched, raw = extract(global_acts)

        if matched is not None:
            async for r in self._send_fixed_guide(
                event,
                "国际服活动"
            ):
                yield r
            return

        # 国服活动
        matched, raw = extract(cn_acts)

        if matched is not None:
            async for r in self._send_fixed_guide(
                event,
                "国服活动"
            ):
                yield r
            return

    # 攻略查询
    async def _handle_guide(self, event: AstrMessageEvent, raw_name: str):

        if not raw_name:
            yield event.plain_result(
                f"📖 碧蓝档案攻略查询\n"
                f"用法：{self.config.get('guide', '攻略')} <学生名>\n"
            )
            return

        name = self.normalize_name(raw_name)

        logger.info(f"攻略: 原始输入「{raw_name}」→ 规范化「{name}」")

        data = {}
        code = None
        async with aiohttp.ClientSession() as session:
            try:
                async with session.get(
                    f"{ARONA_API}/image?name={name}",
                    timeout=aiohttp.ClientTimeout(total=15),
                ) as resp:

                    text = await resp.text()

                    if resp.status != 200:
                        logger.error(f"Arona HTTP {resp.status}: {text}")
                        yield event.plain_result("接口请求失败，请稍后重试")
                        return

                    try:
                        data = json.loads(text)
                    except Exception:
                        logger.error(f"Arona 非JSON响应: {text}")
                        yield event.plain_result("接口返回异常")
                        return

                    if not isinstance(data, dict):
                        yield event.plain_result("接口结构异常")
                        return

                    code = data.get("code")
            except Exception as e:
                logger.error(f"Arona 请求异常: {e}")
                yield event.plain_result(f"请求失败：{str(e)}")
                return

        if code == 200:
            items = data.get("data", [])
            if not items:
                yield event.plain_result("攻略查询结果为空，请稍后重试。")
                return

            item = items[0]
            image_url = f"{ARONA_CDN}/s{item['content']}"

            yield event.image_result(image_url)

        elif code == 101:
            items = data.get("data", [])
            if not items:
                yield event.plain_result(f"没有找到有关「{name}」的攻略喵～")
                return

            lines = [f"⚠️ 没有找到有关「{name}」的攻略，你是否指的是："]
            for i, item in enumerate(items, 1):
                lines.append(f"  {i}. {item['name']}")

            yield event.plain_result("\n".join(lines))

        else:
            yield event.plain_result(f"查询失败（code={code})")


    # 排期查询
    async def _send_fixed_guide(self, event: AstrMessageEvent, name: str):
        gamekee_config = {
            "国际服千里眼": {
                "content_id": 150045,
                "cache_dir": "global",
                "image_index": 0,
            },
            "国际服活动": {
                "content_id": 150045,
                "cache_dir": "global",
                "image_index": 1,
            },
            "国服千里眼": {
                "content_id": 712953,
                "cache_dir": "cn",
                "image_index": 0,
            },
            "国服活动": {
                "content_id": 712953,
                "cache_dir": "cn",
                "image_index": 1,
            },
        }
        gamekee_info = gamekee_config.get(name)
        
        if gamekee_info:
            try:
                plugin_dir = os.path.dirname(__file__)

                cache_dir = os.path.join(
                    plugin_dir,
                    "cache",
                    gamekee_info["cache_dir"],
                )

                fetcher = GameKeeArticleFetcher(
                    cache_dir=cache_dir
                )

                actor, active = await fetcher.fetch(
                    content_id=gamekee_info["content_id"],
                    game_alias="ba",
                )

                # 根据 name 选择图片
                if gamekee_info["image_index"] == 0:
                    image_path = actor
                else:
                    image_path = active

                # 确认文件存在
                if os.path.isfile(image_path):
                    yield event.chain_result([
                        Image.fromFileSystem(
                            str(image_path)
                        )
                    ])
                    return

                raise FileNotFoundError(
                    f"GameKee 图片不存在：{image_path}"
                )

            except Exception as e:
                # GameKee 失败，不直接向用户报错
                # 而是继续走原来的 API 回退逻辑
                logger.error(f"[GameKee] 获取「{name}」失败，"f"回退到 Arona API：{e}")

        async with aiohttp.ClientSession() as session:
            try:
                async with session.get(
                    f"{ARONA_API}/image?name={name}",
                    timeout=aiohttp.ClientTimeout(total=15),
                ) as resp:
                    data = await resp.json()
            except Exception as e:
                yield event.plain_result(f"请求失败：{str(e)}")
                return

        if data.get("code") == 200 and data.get("data"):
            item = data["data"][0]
            image_url = f"{ARONA_CDN}/s{item['content']}"
            yield event.image_result(image_url)
        else:
            yield event.plain_result(f"未能获取「{name}」的攻略图喵～")