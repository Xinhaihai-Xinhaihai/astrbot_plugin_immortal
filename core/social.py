"""PVP 与宗门的命令处理（不碰消息收发）.

PVP 只能和同群的人打：靠“发起者所在群里出现过的人”+ @ 目标来限定。
每个函数返回 (图片路径 or None, 文字 or None)。
"""

from __future__ import annotations

import random
import time

from .render import render_text_card
from .sect import LEAVE_COOLDOWN, NAME_MAX_LEN
from .economy import equip_stats
from .systems import battle_damage

PVP_COOLDOWN = 1800        # 发起 PVP 冷却 30 分钟
PVP_STAKE_RATE = 0.05      # 胜者夺取败者 5% 灵力
PVP_STAKE_CAP_LEVEL = 200  # 单次夺取上限 = 败者等级 × 200


# ---------------- PVP ----------------

def pvp(plugin, uid: str, player: dict, group_id: str, target_id: str, target_in_group: bool):
    store, book, maze = plugin.store, plugin.book, plugin.maze
    if not group_id:
        return None, "PVP 只能在群里发起。"
    if not target_id:
        return None, "用法：切磋 @群友"
    if target_id == uid:
        return None, "不能和自己切磋。"
    if not target_in_group:
        return None, "只能和本群的人切磋。"
    if not store.has_player(target_id):
        return None, "对方还没开启修仙之旅。"

    now = time.time()
    left = player.get("last_pvp", 0) + PVP_COOLDOWN - now
    if left > 0:
        return None, f"刚切磋过，还需 {int(left // 60)} 分 {int(left % 60)} 秒。"

    target = store.get_player(target_id)
    a_mp = player.get("mp", book.max_mp(player.get("level", 1)))
    b_mp = target.get("mp", book.max_mp(target.get("level", 1)))
    a_dmg, a_left, a_used = battle_damage(book, maze, player, a_mp, equip_stats(plugin.eco, player))
    b_dmg, b_left, b_used = battle_damage(book, maze, target, b_mp, equip_stats(plugin.eco, target))

    # 胜率按伤害占比，±10% 随机波动保留一点悬念
    total = max(1, a_dmg + b_dmg)
    win_pct = int(round(100 * a_dmg / total))
    win_pct = max(5, min(95, win_pct))
    a_win = random.randint(1, 100) <= win_pct

    winner, loser = (uid, target_id) if a_win else (target_id, uid)
    w, l = (player, target) if a_win else (target, player)
    stake = min(int(l.get("spirit", 0) * PVP_STAKE_RATE), l.get("level", 1) * PVP_STAKE_CAP_LEVEL)

    # 只扣发起者的冷却；双方都消耗魔力
    store.update_player(uid, last_pvp=now, mp=a_left)
    store.update_player(target_id, mp=b_left)
    store.update_player(loser, spirit=max(0, l.get("spirit", 0) - stake))
    store.update_player(winner, spirit=w.get("spirit", 0) + stake,
                        pvp_win=w.get("pvp_win", 0) + 1)
    store.update_player(loser, pvp_lose=l.get("pvp_lose", 0) + 1)

    lines = [
        f"{player['nickname']}（Lv.{player.get('level', 1)}）",
        f"　出招：{'、'.join(a_used) or '普通攻击'} · 伤害 {a_dmg}",
        f"{target['nickname']}（Lv.{target.get('level', 1)}）",
        f"　出招：{'、'.join(b_used) or '普通攻击'} · 伤害 {b_dmg}",
        f"发起方胜率：{win_pct}%",
        f"胜者：{w['nickname']}",
        f"夺取灵力：{stake}",
    ]
    return render_text_card("切磋", lines, accent_lines=[f"胜者：{w['nickname']}"]), None


def pvp_rank(plugin, member_ids: set[str]):
    players = [p for p in plugin.store.get_all_players()
               if not p.get("_pending") and p.get("user_id") in member_ids
               and (p.get("pvp_win", 0) + p.get("pvp_lose", 0)) > 0]
    if not players:
        return None, "本群还没人切磋过。"
    players.sort(key=lambda p: (p.get("pvp_win", 0), -p.get("pvp_lose", 0)), reverse=True)
    lines = [f"{i + 1}. {p['nickname']} · {p.get('pvp_win', 0)} 胜 {p.get('pvp_lose', 0)} 负"
             for i, p in enumerate(players[:10])]
    return render_text_card("本群切磋榜", lines), None


