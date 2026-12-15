"""修仙数据存储：玩家状态持久化."""

from __future__ import annotations

from astrbot.api import logger

import json
import time
from pathlib import Path


class PlayerStore:
    """玩家状态存储，JSON 持久化."""

    def __init__(self, path: Path):
        self.path = Path(path)
        self.path.parent.mkdir(parents=True, exist_ok=True)
        self._data: dict = {}
        self._load()

    def _load(self):
        try:
            if self.path.exists():
                self._data = json.loads(self.path.read_text(encoding="utf-8"))
        except Exception as e:
            logger.warning(f"[immortal] 加载失败: {e}")
            self._data = {}

    def _save(self):
        try:
            self.path.write_text(
                json.dumps(self._data, ensure_ascii=False, indent=2), encoding="utf-8"
            )
        except Exception as e:
            logger.warning(f"[immortal] 保存失败: {e}")

    def get_player(self, user_id: str) -> dict | None:
        """获取玩家状态."""
        return self._data.get(user_id)

    def create_player(self, user_id: str, nickname: str, death_reason_idx: int,
                      element: str, char_class: str) -> dict:
        """创建新玩家."""
        player = {
            "user_id": user_id,
            "nickname": nickname,
            "death_reason_idx": death_reason_idx,
            "element": element,
            "char_class": char_class,
            "level": 1,
            "spirit": 0,
            "mana": 100,
            "mana_max": 100,
            "mana_last_regen": time.time(),
            "spells": {},
            "maze_last_run": 0,
            "created_at": time.time(),
            "last_mediate": 0,
            "last_explore": 0,
            "inventory": {},
            "equipped": {},
            "equip_bag": [],
        }
        self._data[user_id] = player
        self._save()
        return player

    def set_pending(self, user_id: str, death_reason_idx: int, element: str):
        """存储待选职业的临时数据."""
        self._data[user_id] = {
            "_pending": True,
            "_pending_death_reason": death_reason_idx,
            "_pending_element": element,
        }
        self._save()

    def get_pending(self, user_id: str) -> dict | None:
        """获取待创建的临时数据."""
        data = self._data.get(user_id)
        if data and data.get("_pending"):
            return data
        return None

    def has_player(self, user_id: str) -> bool:
        """检查是否已创建角色（非 pending 状态）."""
        data = self._data.get(user_id)
        return bool(data and not data.get("_pending"))

    def update_player(self, user_id: str, **kwargs):
        """更新玩家字段."""
        if user_id in self._data:
            self._data[user_id].update(kwargs)
            self._save()

    def add_material(self, user_id: str, material: str, count: int):
        """增加材料到背包."""
        if user_id in self._data:
            inv = self._data[user_id].get("inventory") or {}
            inv[material] = inv.get(material, 0) + count
            self._data[user_id]["inventory"] = inv
            self._save()

    def use_material_record(self, user_id: str, material: str) -> dict:
        """扣减材料库存，更新使用记录."""
        if user_id not in self._data:
            return {}
        inv = self._data[user_id].get("inventory") or {}
        if inv.get(material, 0) <= 0:
            return {}
        inv[material] -= 1
        if inv[material] == 0:
            del inv[material]

        usage = self._data[user_id].get("material_usage") or {}
        today = time.strftime("%Y-%m-%d")
        entry = usage.get(material, {})
        if entry.get("date") != today:
            entry = {"date": today, "count": 0, "last_use": 0}
        entry["count"] += 1
        entry["last_use"] = time.time()
        usage[material] = entry
        self._data[user_id]["material_usage"] = usage
        self._save()
        return entry

    def get_material_usage(self, user_id: str, material: str) -> dict:
        """获取材料今日使用记录."""
        if user_id not in self._data:
            return {"date": "", "count": 0, "last_use": 0}
        usage = self._data[user_id].get("material_usage") or {}
        entry = usage.get(material, {})
        today = time.strftime("%Y-%m-%d")
        if entry.get("date") != today:
            return {"date": today, "count": 0, "last_use": 0}
        return entry

    def get_all_players(self) -> list[dict]:
        """获取所有玩家，按经验降序."""
        return sorted(self._data.values(), key=lambda p: p.get("exp", 0), reverse=True)

    # ---------------- 技能 ----------------

    def learn_skill(self, user_id: str, skill_name: str) -> None:
        """学习技能：倍率 1.0（之后每次突破 ×1.25），熟练度 0."""
        p = self._data[user_id]
        skills = p.setdefault("skills", {})
        skills[skill_name] = {"mult": 1.0, "prof": 0}
        self._save()

    def forget_skill(self, user_id: str, skill_name: str) -> bool:
        p = self._data.get(user_id) or {}
        skills = p.get("skills") or {}
        if skill_name not in skills:
            return False
        del skills[skill_name]
        self._save()
        return True

    def boost_all_skills(self, user_id: str, factor: float) -> int:
        """突破后已学技能威力继承并乘以 factor，返回影响的技能数."""
        skills = (self._data.get(user_id) or {}).get("skills") or {}
        for s in skills.values():
            s["mult"] = round(s.get("mult", 1.0) * factor, 6)
        self._save()
        return len(skills)

    def add_proficiency(self, user_id: str, skill_name: str, amount: int, cap: int) -> int:
        skills = (self._data.get(user_id) or {}).get("skills") or {}
        if skill_name not in skills:
            return 0
        s = skills[skill_name]
        s["prof"] = min(cap, s.get("prof", 0) + amount)
        self._save()
        return s["prof"]