"""PVP 与宗门的命令处理（不碰消息收发）.

PVP 只能和同群的人打：靠“发起者所在群里出现过的人”+ @ 目标来限定。
每个函数返回 (图片路径 or None, 文字 or None)。
"""

from __future__ import annotations

import random
import time

from .duel import ACCEPT_TIMEOUT, Duel, DuelInvite, DuelRegistry, MAX_ROUNDS
from .render import render_text_card
from .sect import LEAVE_COOLDOWN, NAME_MAX_LEN
from .sect_system import SECT_BUFFS, roll_buff
from .economy import equip_stats
from .systems import battle_damage

PVP_COOLDOWN = 1800        # 发起 PVP 冷却 30 分钟
PVP_STAKE_RATE = 0.05      # 胜者夺取败者 5% 灵力
PVP_STAKE_CAP_LEVEL = 200  # 单次夺取上限 = 败者等级 × 200
DUELS = DuelRegistry()     # 群内正在进行的切磋


# ---------------- PVP ----------------

def duel_begin(plugin, uid: str, player: dict, group_id: str, target_id: str, target_in_group: bool):
    """发起回合制切磋."""
    store, book = plugin.store, plugin.book
    if not group_id:
        return None, "切磋只能在群里发起。"
    if not target_id:
        return None, "用法：切磋 @群友"
    if target_id == uid:
        return None, "不能和自己切磋。"
    if not target_in_group:
        return None, "只能和本群的人切磋。"
    if not store.has_player(target_id):
        return None, "对方还没开启修仙之旅。"
    existing = DUELS.get(group_id)
    if existing and not existing.finished:
        return None, f"本群还有一场切磋没打完（{existing.a_name} vs {existing.b_name}）。"
    if DUELS.pop_invite(group_id, target_id):
        return None, "对方还没回应上一次邀请，这次邀请作废。"

    now = time.time()
    left = player.get("last_pvp", 0) + PVP_COOLDOWN - now
    if left > 0:
        return None, f"刚切磋过，还需 {int(left // 60)} 分 {int(left % 60)} 秒。"

    target = store.get_player(target_id)
    a_stats = equip_stats(plugin.eco, player)
    b_stats = equip_stats(plugin.eco, target)
    a_hp = 200 + player.get("level", 1) * 120 + a_stats["armor"] * 2 + a_stats.get("bonus_hp", 0)
    b_hp = 200 + target.get("level", 1) * 120 + b_stats["armor"] * 2 + b_stats.get("bonus_hp", 0)

    inv = DuelInvite(group_id, uid, player["nickname"], target_id, target["nickname"])
    DUELS.add_invite(inv)
    store.update_player(uid, last_pvp=now)
    img = render_text_card("切磋邀请", [
        f"{player['nickname']}（Lv.{player.get('level', 1)}）向你发起切磋",
        f"对方气血：{a_hp}　你的气血：{b_hp}",
        "",
        "由被邀请方 `同意切磋` 或 `拒绝切磋` 回应，",
        f"{ACCEPT_TIMEOUT} 秒内未回应判被邀请方输",
        "同意后进入回合制对战，每回合 30 秒内不出手自动跳过",
    ])
    return img, None


def duel_accept(plugin, uid: str, player: dict, group_id: str, accept: bool):
    """被邀请方回应切磋。超时未回应（邀请已过期）判对方赢."""
    store, book = plugin.store, plugin.book
    inv = DUELS.pop_invite(group_id, uid)
    if not inv:
        return None, "没有待你回应的切磋邀请。"

    if not accept:
        store.update_player(uid, pvp_lose=player.get("pvp_lose", 0) + 1)
        return None, f"你拒绝了 {inv.a_name} 的切磋，判你输。"

    from .economy import equip_stats
    a = store.get_player(inv.a_id)
    b = store.get_player(uid)
    if not a or not b:
        return None, "双方数据异常，切磋取消。"
    a_stats = equip_stats(plugin.eco, a)
    b_stats = equip_stats(plugin.eco, b)
    a_hp = 200 + a.get("level", 1) * 120 + a_stats["armor"] * 2 + a_stats.get("bonus_hp", 0)
    b_hp = 200 + b.get("level", 1) * 120 + b_stats["armor"] * 2 + b_stats.get("bonus_hp", 0)

    duel = Duel(group_id, inv.a_id, inv.a_name, a_hp, uid, inv.b_name, b_hp)
    DUELS.start(duel)
    img = render_text_card("切磋开始", [
        f"{inv.a_name}　气血 {a_hp}",
        f"{inv.b_name}　气血 {b_hp}",
        "双方轮流出手，每回合 30 秒内未出手自动跳过",
        "每回合可：出招 <技能名> / 普攻 / 喝药 <药水> / 认输",
        duel.tend_fn(uid),
    ])
    return img, None