# ---------------- 宗门 ----------------

def sect_create(plugin, uid: str, name: str):
    sects = plugin.sects
    name = name.strip()
    if not name:
        return None, "用法：创建宗门 <宗门名>"
    if len(name) > NAME_MAX_LEN:
        return None, f"宗门名最多 {NAME_MAX_LEN} 个字。"
    if any(c in name for c in " \t\n@#"):
        return None, "宗门名不能有空格、@ 或 #。"
    if sects.sect_of(uid):
        return None, f"你已经在「{sects.sect_of(uid)['name']}」了，先 `退出宗门`。"
    left = sects.join_cooldown_left(uid)
    if left > 0:
        return None, f"刚退出宗门，还需 {int(left // 3600)} 小时 {int(left % 3600 // 60)} 分才能再加入或创建。"
    if sects.get(name):
        return None, f"宗门「{name}」已存在，换个名字吧。"
    sects.create(name, uid)
    return None, f"宗门「{name}」创立成功，你是宗主。其他群的道友也可以发 `加入宗门 {name}`。"


def sect_join(plugin, uid: str, name: str):
    sects = plugin.sects
    name = name.strip()
    if not name:
        return None, "用法：加入宗门 <宗门名>，发 `宗门列表` 看看有哪些。"
    cur = sects.sect_of(uid)
    if cur:
        return None, f"你已经在「{cur['name']}」了，一个人只能加入一个宗门。"
    left = sects.join_cooldown_left(uid)
    if left > 0:
        return None, f"刚退出宗门，还需 {int(left // 3600)} 小时 {int(left % 3600 // 60)} 分才能加入其他宗门。"
    if not sects.get(name):
        return None, f"没有叫「{name}」的宗门。"
    sects.join(name, uid)
    return None, f"已加入宗门「{name}」。"


def sect_leave(plugin, uid: str):
    s, note = plugin.sects.leave(uid)
    if not s:
        return None, "你还没加入任何宗门。"
    msg = f"你已退出宗门「{s['name']}」。{LEAVE_COOLDOWN // 3600} 小时内不能加入其他宗门。"
    if note == "transfer":
        new = plugin.store.get_player(s["leader"]) or {}
        msg += f"\n宗主之位已传给 {new.get('nickname', s['leader'])}。"
    elif note == "disband":
        msg += "\n宗门已无人，自动解散。"
    return None, msg


def sect_info(plugin, uid: str, name: str = ""):
    sects, store = plugin.sects, plugin.store
    s = sects.get(name.strip()) if name.strip() else sects.sect_of(uid)
    if not s:
        return None, "你还没加入宗门，发 `宗门列表` 看看，或 `创建宗门 <名字>`。" if not name else f"没有叫「{name}」的宗门。"
    members = [store.get_player(m) or {"nickname": m} for m in s["members"]]
    members.sort(key=lambda p: (p.get("level", 1), p.get("spirit", 0)), reverse=True)
    total_spirit = sum(p.get("spirit", 0) for p in members)
    leader = store.get_player(s["leader"]) or {}
    lines = [f"宗主：{leader.get('nickname', s['leader'])}",
             f"人数：{len(members)}",
             f"宗门总灵力：{total_spirit}",
             "【成员】"]
    for p in members[:20]:
        tag = "（宗主）" if p.get("user_id") == s["leader"] else ""
        lines.append(f"· {p.get('nickname')}{tag} · Lv.{p.get('level', 1)}")
    if len(members) > 20:
        lines.append(f"……等 {len(members)} 人")
    return render_text_card(f"宗门 · {s['name']}", lines), None


def sect_list(plugin):
    sects, store = plugin.sects, plugin.store
    all_s = sects.all()
    if not all_s:
        return None, "还没有宗门，发 `创建宗门 <名字>` 开宗立派。"

    def power(s):
        return sum((store.get_player(m) or {}).get("spirit", 0) for m in s["members"])

    all_s.sort(key=lambda s: (len(s["members"]), power(s)), reverse=True)
    lines = [f"{i + 1}. {s['name']} · {len(s['members'])} 人 · 总灵力 {power(s)}"
             for i, s in enumerate(all_s[:15])]
    lines.append("发 `加入宗门 <名字>` 加入")
    return render_text_card("宗门榜", lines), None
