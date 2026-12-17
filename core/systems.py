"""技能与迷宫的纯逻辑：不碰消息收发，方便单独测试."""

from __future__ import annotations

import json
import random
from pathlib import Path

_CORE = Path(__file__).resolve().parent


class SkillBook:
    """技能表：按职业、元素、等级索引."""

    def __init__(self):
        data = json.loads((_CORE / "skills.json").read_text(encoding="utf-8"))
        self.slots_per_level = data["slots_per_level"]
        self.upgrade_multiplier = data["upgrade_multiplier"]
        self.prof_max = data["proficiency_max"]
        self.prof_bonus = data["proficiency_bonus"]
        self.max_mp_table = data["max_mp"]
        # 名字 -> 技能定义（含所属职业）
        self.by_name: dict[str, dict] = {}
        self.by_class: dict[str, list[dict]] = {}
        self.universal: list[dict] = []   # 通用技能：不分职业、不分属性，谁都能学
        for cls, arr in data["skills"].items():
            self.by_class[cls] = arr
            for s in arr:
                rec = {**s, "class": cls}
                self.by_name[s["name"]] = rec
                if s.get("universal") or cls == "通用":
                    rec["universal"] = True
                    self.universal.append(rec)

    def slots(self, level: int) -> int:
        """可学技能上限：等级 × 3."""
        return level * self.slots_per_level

    def max_mp(self, level: int) -> int:
        return self.max_mp_table[min(max(level, 1), 9) - 1]

    def list_for(self, char_class: str, element: str, level: int) -> list[dict]:
        """某职业 + 元素、学习等级 <= level 的技能，外加通用技能."""
        return [
            s for s in self.by_class.get(char_class, [])
            if s["element"] == element and s["learn_level"] <= level
        ] + [s for s in self.universal if s["learn_level"] <= level]

    def effective_power(self, skill_name: str, owned: dict) -> int:
        """实际威力 = 基础威力 × 突破继承倍率 × (1 + 熟练度加成)."""
        base = self.by_name[skill_name]["power"]
        mult = owned.get("mult", 1.0)
        prof = owned.get("prof", 0)
        bonus = 1 + self.prof_bonus * (prof / self.prof_max)
        return int(base * mult * bonus)


class Maze:
    """迷宫配置与通关判定."""

    def __init__(self):
        data = json.loads((_CORE / "maze.json").read_text(encoding="utf-8"))
        self.safe_floor = {int(k): v for k, v in data["safe_floor"].items()}
        self.decay = data["decay_per_floor"]
        self.min_rate = data["min_rate"]
        self.last_rate = data["last_floor_rate"]
        self.cooldown_s = data["cooldown_minutes"] * 60
        self.sweep_cooldown_s = data.get("sweep_cooldown_minutes", 180) * 60
        self.prof_gain = data["proficiency_gain"]
        self.floors = data["floors"]
        self.max_floor = len(self.floors)
        # 隐藏掉落：深层小概率额外产出稀有任务物品（诸天之印）
        hd = data.get("hidden_drop") or {}
        self.hidden = {
            "item": hd.get("item", "诸天之印"),
            "floor": int(hd.get("floor", 70)),
            "rate": float(hd.get("rate", 8)),
            "rate_per_floor": float(hd.get("rate_per_floor", 0.3)),
        }
        self.level10_boost = data.get("level10_boost", 2.0)
        self.level10_reward_boost = data.get("level10_reward_boost", 2.0)
        battle = data.get("battle", {})
        self.rounds = battle.get("rounds", 5)
        self.normal_attack = battle.get("normal_attack_per_level", 5)

    def floor(self, n: int) -> dict:
        return self.floors[n - 1]

    def win_rate_pct(self, level: int, floor: int, boost: float = 1.0) -> int:
        """通关率（整数百分比）。boost 为满级加成（10 级翻倍），最终上限 100%."""
        if floor >= self.max_floor:
            return min(100, int(round(self.last_rate * 100 * boost)))
        safe = self.safe_floor.get(level, 1)
        if floor <= safe:
            return 100
        pct = 100 - int(round(self.decay * 100)) * (floor - safe)
        pct = max(int(round(self.min_rate * 100)), pct)
        # 满级加成：概率翻倍，上限 100%
        return min(100, int(round(pct * boost)))

    def roll_materials(self, floor: int, materials: dict,
                       hidden_scale: float = 1.0) -> dict[str, int]:
        """按该层稀有度池随机掉落材料，深层追加隐藏掉落."""
        cfg = self.floor(floor)
        pool = [n for n, m in materials.items() if m.get("rarity") in cfg["rarity"]]
        lo, hi = cfg["material_kinds"]
        kinds = random.sample(pool, min(len(pool), random.randint(lo, hi))) if pool else []
        # 越深掉得越多
        top = 2 + floor // 25
        drops = {k: random.randint(1, top) for k in kinds}
        # 70 层起隐藏掉落；扫荡时按 0.3 倍概率，避免一次扫荡必出
        h = self.hidden
        if floor >= h["floor"] and h["item"] in materials and hidden_scale > 0:
            rate = h["rate"] + (floor - h["floor"]) * h["rate_per_floor"]
            if random.randint(1, 100) <= rate * hidden_scale:
                drops[h["item"]] = drops.get(h["item"], 0) + 1
        return drops