def duel_check_timeout(plugin, group_id: str):
    """检查邀请是否超时：超时判被邀请方输."""
    store = plugin.store
    for (gid, b_id), inv in list(DUELS._invites.items()):
        if gid != group_id:
            continue
        if inv.timeout_left() > 0:
            continue
        DUELS.drop_invite(gid, b_id)
        p = store.get_player(b_id) or {}
        store.update_player(b_id, pvp_lose=p.get("pvp_lose", 0) + 1)
        return render_text_card("切磋超时", [
            f"{inv.b_name} 未在 {ACCEPT_TIMEOUT} 秒内回应邀请",
            "判负，切磋取消",
        ]), None
    return None, None


def _duel_view(d: Duel) -> str:
    return render_text_card("切磋进行中", d.log[-8:] + ["", d.tend_fn(d.turn_of)])


def duel_action(plugin, uid: str, player: dict, group_id: str, kind: str, arg: str = ""):
    """处理一次出手：kind = skill / attack / giveup."""
    d = DUELS.get(group_id)
    if not d or d.finished:
        # 没有进行中的战斗时，趁机结算过期的邀请（判被邀请方输）
        if any(gid == group_id for gid, _ in DUELS._invites):
            return duel_check_timeout(plugin, group_id)
        return None, "这个群没有进行中的切磋。发 `切磋 @群友` 开一场。"
    if not d.is_player(uid):
        return None, "你不是这场切磋的参与者。"
    if d.turn_of != uid:
        return None, f"现在轮到 {d.name_of(d.turn_of)} 出手，{d.timeout_left()} 秒内未出手将跳过。"

    d.check_timeout()
    if d.finished:
        return _settle(plugin, d), None

    if kind == "giveup":
        d.finished = True
        d.winner = d.other(uid)
        d.log.append(f"{d.name_of(uid)} 认输")
        return _settle(plugin, d), None

    # 回合内喝药：消耗本回合，换来增益/回复
    if kind == "potion":
        pname = (arg or "").strip()
        inv = dict(player.get("inventory") or {})
        pdef = plugin.eco.potion_by_name.get(pname)
        if not pdef:
            return None, f"没有叫「{pname}」的药水。发 `药剂铺` 看看。"
        if inv.get(pname, 0) <= 0:
            return None, f"背包里没有 {pname}。"
        inv[pname] -= 1
        if inv[pname] <= 0:
            del inv[pname]

        eff, val = pdef["effect"], pdef["value"]
        if eff == "mp":
            cap = plugin.book.max_mp(player.get("level", 1))
            plugin.store.update_player(uid, inventory=inv,
                                       mp=min(cap, player.get("mp", cap) + val))
            note = f"回复魔力 {val}"
        elif eff == "spirit":
            plugin.store.update_player(uid, inventory=inv,
                                       spirit=player.get("spirit", 0) + val)
            note = f"回复灵力 {val}"
        elif eff == "heal":
            d.hp[uid] = min(d.max_hp[uid], d.hp[uid] + val)
            plugin.store.update_player(uid, inventory=inv)
            note = f"回复气血 {val}（现 {d.hp[uid]}）"
        else:
            buffs = dict(player.get("buffs") or {})
            buffs[eff] = val
            plugin.store.update_player(uid, inventory=inv, buffs=buffs)
            note = f"获得增益：{pdef['desc']}"
        d.log.append(f"第 {d.round} 回合 · {d.name_of(uid)} 喝下「{pname}」，{note}")
        d._advance_turn()
        d.check_round_limit()
        if d.finished:
            return _settle(plugin, d), None
        return _duel_view(d), None

    book = plugin.book
    stats = equip_stats(plugin.eco, player)
    atk = stats["attack"] + stats["magic"]

    # 对手的护甲与免伤同样生效：1 点护甲抵 1 点伤害，再按免伤百分比结算
    opp = plugin.store.get_player(d.other(uid)) or {}
    opp_stats = equip_stats(plugin.eco, opp)
    from .systems import incoming_reduced

    if kind == "skill":
        name = arg.strip()
        owned = player.get("skills") or {}
        if name not in owned or name not in book.by_name:
            return None, f"你没学会「{name}」。发 `我的技能` 看看。"
        sdef = book.by_name[name]

        # 特殊技能（atomic/虚式茈等通用技）：按对手最大气血百分比造成真伤，有冷却
        if "special_dmg_pct" in sdef:
            from .systems import incoming_reduced
            # 冷却按技能定义里的秒数扣，读的是 "cooldown_seconds" 字段
            remain = d.check_skill_cooldown(uid, name)
            if remain > 0:
                return None, f"{name} 冷却中，还需 {remain // 60} 分 {remain % 60} 秒。"
            # 直接用 Duel 记账的对手最大气血（最准确）
            opp_max_hp = d.max_hp.get(d.other(uid)) or 200
            raw = int(opp_max_hp * sdef["special_dmg_pct"])
            dmg = incoming_reduced(opp_stats, raw)
            cost = sdef.get("mp_cost", 0)
            # 蓝耗先做一次上限兜底，避免超过当前魔力上限
            cost = min(cost, book.max_mp(player.get("level", 1)))
            if player.get("mp", 0) < cost:
                return None, f"魔力不够，「{name}」需要 {cost}，你现在 {player.get('mp', 0)}。"
            plugin.store.update_player(uid, mp=player.get("mp", 0) - cost)
            d.use_skill_cooldown(uid, name, sdef.get("cooldown_seconds", 0))
            pct = int(sdef["special_dmg_pct"] * 100)
            label = f"{name}（最大气血 {pct}% → 原始 {raw}，护甲/免伤后 {dmg}）"
            d.hit(uid, dmg, label)
            d.check_round_limit()
            if d.finished:
                return _settle(plugin, d), None
            return _duel_view(d), None

        cap = book.max_mp(player.get("level", 1))
        mp = player.get("mp", cap)
        # 减蓝耗生效
        cost = max(1, int(sdef["mp_cost"] * (1 - stats["mp_reduce"])))
        if mp < cost:
            return None, f"魔力不够，「{name}」需要 {cost}，你现在 {mp}。"
        power = book.effective_power(name, owned[name])
        raw = int((power + atk) * (1 + stats["elem_all"]))
        dmg = max(1, incoming_reduced(opp_stats, raw))
        plugin.store.update_player(uid, mp=mp - cost)
        label = name if dmg >= raw else f"{name}（原始 {raw}，护甲/免伤后 {dmg}）"
        d.hit(uid, dmg, label)
    else:
        lv = player.get("level", 1)
        raw = int((lv * 5 + atk) * (1 + stats["elem_all"]))
        dmg = max(1, incoming_reduced(opp_stats, raw))
        label = "普攻" if dmg >= raw else f"普攻（原始 {raw}，护甲/免伤后 {dmg}）"
        d.hit(uid, dmg, label)

    d.check_round_limit()
    if d.finished:
        return _settle(plugin, d), None
    return _duel_view(d), None


