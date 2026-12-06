"""宗门存储：全服通用（不分群），宗门名全局唯一.

玩家所属宗门只记在这里（members 列表），玩家数据里只放退宗冷却时间。
"""

from __future__ import annotations

from astrbot.api import logger

import json
import time
from pathlib import Path

# 退出宗门后再加入的冷却：1 天
LEAVE_COOLDOWN = 86400
NAME_MAX_LEN = 12


class SectStore:
    def __init__(self, path: Path):
        self.path = Path(path)
        self.path.parent.mkdir(parents=True, exist_ok=True)
        # {宗门名: {"name", "leader", "members": [uid], "created_at", "desc"}}
        self._sects: dict[str, dict] = {}
        # {uid: 退宗时间戳}
        self._left_at: dict[str, float] = {}
        self._load()

    def _load(self):
        try:
            if self.path.exists():
                d = json.loads(self.path.read_text(encoding="utf-8"))
                self._sects = d.get("sects", {})
                self._left_at = d.get("left_at", {})
        except Exception as e:
            logger.warning(f"[immortal] 宗门数据加载失败: {e}")

    def _save(self):
        try:
            self.path.write_text(
                json.dumps({"sects": self._sects, "left_at": self._left_at},
                           ensure_ascii=False, indent=2),
                encoding="utf-8",
            )
        except Exception as e:
            logger.warning(f"[immortal] 宗门数据保存失败: {e}")

    # ---------- 查询 ----------

    def sect_of(self, uid: str) -> dict | None:
        for s in self._sects.values():
            if uid in s["members"]:
                return s
        return None

    def get(self, name: str) -> dict | None:
        return self._sects.get(name)

    def all(self) -> list[dict]:
        return list(self._sects.values())

    def join_cooldown_left(self, uid: str) -> float:
        return max(0.0, self._left_at.get(uid, 0) + LEAVE_COOLDOWN - time.time())

    # ---------- 变更（调用方先做校验） ----------

    def create(self, name: str, leader: str, desc: str = "", buff: str = "") -> dict:
        s = {"name": name, "leader": leader, "members": [leader],
             "created_at": time.time(), "desc": desc, "buff": buff}
        self._sects[name] = s
        self._save()
        return s

    def join(self, name: str, uid: str):
        self._sects[name]["members"].append(uid)
        self._left_at.pop(uid, None)
        self._save()

    def leave(self, uid: str) -> tuple[dict | None, str]:
        """退出宗门。宗主退出：有人就把宗主传给最早入门的人，没人就解散.

        返回 (原宗门, 说明)。
        """
        s = self.sect_of(uid)
        if not s:
            return None, ""
        s["members"].remove(uid)
        note = ""
        if s["leader"] == uid:
            if s["members"]:
                s["leader"] = s["members"][0]
                note = "transfer"
            else:
                del self._sects[s["name"]]
                note = "disband"
        self._left_at[uid] = time.time()
        self._save()
        return s, note