def battle_damage(book: SkillBook, maze: Maze, player: dict, mp: int,
                  stats: dict | None = None) -> tuple[int, int, list[str]]:
    """模拟一层战斗：最多打 maze.rounds 回合，每回合用蓝够的最强技能，蓝不够就普攻.

    stats 传入装备汇总属性时：攻击力加伤、减蓝耗生效、临时增益也算上。
    返回 (总伤害, 剩余魔力, 用过的技能名)。
    """
    level = player.get("level", 1)
    owned = player.get("skills") or {}
    stats = stats or {}
    atk = stats.get("attack", 0) + stats.get("magic", 0)
    mp_reduce = stats.get("mp_reduce", 0)
    buffs = player.get("buffs") or {}
    atk_mult = (1 + (buffs.get("temp_atk") or 0)) * (1 + stats.get("elem_all", 0))

    ranked = sorted(
        ((name, book.effective_power(name, o), max(1, int(book.by_name[name]["mp_cost"] * (1 - mp_reduce))))
         for name, o in owned.items() if name in book.by_name),
        key=lambda x: x[1], reverse=True,
    )
    total, used = 0, []
    for _ in range(maze.rounds):
        pick = next((r for r in ranked if r[2] <= mp), None)
        if pick:
            total += pick[1] + atk
            mp -= pick[2]
            if pick[0] not in used:
                used.append(pick[0])
        else:
            total += level * maze.normal_attack + atk
    return int(total * atk_mult), mp, used


def battle_rounds(book: SkillBook, maze: Maze, player: dict, mp: int,
                  hp: int, stats: dict | None = None) -> tuple[int, int, list[str], int]:
    """逐回合模拟，怪物血量扣到 0 就停（不再溢出计算）。

    返回 (实际造成伤害, 剩余魔力, 用过的技能, 用了几个回合)。
    """
    level = player.get("level", 1)
    owned = player.get("skills") or {}
    stats = stats or {}
    atk = stats.get("attack", 0) + stats.get("magic", 0)
    mp_reduce = stats.get("mp_reduce", 0)
    buffs = player.get("buffs") or {}
    atk_mult = (1 + (buffs.get("temp_atk") or 0)) * (1 + stats.get("elem_all", 0))

    ranked = sorted(
        ((name, book.effective_power(name, o),
          max(1, int(book.by_name[name]["mp_cost"] * (1 - mp_reduce))))
         for name, o in owned.items() if name in book.by_name),
        key=lambda x: x[1], reverse=True,
    )

    total, used, remain_hp = 0, [], hp
    rounds_used = 0
    for _ in range(maze.rounds):
        rounds_used += 1
        pick = next((r for r in ranked if r[2] <= mp), None)
        if pick:
            dmg = int((pick[1] + atk) * atk_mult)
            mp -= pick[2]
            if pick[0] not in used:
                used.append(pick[0])
        else:
            dmg = int((level * maze.normal_attack + atk) * atk_mult)
        # 只结算到怪物血量归零为止
        applied = min(dmg, remain_hp)
        total += applied
        remain_hp -= applied
        if remain_hp <= 0:
            break
    return total, mp, used, rounds_used


def incoming_reduced(stats: dict, raw: int) -> int:
    """受到的伤害：先按护甲值直接抵（1 护甲抵 1 伤害），再按减伤百分比."""
    armor = stats.get("armor", 0) + (stats.get("temp_armor") or 0)
    dmg = max(0, raw - armor)
    return int(dmg * (1 - stats.get("dmg_reduce", 0)))


def win_rate_by_power(base_pct: int, damage: int, hp: int) -> int:
    """在原通关率基础上按实力修正：伤害够怪物血量才是满额通关率，不够按比例打折."""
    if hp <= 0:
        return base_pct
    ratio = damage / hp
    if ratio >= 1:
        return base_pct
    return max(1, int(base_pct * ratio))