def duel_status(plugin, group_id: str):
    d = DUELS.get(group_id)
    if not d:
        return None, "这个群没有进行中的切磋。"
    d.check_timeout()
    d.check_round_limit()
    if d.finished:
        return None, _settle(plugin, d)
    return _duel_view(d), None


def _settle(plugin, d: Duel) -> str:
    """结算：血多的一方赢，赢家夺灵力，清掉这场."""
    DUELS.drop(d.group_id)
    store = plugin.store
    if d.winner is None:
        return render_text_card("切磋结束", d.log[-6:] + ["", "双方力竭，平局收场"])

    loser = d.other(d.winner)
    w = store.get_player(d.winner) or {}
    l = store.get_player(loser) or {}
    stake = min(int(l.get("spirit", 0) * PVP_STAKE_RATE),
                l.get("level", 1) * PVP_STAKE_CAP_LEVEL)
    for _pid in (d.winner, loser):
        _bump = getattr(plugin, "sect_bump", None)
        if callable(_bump):
            _bump(_pid, "pvp")

    # 段位积分结算
    cfg = plugin.eco.pvp_rank
    w_pts, l_pts = w.get("pvp_points", 0), l.get("pvp_points", 0)
    w_streak = w.get("pvp_streak", 0) + 1
    if w_pts >= l_pts:
        win_pts, lose_pts = cfg["win_points_low_vs_high"], cfg["lose_points_high_vs_low"]
    else:
        win_pts, lose_pts = cfg["win_points"], cfg["lose_points"]
    streak_bonus = min(cfg["max_streak_bonus"], (w_streak - 1) * cfg["streak_bonus_per"])
    win_pts += streak_bonus

    store.update_player(loser, spirit=max(0, l.get("spirit", 0) - stake),
                        pvp_lose=l.get("pvp_lose", 0) + 1,
                        pvp_points=max(0, l_pts - lose_pts), pvp_streak=0)
    store.update_player(d.winner, spirit=w.get("spirit", 0) + stake,
                        pvp_win=w.get("pvp_win", 0) + 1,
                        pvp_points=w_pts + win_pts, pvp_streak=w_streak)

    t_old, t_new = tier_of(cfg, w_pts), tier_of(cfg, w_pts + win_pts)
    lines = d.log[-6:] + ["", f"胜者：{d.name_of(d.winner)}"]
    if stake:
        lines.append(f"夺取灵力：{stake}")
    lines.append(f"积分：{d.name_of(d.winner)} +{win_pts} → {w_pts + win_pts}　"
                 f"{d.name_of(loser)} -{lose_pts} → {max(0, l_pts - lose_pts)}")
    if streak_bonus:
        lines.append(f"连胜 {w_streak} 场，额外 +{streak_bonus}")
    if t_new != t_old:
        lines.append(f"★ 升段！{t_old} → {t_new}")
    return render_text_card("切磋结束", lines, accent_lines=[f"胜者：{d.name_of(d.winner)}"])


