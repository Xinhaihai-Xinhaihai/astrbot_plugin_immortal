"""修仙之旅：洛普西斯大陆转世修炼."""

from __future__ import annotations

import json
import random
import time
from pathlib import Path

from astrbot.api import logger
from astrbot.api.event import AstrMessageEvent, MessageChain, filter
from astrbot.api.star import Context, Star, StarTools
from astrbot.api.message_components import At, Plain

from .core.render import render_text_card
from .core import daily, economy, handlers, sect_system, social, story, story
from .core.group import group_members
from .core.sect import SectStore
from .core.storage import PlayerStore
from .core.systems import Maze, SkillBook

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
        self.book = SkillBook()
        self.sects = SectStore(self.data_dir / "sects.json")
        self._pavilion_cache: dict[str, dict] = {}
        self.eco = economy.Economy()
        self.maze = Maze()
        logger.info("[immortal] 插件初始化完成，任务 %d 个，技能 %d 个，迷宫 %d 层",
                    sum(len(v) for v in self.tasks.values()),
                    len(self.book.by_name), self.maze.max_floor)

    # ---------------- 内部工具 ----------------

    def _get_class_levels(self, char_class: str) -> list[dict]:
        """按职业名匹配等级表。玩家存的是 剑士/魔法师，数据里是 剑士系/法师系."""
        # 前缀匹配（剑士 -> 剑士系）
        for cls in self.classes:
            if cls["name"].startswith(char_class):
                return cls["levels"]
        # 特例：魔法师 -> 法师系
        alias = {"魔法师": "法师系", "剑士": "剑士系"}
        target = alias.get(char_class)
        if target:
            for cls in self.classes:
                if cls["name"] == target:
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

    def _render_intro(self, death_reason: str) -> str:
        """转世故事开场渲染."""
        return render_text_card(
            "转世",
            [
                "你上一世：",
                death_reason,
                "",
                "如今你转世来到了洛普西斯大陆，",
                "这是一个剑与魔法的世界。",
                "",
                "你是否愿意在此大陆开启你的传奇之旅？",
            ],
        )

    def _render_status(self, player: dict) -> str:
        """把玩家状态渲染成图片：除材料外全部数据都上，材料只做一行简览."""
        levels = self._get_class_levels(player["char_class"])
        level = player.get("level", 1)
        info = levels[level - 1] if 0 < level <= len(levels) else {}
        next_info = levels[level] if level < len(levels) else None

        max_mp = self.book.max_mp(level)
        maze_state = player.get("maze") or {}
        body = player.get("body") or {}
        trained = player.get("trained") or {}
        eco = self.eco
        stats = eco.equip_stats(eco, player) if hasattr(eco, "equip_stats") else None

        lines = [
            f"{player['nickname']}　{player['char_class']} {info.get('name', '')}（Lv.{level}）",
            f"元素：{player['element']}",
        ]
        if next_info:
            lines.append(f"灵力：{player.get('spirit', 0)} / {next_info['spirit']}（下一级 {next_info['name']}）")
        else:
            lines.append(f"灵力：{player.get('spirit', 0)}（已达最高境界）")
        lines += [
            f"魔力：{player.get('mp', max_mp)} / {max_mp}",
            f"技能：{len(player.get('skills') or {})} / {self.book.slots(level)}",
            f"历练：体修 Lv.{body.get('level', 1)}　迷宫最深第 {player.get('maze_best', 0)} 层",
            f"切磋：{player.get('pvp_win', 0)} 胜 {player.get('pvp_lose', 0)} 负",
            f"辰：{player.get('coins', 0)}",
        ]
        # 战斗总属性（装备+体修+技能栏）
        if stats:
            lines.append(
                f"总攻 {stats.get('attack', 0) + stats.get('magic', 0)}　总防 {stats.get('armor', 0)}"
                f"　气血 {200 + level * 120 + stats.get('armor', 0) * 2 + stats.get('bonus_hp', 0)}"
                f"　全元素 +{stats.get('elem_all', 0) * 100:.0f}%"
            )

        # 装备
        equipped = player.get("equipped") or {}
        if stats:
            lines.append("【装备】")
            for slot in ("头", "身", "裤", "鞋"):
                rec = equipped.get(slot)
                if not rec:
                    lines.append(f"　{slot}：空")
                    continue
                item, setdef = eco.item_by_name.get(rec["name"], ({}, {}))
                mult = 1 + eco.enhance["per_level_pct"] * rec.get("plus", 0)
                props = []
                if item.get("armor"):
                    props.append(f"护甲 {int(item['armor'] * mult)}")
                if item.get("attack"):
                    props.append(f"攻击 {int(item['attack'] * mult)}")
                if item.get("magic"):
                    props.append(f"法强 {int(item['magic'] * mult)}")
                lines.append(f"　{slot}：{rec['name']} +{rec.get('plus', 0)}　" + "　".join(props))
            if stats.get("sets"):
                lines.append("【套装】")
                for sname, n in stats["sets"].items():
                    if n >= 2:
                        sd = eco.set_by_name.get(sname) or {}
                        desc = (sd.get("bonus_4") if n >= 4 else sd.get("bonus_2") or {}).get("desc", "")
                        lines.append(f"　· {sname}（{n} 件）{desc}")

        # 材料只做一行简览
        inv = player.get("inventory") or {}
        if inv:
            lines.append(f"【材料】{len(inv)} 种 / {sum(inv.values())} 件（发 `材料` 查看）")
        else:
            lines.append("【材料】空")

        lines.append(f"【前世】{self.death_reasons[player.get('death_reason_idx', 0)]}")

        return render_text_card(f"{player['nickname']} 的修仙状态", lines)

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
            yield event.image_result(self._render_status(player)).message("你已经在这片大陆上了！")
            return

        death_reason_idx = random.randint(0, len(self.death_reasons) - 1)
        death_reason = self.death_reasons[death_reason_idx]
        element = random.choice(self.elements)
        self.store.set_pending(user_id, death_reason_idx, element["name"])

        yield event.image_result(self._render_intro(death_reason)).message(
            "发送 `选择职业 剑士` 或 `选择职业 魔法师` 开始你的旅程！"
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
        # 新人礼包：万象轮回丹
        self.store.update_player(user_id, inventory={"万象轮回丹": 1}, coins=0)
        el = self._element_info(player["element"])

        yield event.image_result(
            self._render_status(player)
        ).message(
            f"你选择了 {raw} 之路，元素特性：{el.get('desc', '')}。\n"
            f"🎁 新人礼包：赠送「万象轮回丹」×1，用 `喝药 万象轮回丹` 可重选元素。\n"
            f"发送 `修仙菜单` 查看所有玩法。"
        )

    # ---------------- 菜单 ----------------

    @filter.command("修仙菜单", alias={"修仙帮助", "修仙说明"})
    async def cmd_menu(self, event: AstrMessageEvent):
        """修仙插件功能一览."""
        body = [
            "【角色】",
            "　开始修仙　　　　　　　　｜转世投胎，随机前世与元素",
            "　选择职业 剑士/魔法师　　｜选定职业后正式启程",
            "　我的修为　　　　　　　　｜境界、灵力、装备等全部状态",
            "　个人面板　　　　　　　　｜装备属性与套装效果",
            "　修仙排行榜　　　　　　　｜全服境界排行",
            "",
            "【修炼】",
            "　打坐　　　　　　　　　　｜获得灵力并回满魔力（10 分钟冷却）",
            "　突破　　　　　　　　　　｜灵力达标后冲击下一境界",
            "　锻炼　　　　　　　　　　｜淬体涨经验自动升级，永久加攻击/气血/防御",
            "",
            "【技能】",
            "　技能列表　　　　　　　　｜本职业本元素可学的剑术/法术",
            "　学习技能 <名>　　　　　｜学会一个技能（每级可学 等级×3 个）",
            "　遗忘技能 <名>　　　　　｜腾出技能栏",
            "　我的技能　　　　　　　　｜威力、耗蓝与熟练度进度",
            "",
            "【冒险家协会】",
            "　冒险家协会　　　　　　　｜查看可接任务等级与示例",
            "　做任务　　　　　　　　　｜随机接一个任务（30 分钟冷却）",
            "",
            "【迷宫 · 100 层】",
            "　挑战迷宫　　　　　　　　｜从当前层开始闯",
            "　继续　　　　　　　　　　｜通关后打下一层",
            "　退出迷宫　　　　　　　　｜收手离开（触发 2 小时冷却）",
            "　扫荡迷宫　　　　　　　　｜扫荡已通关层数（3 小时冷却）",
            "　迷宫状态　　　　　　　　｜下一层怪物血量、预计伤害、通关率",
            "　迷宫排行　　　　　　　　｜按历史最深层数排名",
            "",
            "【主线 · 10 章 50 支线】",
            "　主线　　　　　　　　　　｜看当前章节故事与支线清单",
            "　未完成支线 [章号/全部]　｜按章节分组看还没做完的支线",
            "　做支线 <名>　　　　　　｜完成一条，每章 3 条解锁下一章（15 分钟冷却）",
            "",
            "【商店 · 货币 辰】",
            "　商店　　　　　　　　　　｜出售材料换辰（出售 <材料> [数量]）",
            "　一键出售 <品级>　　　　｜一次卖掉该品级及以下所有材料",
            "　商城　　　　　　　　　　｜材料 / 药水 / 强化材料 / 装备 总览",
            "　材料　　　　　　　　　　｜按灵材丹材器材奇物分类查背包",
            "　使用材料 <名>　　　　　｜直接服用灵材（每样有冷却与次数）",
            "",
            "【NPC】",
            "　珍宝阁 / 购买 <名> ｜ 旭无极的高级材料（传说以上）与突破强化道具",
            "　药剂铺 / 购买 <药>　　　｜米灵的药水（普通~传说五档品质）",
            "　杂货铺 / 购买杂货 <名>　｜伍珉贤的常规材料（五档品质都有）",
            "　铁匠铺　　　　　　　　　｜本职业全等级套装一览",
            "　查看装备材料 <套装名>　｜看每件装备要什么材料",
            "　装备背包 / 装备栏　　　｜查看身上、装备栏里的装备",
            "　换装备 <名>　　　　　　｜从装备栏换上新装备",
            "　吃灵材 <名>　　　　　　｜灵材直接服用（同 使用材料）",
            "　制造装备 <名>　　　　　｜按等级耗时 2 分钟 ~ 24 小时",
            "　锻造进度　　　　　　　　｜查看制造进度并领取",
            "　强化装备 部位　　　　　｜每级 +12%，成功率递减",
            "　购买装备 <名>　　　　　｜成品直购，贵 3 倍但不用等",
            "　购买强化材料 <名>　　　｜精炼石、星尘砂、幸运符",
            "　购买突破材料 <名>　　　｜破境符、天机丹、九转金丹",
            "",
            "【切磋 · 仅限本群】",
            "　切磋 @群友　　　　　　｜发起邀请，对方 90 秒内需回应",
            "　出招 <技能>　　　　　　｜回合制对战，每回合 30 秒",
            "　普攻 / 喝药 <药> / 认输 / 切磋状态",
            "　同意切磋 / 拒绝切磋　　｜被邀请方回应",
            "　切磋榜　　　　　　　　｜本群战绩排行",
            "",
            "【宗门 · 全服通用】",
            "　创建宗门 <名>　　　　　｜全服唯一名",
            "　加入宗门 <名> / 退出宗门",
            "　我的宗门 / 宗门列表",
            "　一人只能入一个宗门，退出后 24 小时冷却",
            "",
            "【职业体系 · 10 级】",
            "　剑士：剑士 剑客 大剑客 剑宗 剑魔 剑鬼 剑尊 剑仙 剑神 魔剑神",
            "　法师：法士 法师 大法师 法宗 法魔 法鬼 法尊 法仙 魔导师 魔导神",
            "　第 10 级需 3000 万灵力：迷宫通关率翻倍、通关奖励翻倍",
            "",
            "【元素】火 水 木 土 风 光 暗 冰 雷",
            "　用 喝药 万象轮回丹 可重选元素（开局赠送一瓶）",
        ]
        yield event.image_result(
            render_text_card("洛普西斯大陆 · 修仙指南", body)
        )

    @filter.command("我的修为", alias={"修为"})
    async def cmd_status(self, event: AstrMessageEvent):
        """查看修仙状态."""
        user_id = str(event.get_sender_id())
        if not self.store.has_player(user_id):
            yield event.plain_result("你还未开启修仙之旅，发送 `开始修仙` 开始！")
            return
        player = self.store.get_player(user_id)
        yield event.image_result(self._render_status(player))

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
        # 打坐同时回满魔力
        sect_system.bump_progress(self, user_id, "meditate")
        self.store.update_player(user_id, spirit=new_spirit, last_mediate=now,
                                 mp=self.book.max_mp(player.get("level", 1)))

        yield event.image_result(
            render_text_card(
                "打坐修炼",
                [
                    f"你静坐调息，引导 {player['element']} 元素入体",
                    f"获得灵力：+{spirit_gain}",
                    f"当前灵力：{new_spirit}",
                ],
                accent_lines=[f"获得灵力：+{spirit_gain}"],
            )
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

        # 自动消耗突破材料提升成功率
        inv = dict(player.get("inventory") or {})
        used_bt, bt_bonus = None, 0.0
        for mname, mcfg in self.eco.breakthrough_materials.items():
            if inv.get(mname, 0) > 0:
                used_bt = mname
                bt_bonus = mcfg.get("bonus_rate", 0)
                inv[mname] -= 1
                if inv[mname] <= 0:
                    del inv[mname]
                break
        rate = min(1.0, rate + bt_bonus)
        self.store.update_player(user_id, inventory=inv)

        if random.random() < rate:
            self.store.update_player(user_id, spirit=cur - need, level=level + 1,
                                     mp=self.book.max_mp(level + 1))
            # 已学技能不会消失，威力继承并提升至 1.25 倍
            boosted = self.store.boost_all_skills(user_id, self.book.upgrade_multiplier)
            yield event.image_result(
                render_text_card(
                    "🌟 突破成功",
                    [
                        f"你成功突破到 {next_info['name']}（Lv.{level + 1}）",
                        f"消耗灵力：{need}",
                        f"剩余灵力：{cur - need}",
                        f"已学技能 {boosted} 个，威力继承提升至 1.25 倍",
                        f"技能栏扩充至 {self.book.slots(level + 1)} 格",
                        (f"消耗 {used_bt}，成功率 +{bt_bonus * 100:.0f}%" if used_bt
                         else f"本次成功率 {rate * 100:.0f}%"),
                    ],
                )
            )
        else:
            lost = int(need * self.break_config["fail_penalty"])
            new_spirit = max(0, cur - lost)
            self.store.update_player(user_id, spirit=new_spirit)
            yield event.image_result(
                render_text_card(
                    "💥 突破失败",
                    [
                        f"你尝试突破到 {next_info['name']}",
                        "但灵力失控，反噬自身",
                        f"灵力倒退：{lost}",
                        f"当前灵力：{new_spirit}",
                        (f"消耗 {used_bt}，成功率 +{bt_bonus * 100:.0f}%" if used_bt
                         else f"本次成功率 {rate * 100:.0f}%"),
                        "不要气馁，继续修炼",
                    ],
                )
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
            f"你的境界：{level_info.get('name', '')}（Lv.{level}）",
            f"可接任务等级：{'、'.join(f'Lv.{lv}' for lv in allowed)}",
            "（不跨级接任务，也不能接比自己低两级及以下的任务）",
        ]
        for lv in allowed:
            pool = self.tasks.get(str(lv), [])
            samples = random.sample(pool, min(5, len(pool)))
            lines.append(f"【Lv.{lv} 任务 · 共 {len(pool)} 个】")
            for t in samples:
                lines.append(f"　· {t['name']}")
        lines.append("发送 做任务 随机接取一个任务")
        yield event.image_result(
            render_text_card("🏛 冒险家协会", lines)
        )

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

        # 已学技能随机涨一点熟练度（任务里也用得上）
        prof_lines = []
        learned = player.get("skills") or {}
        if learned:
            for sname in random.sample(list(learned), min(2, len(learned))):
                old_prof = learned[sname].get("prof", 0)
                new_prof = self.store.add_proficiency(
                    user_id, sname, random.randint(1, 4), self.book.prof_max
                )
                prof_lines.append(
                    f"　· {sname}：熟练度 {old_prof} → {new_prof}"
                )

        self.store.update_player(
            user_id, spirit=new_spirit, inventory=inventory, last_quest=now
        )

        sect_system.bump_progress(self, user_id, "quests")
        # 材料行
        mat_lines = []
        for m, c in got_materials.items():
            mat_lines.append(f"　· {m} ×{c}")

        body = [f"任务：{task['name']}（Lv.{lv}）", task["desc"], "✅ 任务完成"]
        body.append(f"获得灵力：+{spirit_gain}")
        body.append("【获得材料】")
        body.extend(mat_lines)
        if prof_lines:
            body.append("【技能熟练度】")
            body.extend(prof_lines)
        body.append(f"当前灵力：{new_spirit}")

        yield event.image_result(
            render_text_card("📜 做任务", body, accent_lines=[f"获得灵力：+{spirit_gain}"])
        )


    # ---------------- 技能 / 迷宫（逻辑在 core/handlers.py） ----------------

    async def _dispatch(self, event: AstrMessageEvent, fn, *args, need_uid=False):
        """统一：校验建号 -> 调 handlers -> 发图/文字."""
        user_id = str(event.get_sender_id())
        if not self.store.has_player(user_id):
            yield event.plain_result("你还未开启修仙之旅，发送 `开始修仙` 开始！")
            return
        player = self.store.get_player(user_id)
        call_args = (self, user_id, player, *args) if need_uid else (self, player, *args)
        img, text = fn(*call_args)
        if img:
            res = event.image_result(img)
            yield res.message(text) if text else res
        elif text:
            yield event.plain_result(text)

    @filter.command("技能列表", alias={"法术列表", "剑术列表"})
    async def cmd_skill_list(self, event: AstrMessageEvent):
        """查看本职业·本元素可学的技能."""
        async for r in self._dispatch(event, handlers.skill_list):
            yield r

    @filter.command("学习技能", alias={"学法术", "学剑术", "学习法术", "学习剑术"})
    async def cmd_skill_learn(self, event: AstrMessageEvent, raw: str = ""):
        """学习技能：学习技能 <名字>."""
        async for r in self._dispatch(event, handlers.skill_learn, raw or "", need_uid=True):
            yield r

    @filter.command("遗忘技能", alias={"忘记技能"})
    async def cmd_skill_forget(self, event: AstrMessageEvent, raw: str = ""):
        """遗忘技能，腾出技能栏."""
        user_id = str(event.get_sender_id())
        if not self.store.has_player(user_id):
            yield event.plain_result("你还未开启修仙之旅，发送 `开始修仙` 开始！")
            return
        _, text = handlers.skill_forget(self, user_id, raw or "")
        yield event.plain_result(text)

    @filter.command("我的技能", alias={"我的法术", "我的剑术"})
    async def cmd_my_skills(self, event: AstrMessageEvent):
        """查看已学技能的威力、耗蓝、熟练度."""
        async for r in self._dispatch(event, handlers.my_skills):
            yield r

    @filter.command("挑战迷宫", alias={"迷宫", "闯迷宫"})
    async def cmd_maze(self, event: AstrMessageEvent):
        """进入迷宫，从第 1 层开始."""
        async for r in self._dispatch(event, handlers.maze_fight, True, need_uid=True):
            yield r

    @filter.command("继续", alias={"下一层", "继续迷宫"})
    async def cmd_maze_next(self, event: AstrMessageEvent):
        """在迷宫中继续挑战下一层."""
        async for r in self._dispatch(event, handlers.maze_fight, False, need_uid=True):
            yield r

    @filter.command("扫荡迷宫", alias={"扫荡", "一键迷宫"})
    async def cmd_maze_sweep(self, event: AstrMessageEvent):
        """扫荡已通关的迷宫层数（3 小时冷却）."""
        uid, player = self._need_player(event)
        if not player:
            yield event.plain_result("你还未开启修仙之旅，发送 `开始修仙` 开始！")
            return
        from .core.handlers import maze_sweep
        img, text = maze_sweep(self, uid, player)
        yield self._reply(event, img, text)

    @filter.command("退出迷宫", alias={"离开迷宫"})
    async def cmd_maze_exit(self, event: AstrMessageEvent):
        """退出迷宫（进入冷却）."""
        async for r in self._dispatch(event, handlers.maze_exit, need_uid=True):
            yield r

    @filter.command("迷宫状态", alias={"迷宫信息"})
    async def cmd_maze_status(self, event: AstrMessageEvent):
        """查看迷宫进度、通关率、冷却."""
        async for r in self._dispatch(event, handlers.maze_status):
            yield r

    @filter.command("迷宫排行", alias={"迷宫榜", "迷宫排行榜"})
    async def cmd_maze_rank(self, event: AstrMessageEvent):
        """按历史最深层数排行."""
        players = [p for p in self.store.get_all_players()
                   if not p.get("_pending") and p.get("maze_best", 0) > 0]
        if not players:
            yield event.plain_result("还没有人闯过迷宫。")
            return
        players.sort(key=lambda p: (p.get("maze_best", 0), p.get("level", 1)), reverse=True)
        lines = [f"{i + 1}. {p['nickname']} · 最深第 {p['maze_best']} 层"
                 for i, p in enumerate(players[:10])]
        yield event.image_result(render_text_card("迷宫排行榜", lines))

    # ---------------- PVP / 宗门（逻辑在 core/social.py） ----------------

    def _reply(self, event, img, text):
        if img:
            res = event.image_result(img)
            return res.message(text) if text else res
        return event.plain_result(text)

    def _need_player(self, event):
        uid = str(event.get_sender_id())
        if not self.store.has_player(uid):
            return uid, None
        return uid, self.store.get_player(uid)

    @filter.command("购买材料", alias={"买材料"})
    async def cmd_buy_goods(self, event: AstrMessageEvent, raw: str = ""):
        """购买杂货铺常规材料：购买材料 <名> [数量]."""
        uid, player = self._need_player(event)
        if not player:
            yield event.plain_result("你还未开启修仙之旅，发送 `开始修仙` 开始！")
            return
        yield self._reply(event, *economy.buy_goods(self, uid, player, raw or ""))

    @filter.command("购买突破材料", alias={"买突破材料"})
    async def cmd_buy_break_mat(self, event: AstrMessageEvent, raw: str = ""):
        """购买突破材料：破境符 / 天机丹 / 九转金丹."""
        uid, player = self._need_player(event)
        if not player:
            yield event.plain_result("你还未开启修仙之旅，发送 `开始修仙` 开始！")
            return
        yield self._reply(event, *economy.buy_breakthrough_material(self, uid, player, raw or ""))

    @filter.command("转世重修", alias={"转换元素"})
    async def cmd_change_element(self, event: AstrMessageEvent):
        """万象轮回丹：转换元素."""
        uid, player = self._need_player(event)
        if not player:
            yield event.plain_result("你还未开启修仙之旅，发送 `开始修仙` 开始！")
            return
        yield self._reply(event, *economy.change_element(self, uid, player))

    @filter.command("一键出售", alias={"批量出售"})
    async def cmd_bulk_sell(self, event: AstrMessageEvent, raw: str = ""):
        """一键出售 <品级> 及以下全部材料."""
        uid, player = self._need_player(event)
        if not player:
            yield event.plain_result("你还未开启修仙之旅，发送 `开始修仙` 开始！")
            return
        yield self._reply(event, *economy.bulk_sell(self, uid, player, raw or ""))

    @filter.command("同意切磋", alias={"接受切磋", "应战"})
    async def cmd_duel_accept(self, event: AstrMessageEvent):
        """回应切磋邀请."""
        uid, player = self._need_player(event)
        if not player:
            yield event.plain_result("你还未开启修仙之旅，发送 `开始修仙` 开始！")
            return
        img, text = social.duel_accept(self, uid, player, str(event.get_group_id() or ""), True)
        yield self._reply(event, img, text)

    @filter.command("拒绝切磋", alias={"拒绝", "不应战"})
    async def cmd_duel_reject(self, event: AstrMessageEvent):
        """拒绝切磋邀请（判负）."""
        uid, player = self._need_player(event)
        if not player:
            yield event.plain_result("你还未开启修仙之旅，发送 `开始修仙` 开始！")
            return
        img, text = social.duel_accept(self, uid, player, str(event.get_group_id() or ""), False)
        yield self._reply(event, img, text)

    @filter.command("切磋", alias={"PVP", "pvp", "斗法", "比武"})
    async def cmd_pvp(self, event: AstrMessageEvent):
        """发起回合制切磋：切磋 @群友."""
        uid, player = self._need_player(event)
        if not player:
            yield event.plain_result("你还未开启修仙之旅，发送 `开始修仙` 开始！")
            return
        group_id = str(event.get_group_id() or "")
        target = ""
        for seg in event.message_obj.message or []:
            if isinstance(seg, At) and str(getattr(seg, "qq", "")) not in ("", "all"):
                if str(seg.qq) != str(event.get_self_id()):
                    target = str(seg.qq)
                    break
        in_group = False
        if group_id and target:
            in_group = target in await group_members(self.context, group_id)
        img, text = social.duel_begin(self, uid, player, group_id, target, in_group)
        yield self._reply(event, img, text)

    @filter.command("出招", alias={"用技能"})
    async def cmd_duel_skill(self, event: AstrMessageEvent, raw: str = ""):
        """切磋中出招：出招 <技能名>."""
        uid, player = self._need_player(event)
        if not player:
            yield event.plain_result("你还未开启修仙之旅，发送 `开始修仙` 开始！")
            return
        img, text = social.duel_action(self, uid, player, str(event.get_group_id() or ""), "skill", raw or "")
        yield self._reply(event, img, text)

    @filter.command("普攻", alias={"普通攻击"})
    async def cmd_duel_attack(self, event: AstrMessageEvent):
        """切磋中普攻."""
        uid, player = self._need_player(event)
        if not player:
            yield event.plain_result("你还未开启修仙之旅，发送 `开始修仙` 开始！")
            return
        img, text = social.duel_action(self, uid, player, str(event.get_group_id() or ""), "attack")
        yield self._reply(event, img, text)

    @filter.command("认输", alias={"投降"})
    async def cmd_duel_giveup(self, event: AstrMessageEvent):
        """切磋中认输."""
        uid, player = self._need_player(event)
        if not player:
            yield event.plain_result("你还未开启修仙之旅，发送 `开始修仙` 开始！")
            return
        img, text = social.duel_action(self, uid, player, str(event.get_group_id() or ""), "giveup")
        yield self._reply(event, img, text)

    @filter.command("切磋状态", alias={"战斗状态"})
    async def cmd_duel_status(self, event: AstrMessageEvent):
        """查看本群进行中的切磋."""
        img, text = social.duel_status(self, str(event.get_group_id() or ""))
        yield self._reply(event, img, text)

    @filter.command("杂货铺", alias={"伍珉贤", "杂货"})
    async def cmd_goods(self, event: AstrMessageEvent):
        """伍珉贤的杂货铺：常规材料."""
        uid, player = self._need_player(event)
        if not player:
            yield event.plain_result("你还未开启修仙之旅，发送 `开始修仙` 开始！")
            return
        yield self._reply(event, *economy.general_store(self, player))

    @filter.command("购买杂货", alias={"买杂货"})
    async def cmd_buy_goods(self, event: AstrMessageEvent, raw: str = ""):
        """购买杂货 <名字> [数量]."""
        uid, player = self._need_player(event)
        if not player:
            yield event.plain_result("你还未开启修仙之旅，发送 `开始修仙` 开始！")
            return
        yield self._reply(event, *economy.buy_goods(self, uid, player, raw or ""))

    @filter.command("主线", alias={"剧情", "主线剧情"})
    async def cmd_story(self, event: AstrMessageEvent):
        """查看当前主线章节与支线."""
        uid, player = self._need_player(event)
        if not player:
            yield event.plain_result("你还未开启修仙之旅，发送 `开始修仙` 开始！")
            return
        yield self._reply(event, *story.story_view(self, player))

    @filter.command("做支线", alias={"推进主线"})
    async def cmd_story_quest(self, event: AstrMessageEvent, raw: str = ""):
        """做支线 <支线名>."""
        uid, player = self._need_player(event)
        if not player:
            yield event.plain_result("你还未开启修仙之旅，发送 `开始修仙` 开始！")
            return
        sect_system.bump_progress(self, uid, "story_quests")
        yield self._reply(event, *story.do_side_quest(self, uid, player, raw or ""))

    @filter.command("未完成支线", alias={"支线列表", "任务列表", "支线一览", "支线未完", "待办支线"})
    async def cmd_story_pending(self, event: AstrMessageEvent, raw: str = ""):
        """未完成支线 [章号/关键字/全部]：按章节分组查看没做完的支线."""
        uid, player = self._need_player(event)
        if not player:
            yield event.plain_result("你还未开启修仙之旅，发送 `开始修仙` 开始！")
            return
        yield self._reply(event, *story.story_pending(self, player, (raw or "").strip()))


    @filter.command("切磋榜", alias={"PVP榜", "pvp榜", "斗法榜", "段位榜"})
    async def cmd_pvp_rank(self, event: AstrMessageEvent, raw: str = ""):
        """切磋榜（本群）/ 切磋榜 全服."""
        want_global = "全服" in (raw or "")
        members: set[str] = set()
        if not want_global:
            gid = str(event.get_group_id() or "")
            if not gid:
                yield event.plain_result("私聊里发 `切磋榜 全服` 看全服榜。")
                return
            members = await group_members(self.context, gid)
        yield self._reply(event, *social.pvp_rank(self, members, global_rank=want_global))

    @filter.command("创建宗门", alias={"开宗立派"})
    async def cmd_sect_create(self, event: AstrMessageEvent, raw: str = ""):
        """创建宗门（全服唯一名）."""
        uid, player = self._need_player(event)
        if not player:
            yield event.plain_result("你还未开启修仙之旅，发送 `开始修仙` 开始！")
            return
        yield self._reply(event, *social.sect_create(self, uid, raw or ""))

    @filter.command("加入宗门", alias={"入宗"})
    async def cmd_sect_join(self, event: AstrMessageEvent, raw: str = ""):
        """加入宗门（所有群通用，一人只能入一个）."""
        uid, player = self._need_player(event)
        if not player:
            yield event.plain_result("你还未开启修仙之旅，发送 `开始修仙` 开始！")
            return
        yield self._reply(event, *social.sect_join(self, uid, raw or ""))

    def sect_bump(self, uid: str, event_type: str, amount: int = 1):
        """供 core 模块回调：记录宗门任务进度（不打扰玩家）."""
        try:
            sect_system.bump_progress(self, uid, event_type, amount)
        except Exception:
            pass

    @filter.command("宗门任务", alias={"宗门日常"})
    async def cmd_sect_quests(self, event: AstrMessageEvent):
        """查看本宗门的加成与今日宗门任务."""
        uid, player = self._need_player(event)
        if not player:
            yield event.plain_result("你还未开启修仙之旅，发送 `开始修仙` 开始！")
            return
        yield self._reply(event, *sect_system.sect_quest_view(self, uid, player))

    @filter.command("完成宗门任务", alias={"领宗门任务"})
    async def cmd_sect_quest_done(self, event: AstrMessageEvent, raw: str = ""):
        """完成宗门任务 <名字>."""
        uid, player = self._need_player(event)
        if not player:
            yield event.plain_result("你还未开启修仙之旅，发送 `开始修仙` 开始！")
            return
        yield self._reply(event, *sect_system.finish_sect_quest(self, uid, player, raw or ""))

    @filter.command("退出宗门", alias={"退宗", "叛出宗门"})
    async def cmd_sect_leave(self, event: AstrMessageEvent):
        """退出宗门，1 天内不能加入其他宗门."""
        uid = str(event.get_sender_id())
        yield self._reply(event, *social.sect_leave(self, uid))

    @filter.command("我的宗门", alias={"宗门信息", "宗门"})
    async def cmd_sect_info(self, event: AstrMessageEvent, raw: str = ""):
        """查看自己（或指定）宗门的信息."""
        uid = str(event.get_sender_id())
        yield self._reply(event, *social.sect_info(self, uid, raw or ""))

    @filter.command("宗门列表", alias={"宗门榜", "宗门排行"})
    async def cmd_sect_list(self, event: AstrMessageEvent):
        """全服宗门排行."""
        yield self._reply(event, *social.sect_list(self))

    # ---------------- 商店 / NPC / 装备（逻辑在 core/economy.py） ----------------

    @filter.command("商店", alias={"出售材料", "卖材料", "辰"})
    async def cmd_shop(self, event: AstrMessageEvent, raw: str = ""):
        """出售 <材料名> [数量] 换辰；不带参数列出可卖材料."""
        uid, player = self._need_player(event)
        if not player:
            yield event.plain_result("你还未开启修仙之旅，发送 `开始修仙` 开始！")
            return
        yield self._reply(event, *economy.sell(self, uid, player, raw or ""))

    @filter.command("药剂铺", alias={"米灵", "买药", "药水"})
    async def cmd_potions(self, event: AstrMessageEvent):
        """米灵的药剂铺：查看药水."""
        uid, player = self._need_player(event)
        if not player:
            yield event.plain_result("你还未开启修仙之旅，发送 `开始修仙` 开始！")
            return
        yield self._reply(event, *economy.shop_list(self, player))

    @filter.command("购买", alias={"买"})
    async def cmd_buy(self, event: AstrMessageEvent, raw: str = ""):
        """购买 <药水名>."""
        uid, player = self._need_player(event)
        if not player:
            yield event.plain_result("你还未开启修仙之旅，发送 `开始修仙` 开始！")
            return
        yield self._reply(event, *economy.buy_potion(self, uid, player, raw or ""))

    @filter.command("材料", alias={"材料背包", "背包"})
    async def cmd_material_bag(self, event: AstrMessageEvent, raw: str = ""):
        """材料背包：按灵材/丹材/器材/奇物分类查看."""
        uid, player = self._need_player(event)
        if not player:
            yield event.plain_result("你还未开启修仙之旅，发送 `开始修仙` 开始！")
            return
        from .core.economy import material_bag
        yield self._reply(event, *material_bag(self, player, raw or ""))

    @filter.command("喝药", alias={"使用药水", "切磋喝药"})
    async def cmd_drink(self, event: AstrMessageEvent, raw: str = ""):
        """喝药 <药水名>；切磋中喝药消耗一回合."""
        uid, player = self._need_player(event)
        if not player:
            yield event.plain_result("你还未开启修仙之旅，发送 `开始修仙` 开始！")
            return
        gid = str(event.get_group_id() or "")
        duel = social.DUELS.get(gid) if gid else None
        if duel and not duel.finished and duel.is_player(uid):
            img, text = social.duel_action(self, uid, player, gid, "potion", raw or "")
            yield self._reply(event, img, text)
            return
        yield self._reply(event, *economy.use_potion(self, uid, player, raw or ""))

    @filter.command("换装备", alias={"穿装备", "穿戴"})
    async def cmd_swap_equip(self, event: AstrMessageEvent, raw: str = ""):
        """换上背包里已有的装备."""
        uid, player = self._need_player(event)
        if not player:
            yield event.plain_result("你还未开启修仙之旅，发送 `开始修仙` 开始！")
            return
        yield self._reply(event, *economy.swap_equipment(self, uid, player, raw or ""))

    @filter.command("装备背包", alias={"我的装备", "装备列表", "装备栏"})
    async def cmd_equip_bag(self, event: AstrMessageEvent):
        """查看身上、装备栏和背包里已有的装备."""
        uid, player = self._need_player(event)
        if not player:
            yield event.plain_result("你还未开启修仙之旅，发送 `开始修仙` 开始！")
            return
        yield self._reply(event, *economy.equip_bag(self, player))

    @filter.command("查看装备材料", alias={"装备材料", "套装材料"})
    async def cmd_view_set_materials(self, event: AstrMessageEvent, raw: str = ""):
        """查看套装每件装备所需的材料."""
        uid, player = self._need_player(event)
        if not player:
            yield event.plain_result("你还未开启修仙之旅，发送 `开始修仙` 开始！")
            return
        yield self._reply(event, *economy.view_set_materials(self, player, raw or ""))

    @filter.command("吃灵材", alias={"服用灵材", "吃材料"})
    async def cmd_eat_material(self, event: AstrMessageEvent, raw: str = ""):
        """吃灵材（使用材料 的别名，更直观）."""
        async for r in self.cmd_use_material(event, raw):
            yield r

    @filter.command("铁匠铺", alias={"诺瓦德", "锻造"})
    async def cmd_forge(self, event: AstrMessageEvent):
        """诺瓦德的铁匠铺：可制造的套装."""
        uid, player = self._need_player(event)
        if not player:
            yield event.plain_result("你还未开启修仙之旅，发送 `开始修仙` 开始！")
            return
        yield self._reply(event, *economy.forge_list(self, player))

    @filter.command("制造装备", alias={"打造", "锻造装备"})
    async def cmd_craft(self, event: AstrMessageEvent, raw: str = ""):
        """制造装备 <装备名>，需要时间."""
        uid, player = self._need_player(event)
        if not player:
            yield event.plain_result("你还未开启修仙之旅，发送 `开始修仙` 开始！")
            return
        yield self._reply(event, *economy.craft_equip(self, uid, player, raw or ""))

    @filter.command("锻造进度", alias={"领取装备"})
    async def cmd_craft_progress(self, event: AstrMessageEvent):
        """查看制造进度并领取已完成装备."""
        uid, player = self._need_player(event)
        if not player:
            yield event.plain_result("你还未开启修仙之旅，发送 `开始修仙` 开始！")
            return
        yield self._reply(event, *economy.craft_progress(self, uid, player))

    @filter.command("强化装备", alias={"强化"})
    async def cmd_enhance(self, event: AstrMessageEvent, raw: str = ""):
        """强化装备 头/身/裤/鞋."""
        uid, player = self._need_player(event)
        if not player:
            yield event.plain_result("你还未开启修仙之旅，发送 `开始修仙` 开始！")
            return
        sect_system.bump_progress(self, uid, "enhance")
        yield self._reply(event, *economy.enhance(self, uid, player, raw or ""))

    @filter.command("个人面板", alias={"面板", "属性", "我的装备"})
    async def cmd_panel(self, event: AstrMessageEvent):
        """个人面板：装备属性、护甲、减伤、套装效果."""
        uid, player = self._need_player(event)
        if not player:
            yield event.plain_result("你还未开启修仙之旅，发送 `开始修仙` 开始！")
            return
        yield self._reply(event, *economy.my_panel(self, player))

    @filter.command("珍宝阁", alias={"旭无极", "珍宝"})
    async def cmd_pavilion(self, event: AstrMessageEvent):
        """旭无极的珍宝阁：高级材料/突破/强化道具."""
        uid, player = self._need_player(event)
        if not player:
            yield event.plain_result("你还未开启修仙之旅，发送 `开始修仙` 开始！")
            return
        yield self._reply(event, *economy.xuji_pavilion(self, player))

    @filter.command("购买", alias={"买"})
    async def cmd_pavilion_buy(self, event: AstrMessageEvent, raw: str = ""):
        """珍宝阁购买：购买 <物品名> [数量]."""
        uid, player = self._need_player(event)
        if not player:
            yield event.plain_result("你还未开启修仙之旅，发送 `开始修仙` 开始！")
            return
        yield self._reply(event, *economy.buy_pavilion_item(self, uid, player, raw or ""))

    @filter.command("商城", alias={"万宝商城", "总店"})
    async def cmd_mall(self, event: AstrMessageEvent):
        """商城总览：材料 / 药水 / 强化材料 / 装备."""
        uid, player = self._need_player(event)
        if not player:
            yield event.plain_result("你还未开启修仙之旅，发送 `开始修仙` 开始！")
            return
        yield self._reply(event, *economy.mall(self, player))

    @filter.command("购买强化材料", alias={"买强化材料"})
    async def cmd_buy_enh_mat(self, event: AstrMessageEvent, raw: str = ""):
        """购买强化材料 <名字> [数量]."""
        uid, player = self._need_player(event)
        if not player:
            yield event.plain_result("你还未开启修仙之旅，发送 `开始修仙` 开始！")
            return
        yield self._reply(event, *economy.buy_enhance_material(self, uid, player, raw or ""))

    @filter.command("购买装备", alias={"买装备"})
    async def cmd_buy_equip(self, event: AstrMessageEvent, raw: str = ""):
        """购买装备 <装备名>，直接到手（比自制贵）."""
        uid, player = self._need_player(event)
        if not player:
            yield event.plain_result("你还未开启修仙之旅，发送 `开始修仙` 开始！")
            return
        yield self._reply(event, *economy.buy_equipment(self, uid, player, raw or ""))

    @filter.command("锻炼", alias={"体修", "淬体", "练体"})
    async def cmd_body_train(self, event: AstrMessageEvent):
        """锻炼肉体，累积经验自动升级，提升攻击 / 气血 / 防御."""
        uid, player = self._need_player(event)
        if not player:
            yield event.plain_result("你还未开启修仙之旅，发送 `开始修仙` 开始！")
            return
        sect_system.bump_progress(self, uid, "train")
        yield self._reply(event, *economy.body_train(self, uid, player))

    @filter.command("签到", alias={"每日签到"})
    async def cmd_signin(self, event: AstrMessageEvent):
        """每日签到：连续签到叠加奖励，里程碑送材料."""
        uid, player = self._need_player(event)
        if not player:
            yield event.plain_result("你还未开启修仙之旅，发送 `开始修仙` 开始！")
            return
        yield self._reply(event, *daily.signin(self, uid, player))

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
        lines = []
        for i, p in enumerate(players[:10]):
            medal = medals[i] if i < 3 else f"{i + 1}."
            info = self._get_level_info(p["char_class"], p.get("level", 1)) or {}
            lines.append(
                f"{medal} {p['nickname']} · {info.get('name', '')} · 灵力 {p.get('spirit', 0)}"
            )
        yield event.image_result(
            render_text_card("🏆 修仙排行榜", lines)
        )

    # ---------------- 材料使用 ----------------

    @filter.command("使用材料", alias={"使用", "服用"})
    async def cmd_use_material(self, event: AstrMessageEvent, raw: str = ""):
        """使用背包里的材料，获得灵力或副作用."""
        user_id = str(event.get_sender_id())
        if not self.store.has_player(user_id):
            yield event.plain_result("你还未开启修仙之旅，发送 `开始修仙` 开始！")
            return

        material_name = (raw or "").strip()
        if not material_name:
            # 列出背包可用的材料
            player = self.store.get_player(user_id)
            inv = player.get("inventory") or {}
            if not inv:
                yield event.plain_result("背包是空的，先去做任务获取材料吧。")
                return
            lines = ["【可用材料】"]
            for name, count in list(inv.items())[:15]:
                info = self.materials.get(name, {})
                lines.append(f"　· {name} ×{count}（{info.get('rarity', '')} · +{info.get('effect_value', 0)} 灵力）")
            lines.append("发送 使用材料 <材料名> 使用")
            yield event.image_result(render_text_card("🎒 我的背包", lines))
            return

        # 检查材料是否存在
        mat_info = self.materials.get(material_name)
        if not mat_info:
            yield event.plain_result(f"没有这种材料：{material_name}")
            return

        player = self.store.get_player(user_id)
        inv = player.get("inventory") or {}
        if inv.get(material_name, 0) <= 0:
            yield event.plain_result(f"你背包里没有 {material_name}。")
            return

        # 检查使用次数限制
        usage = self.store.get_material_usage(user_id, material_name)
        max_uses = mat_info.get("max_daily_uses", 5)
        if usage["count"] >= max_uses:
            yield event.plain_result(
                f"{material_name} 今日已使用 {max_uses} 次，再多身体会吃不消。"
            )
            return

        # 检查冷却时间
        now = time.time()
        last_use = usage.get("last_use", 0)
        cooldown_s = mat_info.get("cooldown_minutes", 30) * 60
        if last_use and now - last_use < cooldown_s:
            left = int(cooldown_s - (now - last_use))
            yield event.plain_result(
                f"{material_name} 冷却中，还需 {left // 60} 分 {left % 60} 秒。"
            )
            return

        # 判断是否过量副作用（使用次数达到上限时，有 30% 概率副作用）
        side_effect = None
        penalty = 0
        if usage["count"] >= max_uses * 0.6 and random.random() < 0.3:
            side_effect = mat_info.get("overdose_side_effect", "")
            penalty = mat_info.get("overdose_penalty", 0)

        if side_effect:
            # 副作用
            cur = player.get("spirit", 0)
            new_spirit = max(0, cur - penalty)
            self.store.update_player(user_id, spirit=new_spirit)
            # use_material_record 内部已扣库存并记录用量
            self.store.use_material_record(user_id, material_name)

            yield event.image_result(
                render_text_card(
                    f"⚠️ 服用 {material_name} · 副作用",
                    [
                        "过量服用引发副作用：",
                        side_effect,
                        f"灵力变化：-{penalty}",
                        f"当前灵力：{new_spirit}",
                    ],
                    accent_lines=[f"灵力变化：-{penalty}"],
                )
            )
        else:
            # 正常使用
            gain = mat_info.get("effect_value", 20)
            cur = player.get("spirit", 0)
            new_spirit = cur + gain
            self.store.update_player(user_id, spirit=new_spirit)
            # use_material_record 内部已扣库存并记录用量
            self.store.use_material_record(user_id, material_name)

            yield event.image_result(
                render_text_card(
                    f"✨ 服用 {material_name}",
                    [
                        f"种类：{mat_info.get('rarity', '')} · {mat_info.get('category', '')}",
                        f"作用：吸收灵力 {gain} 点",
                        f"今日已用：{usage['count'] + 1}/{max_uses} 次",
                        f"当前灵力：{new_spirit}",
                    ],
                    accent_lines=[f"作用：吸收灵力 {gain} 点"],
                )
            )