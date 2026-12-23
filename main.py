from pathlib import Path

from astrbot.api.event import filter, AstrMessageEvent
from astrbot.api.star import Context, Star
from astrbot.api import logger, AstrBotConfig
from astrbot.api.message_components import Image

from .characters import (
    CharacterLookupError,
    FUZZY_MIN_CONFIDENCE,
    get_guide_image_path,
    normalize_name,
    resolve_character_name,
)
from .common.reply import Reply
from .guide import GuideService
from .schedule import ScheduleService
from .stage import StageService, parse_stage_name

PLUGIN_DIR = Path(__file__).resolve().parent
CACHE_ROOT = PLUGIN_DIR / "cache"


class BaGuidePlugin(Star):
    def __init__(self, context: Context, config: AstrBotConfig):
        super().__init__(context)
        self.config = config
        self.guide = GuideService(CACHE_ROOT, config)
        self.schedule = ScheduleService(CACHE_ROOT, config)
        self.stage = StageService(CACHE_ROOT, config)

    @staticmethod
    def _to_event_result(event: AstrMessageEvent, reply: Reply):
        if reply.text is not None:
            return event.plain_result(reply.text)
        if reply.image_path is not None:
            return event.chain_result([
                Image.fromFileSystem(str(reply.image_path))
            ])
        if reply.image_paths:
            return event.chain_result([
                Image.fromFileSystem(str(path))
                for path in reply.image_paths
            ])
        if reply.image_url is not None:
            return event.image_result(reply.image_url)
        return event.plain_result("没有可发送的内容")

    @filter.event_message_type(filter.EventMessageType.ALL)
    async def router(self, event: AstrMessageEvent):

        msg = event.message_str.strip()
        if msg.startswith("/"):
            msg = msg[1:].strip()

        guide_cmd = self.config.get(
            "guide",
            "攻略"
        )
        refresh_cmd = self.config.get(
            "refresh_cmd",
            "刷新缓存"
        )

        global_actors = self.config.get(
            "global_actors",
            ["国际服千里眼"]
        )

        cn_actors = self.config.get(
            "cn_actors",
            ["国服千里眼"]
        )

        global_acts = self.config.get(
            "global_acts",
            ["国际服活动"]
        )

        cn_acts = self.config.get(
            "cn_acts",
            ["国服活动"]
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
            for cmd in sorted(cmds, key=len, reverse=True):

                if msg == cmd:
                    return cmd, ""

                if msg.startswith(cmd + " "):
                    raw = msg[len(cmd):].lstrip()
                    return cmd, raw

            return None, None

        # 刷新缓存
        matched, raw = extract([refresh_cmd])
        if matched is not None:
            async for r in self._handle_refresh(event, raw):
                yield r
            return

        # 攻略
        matched, raw = extract([guide_cmd])
        if matched is not None:
            async for r in self._handle_guide(event, raw):
                yield r
            return

        # 国际服千里眼
        matched, raw = extract(global_actors)
        if matched is not None:
            async for r in self._handle_schedule(event, "国际服千里眼"):
                yield r
            return

        # 国服千里眼
        matched, raw = extract(cn_actors)
        if matched is not None:
            async for r in self._handle_schedule(event, "国服千里眼"):
                yield r
            return

        # 国际服活动
        matched, raw = extract(global_acts)
        if matched is not None:
            async for r in self._handle_schedule(event, "国际服活动"):
                yield r
            return

        # 国服活动
        matched, raw = extract(cn_acts)
        if matched is not None:
            async for r in self._handle_schedule(event, "国服活动"):
                yield r
            return

    # 攻略查询
    async def _handle_guide(self, event: AstrMessageEvent, raw_name: str):
        if not raw_name:
            yield event.plain_result(
                f"📖 碧蓝档案攻略查询\n"
                f"用法：{self.config.get('guide', '攻略')} <学生名或关卡号>\n"
                "关卡：30-1 / H30-1\n"
            )
            return

        stage_info = parse_stage_name(raw_name)
        if stage_info is not None:
            chapter, stage_name = stage_info
            logger.info(
                f"攻略: 原始输入「{raw_name}」→ 关卡「{stage_name}」"
            )
            reply = await self.stage.query(chapter, stage_name)
            if reply is None:
                logger.info(
                    f"[GameKee-Stage] 回退到 Arona：{stage_name}"
                )
                reply = await self.guide.query(stage_name)
            yield self._to_event_result(event, reply)
            return

        try:
            name = resolve_character_name(raw_name)
        except CharacterLookupError as exc:
            if exc.candidates and exc.confidences[0] >= FUZZY_MIN_CONFIDENCE:
                lines = [f"没有找到与「{raw_name}」唯一对应的角色，你是否指的是："]
                lines.extend(
                    f"  {index}. {candidate}"
                    for index, candidate in enumerate(exc.candidates, 1)
                )
                guide_cmd = self.config.get("guide", "攻略")
                lines.append(f"请发送「{guide_cmd} 角色完整名」重试。")
                yield event.plain_result("\n".join(lines))
                return
            # 不是角色名时保留原逻辑，继续尝试 Arona 的其他攻略关键词。
            reply = await self.guide.query(raw_name)
            yield self._to_event_result(event, reply)
            return

        image_path = get_guide_image_path(name)
        if image_path is not None:
            logger.info(f"攻略: 原始输入「{raw_name}」→ 本地角色「{name}」")
            yield self._to_event_result(event, Reply(image_path=image_path))
            return

        logger.info(f"攻略: 原始输入「{raw_name}」→ 角色「{name}」，回退到 Arona")
        reply = await self.guide.query(normalize_name(name))
        yield self._to_event_result(event, reply)

    # 排期查询
    async def _handle_schedule(self, event: AstrMessageEvent, name: str):
        reply = await self.schedule.query(name)
        if reply is not None:
            yield self._to_event_result(event, reply)
            return

        arona_name = self.schedule.arona_name(name)
        logger.info(f"[GameKee] 回退到 Arona：{arona_name}")
        reply = await self.guide.query(arona_name)
        yield self._to_event_result(event, reply)

    # 缓存刷新
    async def _handle_refresh(self, event: AstrMessageEvent, raw_target: str):
        target = raw_target.strip()
        refresh_cmd = self.config.get("refresh_cmd", "刷新缓存")

        if target in ("", "全部", "all", "ALL"):
            guide_count = self.guide.clear_cache()
            stage_count = self.stage.clear_cache()
            schedule_count = self.schedule.clear_cache()
            parts = [
                f"攻略 {guide_count} 个文件",
                f"关卡 {stage_count} 个文件",
                f"排期 {schedule_count} 个文件",
            ]
        elif target == "攻略":
            guide_count = self.guide.clear_cache()
            stage_count = self.stage.clear_cache()
            parts = [
                f"攻略 {guide_count} 个文件",
                f"关卡 {stage_count} 个文件",
            ]
        elif target.lower() in ("关卡", "stage"):
            stage_count = self.stage.clear_cache()
            parts = [f"关卡 {stage_count} 个文件"]
        elif target == "排期":
            schedule_count = self.schedule.clear_cache()
            parts = [f"排期 {schedule_count} 个文件"]
        else:
            yield event.plain_result(
                f"用法：{refresh_cmd} [攻略|关卡|排期]\n"
                "不填参数会同时清空全部缓存。"
            )
            return

        yield event.plain_result(
            "✅ 已清空缓存（" + "，".join(parts) + "），下次查询会重新获取。"
        )