def tier_of(cfg: dict, points: int) -> str:
    """按积分取段位名."""
    name = cfg["tiers"][0]["color"] + " " + cfg["tiers"][0]["name"]
    for t in cfg["tiers"]:
        if points >= t["min"]:
            name = f"{t['color']} {t['name']}"
    return name


def pvp_rank(plugin, member_ids: set[str], global_rank: bool = False):
    cfg = plugin.eco.pvp_rank
    players = [p for p in plugin.store.get_all_players()
               if not p.get("_pending")
               and (global_rank or p.get("user_id") in member_ids)
               and p.get("pvp_points", 0) > 0]
    if not players:
        return None, "还没人打过有积分的切磋。"
    players.sort(key=lambda p: p.get("pvp_points", 0), reverse=True)
    title = "段位榜 · 全服" if global_rank else "段位榜 · 本群"
    lines = []
    for i, pl in enumerate(players[:10]):
        tier = tier_of(cfg, pl.get("pvp_points", 0))
        streak = pl.get("pvp_streak", 0)
        tail = f"　{streak} 连胜" if streak >= 2 else ""
        lines.append(f"{i + 1}. {pl['nickname']} · {tier} · {pl.get('pvp_points', 0)} 分"
                     f"（{pl.get('pvp_win', 0)}胜{pl.get('pvp_lose', 0)}负）{tail}")
    return render_text_card(title, lines), None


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
    buff = roll_buff()
    sects.create(name, uid, buff=buff)
    desc = SECT_BUFFS[buff]["desc"]
    return None, (f"宗门「{name}」创立成功，你是宗主。\n"
                  f"宗门加成：【{buff}】{desc}\n"
                  f"其他群的道友也可以发 `加入宗门 {name}`。")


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
    buff_name = s.get("buff", "")
    buff_desc = SECT_BUFFS.get(buff_name, {}).get("desc", "（无加成）")
    lines = [f"宗门加成：【{buff_name}】{buff_desc}",
             f"宗主：{leader.get('nickname', s['leader'])}",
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
