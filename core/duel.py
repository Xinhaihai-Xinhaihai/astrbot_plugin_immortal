"""切磋回合制战斗：双方轮流出手，30 秒未出手自动跳过.

一场战斗保存在内存里（同群内共享），不落库；进程重启后正在打的场次直接作废。
"""

from __future__ import annotations

import time

TURN_TIMEOUT = 60          # 每回合等待时长（秒）
ACCEPT_TIMEOUT = 90       # 切磋邀请等待时长（秒）
MAX_ROUNDS = 10            # 最多 10 回合，打不完按剩余血量判
MAX_ROUNDS = 10            # 最多 10 回合，打不完按剩余血量判
DEFAULT_ACTION = "普攻"


class Duel:
    """一场切磋：a vs b."""

    def __init__(self, group_id: str, a_id: str, a_name: str, a_hp: int,
                 b_id: str, b_name: str, b_hp: int):
        self.group_id = group_id
        self.a_id, self.b_id = a_id, b_id
        self.a_name, self.b_name = a_name, b_name
        self.hp = {a_id: a_hp, b_id: b_hp}
        self.max_hp = {a_id: a_hp, b_id: b_hp}
        self.turn_of = a_id              # 该谁出手
        self.turn_start = time.time()
        self.round = 1
        self.log: list[str] = []
        self.finished = False
        self.winner: str | None = None
        self.timeout_count = {a_id: 0, b_id: 0}
        self.skill_cooldowns: dict[str, dict[str, float]] = {}   # 玩家 -> 技能 -> 冷却结束时间戳

    # ---------- 查询 ----------

    def other(self, uid: str) -> str:
        return self.b_id if uid == self.a_id else self.a_id

    def name_of(self, uid: str) -> str:
        return self.a_name if uid == self.a_id else self.b_name

    def timeout_left(self) -> int:
        return max(0, int(TURN_TIMEOUT - (time.time() - self.turn_start)))

    def is_player(self, uid: str) -> bool:
        return uid in (self.a_id, self.b_id)

    # ---------- 流程 ----------

    def _advance_turn(self):
        """换手；如果换回先手方说明一轮结束."""
        self.turn_of = self.other(self.turn_of)
        self.turn_start = time.time()
        if self.turn_of == self.a_id:
            self.round += 1

    def hit(self, uid: str, damage: int, action: str):
        """uid 对对手出手."""
        target = self.other(uid)
        dmg = max(1, damage)
        self.hp[target] = max(0, self.hp[target] - dmg)
        self.log.append(f"第 {self.round} 回合 · {self.name_of(uid)} 用「{action}」造成 {dmg} 伤害")
        if self.hp[target] <= 0:
            self.finished = True
            self.winner = uid
            self.log.append(f"{self.name_of(target)} 倒下了")
            return
        self._advance_turn()

    def skip(self, uid: str, reason: str):
        """uid 本回合不出手（超时/蓝不够）."""
        self.log.append(f"第 {self.round} 回合 · {self.name_of(uid)} {reason}")
        self._advance_turn()

    def check_timeout(self):
        """超过 30 秒没出手：自动跳过，累计 3 次直接判负."""
        if self.finished:
            return
        if self.timeout_left() > 0:
            return
        uid = self.turn_of
        self.timeout_count[uid] += 1
        if self.timeout_count[uid] >= 3:
            self.finished = True
            self.winner = self.other(uid)
            self.log.append(f"{self.name_of(uid)} 连续超时 3 次，判负")
            return
        self.skip(uid, "迟迟未出手，本回合跳过")

    def check_round_limit(self):
        """回合数到顶：按剩余血量比例判胜."""
        if self.finished or self.round <= MAX_ROUNDS:
            return
        pa = self.hp[self.a_id] / max(1, self.max_hp[self.a_id])
        pb = self.hp[self.b_id] / max(1, self.max_hp[self.b_id])
        self.finished = True
        if abs(pa - pb) < 1e-9:
            self.winner = None      # 平局
        else:
            self.winner = self.a_id if pa > pb else self.b_id
        self.log.append(f"已战满 {MAX_ROUNDS} 回合，按剩余气血判定")

    def check_skill_cooldown(self, uid: str, skill: str) -> int:
        """技能冷却剩余秒数（0 表示可用），冷却只在本场切磋内生效."""
        until = (self.skill_cooldowns.get(uid) or {}).get(skill, 0)
        return max(0, int(until - time.time()))

    def use_skill_cooldown(self, uid: str, skill: str, seconds: int) -> None:
        """记一次技能冷却：从当前时刻起 seconds 秒内不能再释放该技能."""
        bucket = self.skill_cooldowns.setdefault(uid, {})
        if seconds > 0:
            bucket[skill] = time.time() + seconds

    def tend_fn(self, uid: str) -> str:
        """当前该谁出手的提示文本."""
        if self.finished:
            return ""
        return (f"第 {self.round} 回合 · 轮到 {self.name_of(self.turn_of)} 出手，"
                f"{self.timeout_left()} 秒内未出手将跳过")


class DuelInvite:
    """一次待确认的切磋邀请."""

    def __init__(self, group_id: str, a_id: str, a_name: str, b_id: str, b_name: str):
        self.group_id = group_id
        self.a_id, self.b_id = a_id, b_id
        self.a_name, self.b_name = a_name, b_name
        self.sent_at = time.time()

    def timeout_left(self) -> int:
        return max(0, int(ACCEPT_TIMEOUT - (time.time() - self.sent_at)))


class DuelRegistry:
    """群内正在进行的切磋 / 待确认的邀请."""

    def __init__(self):
        self._by_group: dict[str, Duel] = {}
        self._invites: dict[tuple[str, str], DuelInvite] = {}

    # ---- 邀请 ----
    def add_invite(self, inv: DuelInvite):
        self._invites[(inv.group_id, inv.b_id)] = inv

    def pop_invite(self, group_id: str, b_id: str) -> DuelInvite | None:
        inv = self._invites.get((group_id, b_id))
        # 过期也算自动拒绝
        self._invites.pop((group_id, b_id), None)
        return inv

    def drop_invite(self, group_id: str, b_id: str):
        self._invites.pop((group_id, b_id), None)

    def get(self, group_id: str) -> Duel | None:
        return self._by_group.get(group_id)

    def start(self, duel: Duel):
        self._by_group[duel.group_id] = duel

    def drop(self, group_id: str):
        self._by_group.pop(group_id, None)

    def cleanup(self):
        """清掉超过 5 分钟没结束的场次（双方都不理会）."""
        now = time.time()
        for gid, d in list(self._by_group.items()):
            if d.finished or now - d.turn_start > 300:
                self._by_group.pop(gid, None)
