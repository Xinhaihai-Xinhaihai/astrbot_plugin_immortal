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

# 冷却时间（秒）
MEDIATE_COOLDOWN = 600      # 打坐 10 分钟
QUEST_COOLDOWN = 1800       # 做任务 30 分钟


class ImmortalPlugin(Star):
    """修仙插件主类."""

    def __init__(self, context: Context):
        super().__init__(context)
        self.data_dir = Path(StarTools.get_data_dir("astrbot_plugin_immortal"))
        self.data_dir.mkdir(parents=True, exist_ok=True)
        self.store = PlayerStore(self.data_dir / "players.json")

        core_dir = Path(__file__).parent / "core"
        with open(core_dir / "data.json", encoding="utf-8") as f:
            self.data = json.load(f)
        with open(core_dir / "tasks.json", encoding="utf-8") as f:
            self.task_data = json.load(f)

        self.death_reasons = self.data["death_reasons"]
        self.elements = self.data["elements"]
        self.classes = self.data["classes"]
        self.break_config = self.data["break_config"]
        self.tasks = self.task_data["tasks"]
        self.materials = self.task_data["materials"]
        logger.info("[immortal] 插件初始化完成，任务 %d 个", sum(len(v) for v in self.tasks.values()))

    # ---------------- 内部工具 ----------------

    def _get_class_levels(self, char_class: str) -> list[dict]:
        for cls in self.classes:
            if cls["name"].startswith(char_class):
                return cls["levels"]
        return []

    def _get_level_info(self, char_class: str, level: int) -> dict | None:
        levels = self._get_class_levels(char_class)
        if 0 < level <= len(levels):
            return levels[level - 1]
        return None

    def _element_info(self, element_name: str) -> dict:
        return next((e for e in self.elements if e["name"] == element_name), {})

    def _quest_range(self, level: int) -> list[int]:
        """可接任务的等级范围：当前级与低一级（不跨级、不接低两级及以下）."""
        return [lv for lv in (level, level - 1) if lv >= 1]

    def _format_player_status(self, player: dict) -> str:
        element_info = self._element_info(player["element"])
        element_emoji = element_info.get("emoji", "")
        levels = self._get_class_levels(player["char_class"])
        level = player.get("level", 1)
        level_info = levels[level - 1] if 0 < level <= len(levels) else {}
        next_level = levels[level] if level < len(levels) else None

        spirit = player.get("spirit", 0)
        death_reason = self.death_reasons[player.get("death_reason_idx", 0)]

        out = (
            f"⚔️ {player['nickname']} 的修仙状态\n"
            f"═══════════════════\n"
            f"职业：{player['char_class']} {level_info.get('name', '')} (Lv.{level})\n"
            f"元素：{element_emoji} {player['element']}\n"
            f"灵力：{spirit}"
        )
        if next_level:
            out += f"/{next_level['spirit']}\n下一级：{next_level['name']}（需 {next_level['spirit']} 灵力）"
        else:
            out += "\n已达此职业最高境界！"

        inventory = player.get("inventory") or {}
        if inventory:
            items = "、".join(f"{k}×{v}" for k, v in list(inventory.items())[:5])
            if len(inventory) > 5:
                items += f" 等 {len(inventory)} 种"
            out += f"\n材料：{items}"

        out += f"\n前世：{death_reason}"
        return out

    # ---------------- 转世与选职业 ----------------

    @filter.command("开始修仙", alias={"修仙开始"})
    async def cmd_start(self, event: AstrMessageEvent):
        """开始修仙之旅：随机前世与元素，然后选择职业."""
        user_id = str(event.get_sender_id())

        if self.store.has_player(user_id):
            player = self.store.get_player(user_id)
            yield event.plain_result(f"你已经在这片大陆上了！\n\n{self._format_player_status(player)}")
            return

        death_reason_idx = random.randint(0, len(self.death_reasons) - 1)
        death_reason = self.death_reasons[death_reason_idx]
        element = random.choice(self.elements)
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

        pending = self.store.get_pending(user_id)
        if not pending:
            yield event.plain_result("请先发送 `开始修仙` 开启你的旅程！")
            return

        nickname = event.get_sender_name() or f"旅人{user_id[-4:]}"
        player = self.store.create_player(
            user_id=user_id,
            nickname=nickname,
            death_reason_idx=pending["_pending_death_reason"],
            element=pending["_pending_element"],
            char_class=raw,
        )
        el = self._element_info(player["element"])

        yield event.plain_result(
            f"✨ **觉醒**\n\n"
            f"你选择了 **{raw}** 之路，觉醒了 **{player['element']}** 元素亲和。\n"
            f"元素特性：{el.get('desc', '')}\n\n"
            f"═══════════════════\n"
            f"{self._format_player_status(player)}\n\n"
            f"发送 `修仙菜单` 查看所有玩法。"
        )

    # ---------------- 菜单 ----------------

    @filter.command("修仙菜单", alias={"修仙帮助", "修仙说明"})
    async def cmd_menu(self, event: AstrMessageEvent):
        """修仙插件功能一览."""
        yield event.plain_result(
            "📜 **洛普西斯大陆 · 修仙指南**\n"
            "═══════════════════\n"
            "【角色】\n"
            "`开始修仙` 转世投胎，随机前世与元素\n"
            "`选择职业 剑士/魔法师` 选定职业正式启程\n"
            "`我的修为` 查看境界、灵力、材料、前世\n"
            "`修仙排行榜` 全服境界排行\n\n"
            "【修炼】\n"
            "`打坐` 静坐引元素入体，获得灵力\n"
            "　└ 冷却 10 分钟\n"
            "`突破` 灵力达标后冲击下一境界\n"
            "　└ 越往上成功率越低，失败会掉灵力\n\n"
            "【冒险家协会】\n"
            "`冒险家协会` 查看当前可接的任务等级与示例\n"
            "`做任务` 随机接取一个任务，赚灵力与材料\n"
            "　└ 只接本等级和低一级的任务，不能跨级\n"
            "　└ 冷却 30 分钟\n\n"
            "【职业体系】\n"
            "剑士：剑士→剑客→大剑客→剑尊→剑魔\n"
            "　　　→剑鬼→剑尊→剑仙→剑神\n"
            "法师：法士→法师→大法师→法尊→法魔\n"
            "　　　→法鬼→法尊→法仙→魔导师\n\n"
            "【元素】火 水 木 土 风 光 暗 冰 雷\n"
            "═══════════════════\n"
            "发送上述任一命令开始你的传奇之旅！"
        )

    @filter.command("我的修为", alias={"修为"})
    async def cmd_status(self, event: AstrMessageEvent):
        """查看修仙状态."""
        user_id = str(event.get_sender_id())
        if not self.store.has_player(user_id):
            yield event.plain_result("你还未开启修仙之旅，发送 `开始修仙` 开始！")
            return
        yield event.plain_result(self._format_player_status(self.store.get_player(user_id)))

    # ---------------- 修炼 ----------------

    @filter.command("打坐", alias={"修炼"})
    async def cmd_mediate(self, event: AstrMessageEvent):
        """打坐修炼，积累灵力（10 分钟冷却）."""
        user_id = str(event.get_sender_id())
        if not self.store.has_player(user_id):
            yield event.plain_result("你还未开启修仙之旅，发送 `开始修仙` 开始！")
            return

        player = self.store.get_player(user_id)
        now = time.time()
        left = MEDIATE_COOLDOWN - (now - player.get("last_mediate", 0))
        if left > 0:
            yield event.plain_result(f"刚打坐过，还需 {int(left // 60)} 分 {int(left % 60)} 秒才能再次修炼。")
            return

        spirit_gain = random.randint(5, 15)
        new_spirit = player.get("spirit", 0) + spirit_gain
        self.store.update_player(user_id, spirit=new_spirit, last_mediate=now)

        el = self._element_info(player["element"])
        yield event.plain_result(
            f"🧘 打坐修炼...\n\n"
            f"你静坐调息，引导 {el.get('emoji', '')} {player['element']} 元素入体，\n"
            f"获得 **{spirit_gain}** 点灵力。\n\n"
            f"当前灵力：{new_spirit}"
        )

    @filter.command("突破", alias={"升级"})
    async def cmd_breakthrough(self, event: AstrMessageEvent):
        """尝试突破到下一等级."""
        user_id = str(event.get_sender_id())
        if not self.store.has_player(user_id):
            yield event.plain_result("你还未开启修仙之旅，发送 `开始修仙` 开始！")
            return

        player = self.store.get_player(user_id)
        level = player.get("level", 1)
        levels = self._get_class_levels(player["char_class"])
        next_info = levels[level] if level < len(levels) else None
        if not next_info:
            yield event.plain_result("你已达到此职业最高境界！")
            return

        need = next_info["spirit"]
        cur = player.get("spirit", 0)
        if cur < need:
            yield event.plain_result(
                f"灵力不足！\n当前：{cur}\n需要：{need}\n继续修炼吧。"
            )
            return

        rates = self.break_config["success_rates"]
        rate = rates[min(level - 1, len(rates) - 1)]

        if random.random() < rate:
            self.store.update_player(user_id, spirit=cur - need, level=level + 1)
            yield event.plain_result(
                f"🌟 **突破成功！**\n\n"
                f"你成功突破到 **{next_info['name']}** (Lv.{level + 1})！\n\n"
                f"消耗灵力：{need}\n剩余灵力：{cur - need}\n\n"
                f"继续修炼，向着更高的境界迈进！"
            )
        else:
            lost = int(need * self.break_config["fail_penalty"])
            new_spirit = max(0, cur - lost)
            self.store.update_player(user_id, spirit=new_spirit)
            yield event.plain_result(
                f"💥 **突破失败！**\n\n"
                f"你尝试突破到 **{next_info['name']}**，\n"
                f"但灵力失控，反噬自身。\n\n"
                f"灵力倒退：{lost}\n当前灵力：{new_spirit}\n\n"
                f"不要气馁，继续修炼！"
            )

    # ---------------- 冒险家协会 ----------------

    @filter.command("冒险家协会", alias={"协会", "任务列表"})
    async def cmd_guild(self, event: AstrMessageEvent):
        """查看冒险家协会：可接任务等级与示例."""
        user_id = str(event.get_sender_id())
        if not self.store.has_player(user_id):
            yield event.plain_result("你还未开启修仙之旅，发送 `开始修仙` 开始！")
            return

        player = self.store.get_player(user_id)
        level = player.get("level", 1)
        level_info = self._get_level_info(player["char_class"], level) or {}
        allowed = self._quest_range(level)

        lines = [
            "🏛️ **冒险家协会**",
            "═══════════════════",
            f"你的境界：{level_info.get('name', '')} (Lv.{level})",
            f"可接任务等级：{'、'.join(f'Lv.{lv}' for lv in allowed)}",
            "（不跨级接任务，也不能接比自己低两级及以下的任务）",
            "",
        ]
        for lv in allowed:
            pool = self.tasks.get(str(lv), [])
            samples = random.sample(pool, min(3, len(pool)))
            lines.append(f"【Lv.{lv} 任务 · 共 {len(pool)} 个】")
            for t in samples:
                lines.append(f"  · {t['name']}（约 {t['spirit_base']} 灵力）")
            lines.append("")

        lines.append("发送 `做任务` 随机接取一个任务")
        yield event.plain_result("\n".join(lines))

    @filter.command("做任务", alias={"接任务", "冒险"})
    async def cmd_quest(self, event: AstrMessageEvent):
        """随机接取一个任务，获得灵力与材料（30 分钟冷却）."""
        user_id = str(event.get_sender_id())
        if not self.store.has_player(user_id):
            yield event.plain_result("你还未开启修仙之旅，发送 `开始修仙` 开始！")
            return

        player = self.store.get_player(user_id)
        now = time.time()
        left = QUEST_COOLDOWN - (now - player.get("last_quest", 0))
        if left > 0:
            yield event.plain_result(f"刚做完任务，还需 {int(left // 60)} 分 {int(left % 60)} 秒才能再接。")
            return

        level = player.get("level", 1)
        allowed = self._quest_range(level)
        candidates = []
        for lv in allowed:
            for t in self.tasks.get(str(lv), []):
                candidates.append((lv, t))
        if not candidates:
            yield event.plain_result("协会暂时没有适合你的任务。")
            return

        lv, task = random.choice(candidates)

        # 灵力：基础值 ±20%
        base = task["spirit_base"]
        spirit_gain = max(1, int(base * random.uniform(0.8, 1.2)))

        # 材料：每个 1-3 个
        got_materials = {}
        for m in task["materials"]:
            cnt = random.randint(1, 3)
            got_materials[m] = cnt

        # 更新玩家
        new_spirit = player.get("spirit", 0) + spirit_gain
        inventory = dict(player.get("inventory") or {})
        for m, c in got_materials.items():
            inventory[m] = inventory.get(m, 0) + c
        self.store.update_player(
            user_id, spirit=new_spirit, inventory=inventory, last_quest=now
        )

        # 格式化材料描述
        mat_lines = []
        for m, c in got_materials.items():
            desc = self.materials.get(m, "")
            mat_lines.append(f"  · {m} ×{c}" + (f"（{desc}）" if desc else ""))

        yield event.plain_result(
            f"📜 **接取任务：{task['name']}** (Lv.{lv})\n"
            f"═══════════════════\n"
            f"{task['desc']}\n\n"
            f"✅ 任务完成！\n\n"
            f"获得灵力：**{spirit_gain}**\n"
            f"获得材料：\n" + "\n".join(mat_lines) + "\n\n"
            f"当前灵力：{new_spirit}"
        )

    # ---------------- 排行榜 ----------------

    @filter.command("修仙排行榜", alias={"修仙榜", "修炼榜"})
    async def cmd_ranking(self, event: AstrMessageEvent):
        """查看修仙排行榜."""
        players = [p for p in self.store.get_all_players() if not p.get("_pending")]
        if not players:
            yield event.plain_result("还没有人开启修仙之旅。")
            return

        # 按等级+灵力排序
        players.sort(
            key=lambda p: (p.get("level", 1), p.get("spirit", 0)), reverse=True
        )

        medals = ["🥇", "🥈", "🥉"]
        lines = ["🏆 **修仙排行榜**\n"]
        for i, p in enumerate(players[:10]):
            medal = medals[i] if i < 3 else f"{i + 1}."
            info = self._get_level_info(p["char_class"], p.get("level", 1)) or {}
            lines.append(
                f"{medal} {p['nickname']}：{info.get('name', '')} (灵力 {p.get('spirit', 0)})"
            )
        yield event.plain_result("\n".join(lines))