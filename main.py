"""修仙之旅：洛普西斯大陆转世修炼."""

from __future__ import annotations

import json
import random
import time
from pathlib import Path

from astrbot.api import logger
from astrbot.api.event import AstrMessageEvent, filter
from astrbot.api.star import Context, Star, StarTools

from .core.storage import PlayerStore


class ImmortalPlugin(Star):
    """修仙插件主类."""

    def __init__(self, context: Context):
        super().__init__(context)
        self.data_dir = Path(StarTools.get_data_dir("astrbot_plugin_immortal"))
        self.data_dir.mkdir(parents=True, exist_ok=True)
        self.store = PlayerStore(self.data_dir / "players.json")

        # 加载静态数据
        data_file = Path(__file__).parent / "core" / "data.json"
        with open(data_file, encoding="utf-8") as f:
            self.data = json.load(f)

        self.death_reasons = self.data["death_reasons"]
        self.elements = self.data["elements"]
        self.classes = self.data["classes"]
        self.break_config = self.data["break_config"]
        logger.info("[immortal] 插件初始化完成")

    def _get_class_levels(self, char_class: str) -> list[dict]:
        """获取指定职业的等级表."""
        for cls in self.classes:
            if cls["name"].startswith(char_class):
                return cls["levels"]
        return []

    def _get_level_info(self, char_class: str, level: int) -> dict | None:
        """获取指定等级信息."""
        levels = self._get_class_levels(char_class)
        if 0 < level <= len(levels):
            return levels[level - 1]
        return None

    def _format_player_status(self, player: dict) -> str:
        """格式化玩家状态."""
        element_info = next((e for e in self.elements if e["name"] == player["element"]), {})
        element_emoji = element_info.get("emoji", "")
        levels = self._get_class_levels(player["char_class"])
        level_info = levels[player.get("level", 1) - 1] if levels else {}
        next_level = levels[player.get("level", 1)] if player.get("level", 1) < len(levels) else None

        spirit = player.get("spirit", 0)
        death_reason = self.death_reasons[player.get("death_reason_idx", 0)]

        status = (
            f"⚔️ {player['nickname']} 的修仙状态\n"
            f"═══════════════════\n"
            f"职业：{player['char_class']} {level_info.get('name', '')} (Lv.{player.get('level', 1)})\n"
            f"元素：{element_emoji} {player['element']}\n"
            f"灵力：{spirit}"
        )

        if next_level:
            status += f"/{next_level['spirit']}"
            status += f"\n下一级：{next_level['name']} (需 {next_level['spirit']} 灵力)"
        else:
            status += "\n已达最高境界！"

        status += f"\n前世：{death_reason}"
        return status

    @filter.command("开始修仙", alias={"修仙开始"})
    async def cmd_start(self, event: AstrMessageEvent):
        """开始修仙之旅：创建角色."""
        user_id = str(event.get_sender_id())

        # 检查是否已有角色
        if self.store.has_player(user_id):
            player = self.store.get_player(user_id)
            yield event.plain_result(f"你已经在这片大陆上了！\n\n{self._format_player_status(player)}")
            return

        # 随机前世
        death_reason_idx = random.randint(0, len(self.death_reasons) - 1)
        death_reason = self.death_reasons[death_reason_idx]

        # 随机元素
        element = random.choice(self.elements)

        # 存储临时数据（待选择职业）
        self.store.set_pending(user_id, death_reason_idx, element["name"])

        yield event.plain_result(
            f"🌙 **转世**\n\n"
            f"你上一世：{death_reason}\n\n"
            f"如今你转世来到了**洛普西斯大陆**，\n"
            f"这是一个剑与魔法的世界。\n\n"
            f"你是否愿意在此大陆开启你的传奇之旅？\n\n"
            f"发送 `选择职业 剑士` 或 `选择职业 魔法师` 开始你的旅程！"
        )

    @filter.command("选择职业", alias={"选职业"})
    async def cmd_choose_class(self, event: AstrMessageEvent, raw: str = ""):
        """选择职业：剑士 或 魔法师."""
        user_id = str(event.get_sender_id())
        raw = (raw or "").strip()

        if raw not in ("剑士", "魔法师"):
            yield event.plain_result("用法：选择职业 剑士/魔法师")
            return

        nickname = event.get_sender_name() or f"旅人{user_id[-4:]}"

        # 检查是否有待创建的角色
        pending_data = self.store.get_pending(user_id)
        if not pending_data:
            yield event.plain_result("请先发送 `开始修仙` 开启你的旅程！")
            return

        death_reason_idx = pending_data["_pending_death_reason"]
        element = pending_data["_pending_element"]

        # 创建角色
        player = self.store.create_player(
            user_id=user_id,
            nickname=nickname,
            death_reason_idx=death_reason_idx,
            element=element,
            char_class=raw,
        )

        element_info = next((e for e in self.elements if e["name"] == element), {})
        yield event.plain_result(
            f"✨ **觉醒**\n\n"
            f"你选择了 **{raw}** 之路，觉醒了 **{element}** 元素亲和。\n"
            f"元素特性：{element_info.get('desc', '')}\n\n"
            f"═══════════════════\n"
            f"{self._format_player_status(player)}\n\n"
            f"发送 `打坐` 积累灵力，`探索` 获得机缘。"
        )

    @filter.command("我的修为", alias={"修为"})
    async def cmd_status(self, event: AstrMessageEvent):
        """查看修仙状态."""
        user_id = str(event.get_sender_id())
        if not self.store.has_player(user_id):
            yield event.plain_result("你还未开启修仙之旅，发送 `开始修仙` 开始！")
            return
        player = self.store.get_player(user_id)
        yield event.plain_result(self._format_player_status(player))

    @filter.command("打坐", alias={"修炼"})
    async def cmd_mediate(self, event: AstrMessageEvent):
        """打坐修炼，积累灵力."""
        user_id = str(event.get_sender_id())
        player = self.store.get_player(user_id)

        if not player or "level" not in player:
            yield event.plain_result("你还未开启修仙之旅，发送 `开始修仙` 开始！")
            return

        # 冷却检查（10 分钟）
        now = time.time()
        last = player.get("last_mediate", 0)
        cooldown = 600
        if now - last < cooldown:
            remain = int(cooldown - (now - last))
            yield event.plain_result(f"刚打坐过，还需 {remain // 60} 分钟才能再次修炼。")
            return

        # 随机获得灵力 5-15 点
        spirit_gain = random.randint(5, 15)
        new_spirit = player.get("spirit", 0) + spirit_gain
        self.store.update_player(user_id, spirit=new_spirit, last_mediate=now)

        element = player["element"]
        element_info = next((e for e in self.elements if e["name"] == element), {})
        element_emoji = element_info.get("emoji", "")

        yield event.plain_result(
            f"🧘 打坐修炼...\n\n"
            f"你静坐调息，引导 {element_emoji} {element} 元素入体，\n"
            f"获得 **{spirit_gain}** 点灵力。\n\n"
            f"当前灵力：{new_spirit}"
        )

    @filter.command("探索", alias={"冒险"})
    async def cmd_explore(self, event: AstrMessageEvent):
        """外出探索，获得机缘."""
        user_id = str(event.get_sender_id())
        player = self.store.get_player(user_id)

        if not player or "level" not in player:
            yield event.plain_result("你还未开启修仙之旅，发送 `开始修仙` 开始！")
            return

        # 冷却检查（30 分钟）
        now = time.time()
        last = player.get("last_explore", 0)
        cooldown = 1800
        if now - last < cooldown:
            remain = int(cooldown - (now - last))
            yield event.plain_result(f"刚探索过，还需 {remain // 60} 分钟才能再次外出。")
            return

        # 随机事件
        events = [
            ("发现灵草", random.randint(10, 30), "在山谷中发现一株灵草，服下后灵力大增。"),
            ("遇到前辈", random.randint(20, 50), "遇到一位隐居前辈，指点迷津，获得修炼心得。"),
            ("击败魔兽", random.randint(15, 40), "与一只低阶魔兽搏斗并获胜，吸收其精血。"),
            ("找到秘籍", random.randint(25, 60), "在遗迹中发现一本残破秘籍，参悟后获益匪浅。"),
            ("意外之财", random.randint(5, 20), "捡到一块灵石，蕴含丰富灵力。"),
        ]

        event_result = random.choice(events)
        spirit_gain = event_result[1]
        new_spirit = player.get("spirit", 0) + spirit_gain
        self.store.update_player(user_id, spirit=new_spirit, last_explore=now)

        yield event.plain_result(
            f"🗺️ 探索中...\n\n"
            f"**{event_result[0]}**\n"
            f"{event_result[2]}\n\n"
            f"获得 **{spirit_gain}** 点灵力。\n"
            f"当前灵力：{new_spirit}"
        )

    @filter.command("突破", alias={"升级"})
    async def cmd_breakthrough(self, event: AstrMessageEvent):
        """尝试突破到下一等级."""
        user_id = str(event.get_sender_id())
        player = self.store.get_player(user_id)

        if not player or "level" not in player:
            yield event.plain_result("你还未开启修仙之旅，发送 `开始修仙` 开始！")
            return

        current_level = player.get("level", 1)
        levels = self._get_class_levels(player["char_class"])
        next_level_info = levels[current_level] if current_level < len(levels) else None

        if not next_level_info:
            yield event.plain_result("你已达到最高境界！")
            return

        required_spirit = next_level_info["spirit"]
        current_spirit = player.get("spirit", 0)

        if current_spirit < required_spirit:
            yield event.plain_result(
                f"灵力不足！\n"
                f"当前：{current_spirit}\n"
                f"需要：{required_spirit}\n"
                f"继续修炼吧。"
            )
            return

        # 计算突破成功率
        success_rates = self.break_config["success_rates"]
        success_rate = success_rates[min(current_level - 1, len(success_rates) - 1)]

        # 消耗灵力
        new_spirit = current_spirit - required_spirit

        # 判断是否成功
        if random.random() < success_rate:
            # 突破成功
            new_level = current_level + 1
            self.store.update_player(user_id, spirit=new_spirit, level=new_level)

            next_level_name = next_level_info["name"]
            yield event.plain_result(
                f"🌟 **突破成功！**\n\n"
                f"你成功突破到 **{next_level_name}** (Lv.{new_level})！\n\n"
                f"灵力消耗：{required_spirit}\n"
                f"剩余灵力：{new_spirit}\n\n"
                f"继续修炼，向着更高的境界迈进！"
            )
        else:
            # 突破失败，灵力倒退一半
            fail_penalty = self.break_config["fail_penalty"]
            lost_spirit = int(required_spirit * fail_penalty)
            new_spirit = max(0, current_spirit - lost_spirit)
            self.store.update_player(user_id, spirit=new_spirit)

            yield event.plain_result(
                f"💥 **突破失败！**\n\n"
                f"你尝试突破到 **{next_level_info['name']}**，\n"
                f"但灵力失控，反噬自身。\n\n"
                f"灵力倒退：{lost_spirit}\n"
                f"当前灵力：{new_spirit}\n\n"
                f"不要气馁，继续修炼！"
            )

    @filter.command("修仙排行榜", alias={"修仙榜", "修炼榜"})
    async def cmd_ranking(self, event: AstrMessageEvent):
        """查看修仙排行榜."""
        all_players = self.store.get_all_players()

        if not all_players:
            yield event.plain_result("还没有人开启修仙之旅。")
            return

        lines = ["🏆 **修仙排行榜**\n"]
        medals = ["🥇", "🥈", "🥉"]

        for i, player in enumerate(all_players[:10]):
            if i < 3:
                medal = medals[i]
            else:
                medal = f"{i + 1}."
            levels = self._get_class_levels(player["char_class"])
            level_info = levels[player.get("level", 1) - 1] if levels else {}
            lines.append(
                f"{medal} {player['nickname']}：{level_info.get('name', '')} "
                f"(灵力 {player.get('spirit', 0)})"
            )

        yield event.plain_result("\n".join(lines))