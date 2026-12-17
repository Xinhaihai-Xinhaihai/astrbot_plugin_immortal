"""技能与迷宫命令的具体处理：main.py 里的命令只负责转调这里.

每个函数返回 (图片路径 or None, 文字 or None)，由 main.py 决定怎么发。
"""

from __future__ import annotations

import random
import time

from .render import render_text_card
from .economy import equip_stats
from .systems import battle_damage, win_rate_by_power


# ---------------- 技能 ----------------

def skill_list(plugin, player: dict) -> tuple[str | None, str | None]:
    """列出当前可学的本职业·本元素技能."""
    book = plugin.book
    level = player.get("level", 1)
    learned = player.get("skills") or {}
    pool = book.list_for(player["char_class"], player["element"], level)
    if not pool:
        return None, "没有可学的技能。"

    lines = [
        f"职业：{player['char_class']} · 元素：{player['element']}",
        f"已学：{len(learned)}/{book.slots(level)}",
    ]
    for lv in range(1, level + 1):
        group = [s for s in pool if s["learn_level"] == lv]
        if not group:
            continue
        lines.append(f"【{lv} 级技能】")
        for s in group:
            mark = "✓" if s["name"] in learned else "·"
            lines.append(f"{mark} {s['name']}　威力 {s['power']} · 耗蓝 {s['mp_cost']}")
    lines.append("发送 学习技能 <名字> 学习")
    return render_text_card("技能列表", lines), None


def skill_learn(plugin, user_id: str, player: dict, name: str) -> tuple[str | None, str | None]:
    book = plugin.book
    name = name.strip()
    if not name:
        return None, "用法：学习技能 <技能名>，先发 `技能列表` 看看能学什么。"
    s = book.by_name.get(name)
    if not s:
        return None, f"没有叫「{name}」的技能。"
    # 通用技能不分职业、不分属性，谁都能学
    if not s.get("universal"):
        if s["class"] != player["char_class"]:
            return None, f"{name} 是{s['class']}的技能，你学不了。"
        if s["element"] != player["element"]:
            return None, f"{name} 是{s['element']}元素技能，你的元素是{player['element']}。"
    level = player.get("level", 1)
    if s["learn_level"] > level:
        return None, f"{name} 需要 {s['learn_level']} 级才能学，你现在 {level} 级。"
    learned = player.get("skills") or {}
    if name in learned:
        return None, f"你已经学会 {name} 了。"
    if len(learned) >= book.slots(level):
        return None, f"技能栏满了（{len(learned)}/{book.slots(level)}），先 `遗忘技能 <名字>` 腾位置，或突破后扩充。"

    plugin.store.learn_skill(user_id, name)
    return render_text_card("习得新技能", [
        f"技能：{name}",
        f"{'通用（不限属性）' if s.get('universal') else s['element']} · 学习等级 {s['learn_level']}",
        f"威力：{s['power']}",
        f"耗蓝：{s['mp_cost']}",
        f"技能栏：{len(learned) + 1}/{book.slots(level)}",
    ], accent_lines=[f"技能：{name}"]), None


def skill_forget(plugin, user_id: str, name: str) -> tuple[str | None, str | None]:
    name = name.strip()
    if not name:
        return None, "用法：遗忘技能 <技能名>"
    if plugin.store.forget_skill(user_id, name):
        return None, f"已遗忘 {name}，熟练度和继承加成也一起清空了。"
    return None, f"你没学过 {name}。"


def my_skills(plugin, player: dict) -> tuple[str | None, str | None]:
    book = plugin.book
    learned = player.get("skills") or {}
    level = player.get("level", 1)
    if not learned:
        return None, "你还没学任何技能，发 `技能列表` 看看。"

    lines = [
        f"技能栏：{len(learned)}/{book.slots(level)}",
        f"魔力：{player.get('mp', book.max_mp(level))}/{book.max_mp(level)}",
    ]
    for name, owned in learned.items():
        s = book.by_name.get(name)
        if not s:
            continue
        prof = owned.get("prof", 0)
        filled = int(prof / max(1, book.prof_max) * 10)
        bar = "█" * filled + "░" * (10 - filled)
        lines.append(f"{name}　威力 {book.effective_power(name, owned)} · 耗蓝 {s['mp_cost']}")
        lines.append(f"    熟练度 {bar} {prof}/{book.prof_max}（+{prof / max(1, book.prof_max) * 50:.0f}% 威力）")
    lines.append("熟练度满 100 时威力 ×1.5；在迷宫里用到技能就会涨")
    return render_text_card("我的技能", lines), None


# ---------------- 迷宫 ----------------

def maze_fight(plugin, user_id: str, player: dict, start_new: bool) -> tuple[str | None, str | None]:
    """进入迷宫（start_new）或继续往下打一层."""
    maze, book, store = plugin.maze, plugin.book, plugin.store
    maze_lvl10_boost = getattr(maze, "level10_boost", 2.0)
    now = time.time()
    state = player.get("maze") or {}
    level = player.get("level", 1)

    if start_new:
        if state.get("active"):
            return None, f"你已经在迷宫第 {state['floor']} 层了，发 `继续` 往下打，或 `退出迷宫`。"
        left = state.get("cooldown_until", 0) - now
        if left > 0:
            return None, f"迷宫冷却中，还需 {int(left // 60)} 分 {int(left % 60)} 秒。"
        # 从历史最深层继续，不再重置到第 1 层
        state = {"active": True, "floor": player.get("maze_best", 0),
                 "cooldown_until": 0, "gained_spirit": 0, "resumed": True}
    else:
        if not state.get("active"):
            return None, "你不在迷宫里，发 `挑战迷宫` 进入。"

    floor_n = state["floor"] + 1
    if floor_n > maze.max_floor:
        state.update(active=False, cooldown_until=now + maze.cooldown_s)
        store.update_player(user_id, maze=state)
        return None, "你已经打穿了全部 100 层！迷宫进入冷却。"

    cfg = maze.floor(floor_n)
    base_rate = maze.win_rate_pct(level, floor_n)
    mp = player.get("mp", book.max_mp(level))
    stats = equip_stats(plugin.eco, player)
    stats["temp_armor"] = (player.get("buffs") or {}).get("temp_armor", 0)
    damage, mp, used = battle_damage(book, maze, player, mp, stats)
    # 最后一层纯概率通关：固定 30%，不看伤害
    if floor_n >= maze.max_floor:
        rate = base_rate
    else:
        rate = win_rate_by_power(base_rate, damage, cfg["hp"])

    lines = [
        f"第 {floor_n} 层 · {cfg['monster']}（血量 {cfg['hp']}）",
        f"{maze.rounds} 回合总伤害：{damage}",
        f"通关率：{rate}%" + (f"（伤害不足，由 {base_rate}% 下调）" if rate < base_rate else ""),
    ]
    lines.append(f"出招：{'、'.join(used)}" if used else "魔力不足或没有技能，只能普通攻击。")

    if random.randint(1, 100) <= rate:
        gain = cfg["spirit"]
        drops = maze.roll_materials(floor_n, plugin.materials, hidden_scale=1.0)
        inv = dict(player.get("inventory") or {})
        for k, v in drops.items():
            inv[k] = inv.get(k, 0) + v
        prof_up = random.randint(*maze.prof_gain) if used else 0
        for name in used:
            store.add_proficiency(user_id, name, prof_up, book.prof_max)
        state.update(floor=floor_n, gained_spirit=state.get("gained_spirit", 0) + gain)
        plugin.sect_bump(user_id, "maze_floors")
        store.update_player(
            user_id,
            spirit=player.get("spirit", 0) + gain,
            inventory=inv, mp=mp, maze=state,
            maze_best=max(player.get("maze_best", 0), floor_n),
            coins=player.get("coins", 0) + cfg.get("coins", 0),
            buffs={},
        )
        lines += ["✅ 击败！", f"获得灵力：+{gain}"]
        if cfg.get("coins"):
            lines.append(f"获得辰：+{cfg['coins']}")
        if prof_up:
            lines.append(f"{'、'.join(used)} 熟练度 +{prof_up}")
        lines.append("【掉落】")
        lines += [f"　· {k} ×{v}" for k, v in drops.items()] or ["　无"]
        lines.append(f"剩余魔力：{mp}")
        tail = "发 `继续` 挑战下一层，或 `退出迷宫` 收手（退出会进入冷却）。"
        return render_text_card("迷宫挑战", lines, accent_lines=[f"获得灵力：+{gain}"]), tail

    # 战败：本层奖励没有，之前拿到的保留，进入冷却
    state.update(active=False, cooldown_until=now + maze.cooldown_s)
    store.update_player(user_id, mp=mp, maze=state, buffs={})
    lines += ["❌ 战败，被迫撤出迷宫", f"本次最深：第 {floor_n - 1} 层",
              f"本次累计灵力：{state.get('gained_spirit', 0)}",
              f"冷却 {maze.cooldown_s // 60} 分钟"]
    return render_text_card("迷宫挑战", lines), None


def maze_exit(plugin, user_id: str, player: dict) -> tuple[str | None, str | None]:
    state = player.get("maze") or {}
    if not state.get("active"):
        return None, "你不在迷宫里。"
    state.update(active=False, cooldown_until=time.time() + plugin.maze.cooldown_s)
    plugin.store.update_player(user_id, maze=state)
    return None, (
        f"你从第 {state['floor']} 层撤出了迷宫，本次累计灵力 {state.get('gained_spirit', 0)}。"
        f"迷宫冷却 {plugin.maze.cooldown_s // 60} 分钟。"
    )


def maze_status(plugin, player: dict) -> tuple[str | None, str | None]:
    maze = plugin.maze
    maze_lvl10_boost = getattr(maze, "level10_boost", 2.0)
    state = player.get("maze") or {}
    level = player.get("level", 1)
    safe = maze.safe_floor.get(level, 1)
    lines = [f"你的等级：Lv.{level}", f"稳过层数：1~{safe} 层（100%）",
             f"超过后每层 -5%，第 100 层固定 30%"]
    nxt = min(maze.max_floor, (state.get("floor", 0) + 1) if state.get("active") else 1)
    cfg = maze.floor(nxt)
    st_ = equip_stats(plugin.eco, player)
    st_["temp_armor"] = (player.get("buffs") or {}).get("temp_armor", 0)
    dmg, _, _ = battle_damage(plugin.book, maze, player, player.get("mp", plugin.book.max_mp(level)), st_)
    base = maze.win_rate_pct(level, nxt)
    rate = base if nxt >= maze.max_floor else win_rate_by_power(base, dmg, cfg["hp"])
    lines.append(f"下一层：第 {nxt} 层 {cfg['monster']}（血量 {cfg['hp']}）")
    lines.append(f"你的预计伤害：{dmg} · 预计通关率 {rate}%")
    if state.get("active"):
        lines.append(f"当前位置：第 {state['floor']} 层")
    else:
        left = state.get("cooldown_until", 0) - time.time()
        lines.append(f"冷却剩余：{int(left // 60)} 分钟" if left > 0 else "可以进入迷宫")
    return render_text_card("迷宫状态", lines), None

def maze_sweep(plugin, user_id: str, player: dict):
    """扫荡已通关的层数：一次连打，3 小时冷却."""
    maze, book, store = plugin.maze, plugin.book, plugin.store
    now = time.time()
    state = player.get("maze") or {}
    best = player.get("maze_best", 0)

    if state.get("active"):
        return None, f"你已经在迷宫第 {state['floor']} 层了，先 `退出迷宫` 或继续打。"
    left = state.get("sweep_cooldown_until", 0) - now
    if left > 0:
        return None, f"扫荡冷却中，还需 {int(left // 60)} 分钟。"
    if best <= 0:
        return None, "你还没有通关记录，先去 `挑战迷宫` 吧。"

    # 扫荡 1~best 层
    total_spirit = 0
    total_coins = 0
    drops_all = {}
    mp = player.get("mp", book.max_mp(player.get("level", 1)))
    level = player.get("level", 1)
    inv = dict(player.get("inventory") or {})
    stats = equip_stats(plugin.eco, player)
    stats["temp_armor"] = (player.get("buffs") or {}).get("temp_armor", 0)

    for f in range(1, best + 1):
        cfg = maze.floor(f)
        gain = cfg["spirit"]
        total_spirit += gain
        total_coins += cfg.get("coins", 0)
        for k, v in maze.roll_materials(f, plugin.materials, hidden_scale=0.3).items():
            drops_all[k] = drops_all.get(k, 0) + v
        # 扫荡也扣魔力（用最省蓝方式）
        _, mp, _ = battle_damage(book, maze, player, mp, stats)

    for k, v in drops_all.items():
        inv[k] = inv.get(k, 0) + v
    store.update_player(
        user_id, inventory=inv, mp=mp,
        spirit=player.get("spirit", 0) + total_spirit,
        coins=player.get("coins", 0) + total_coins,
        maze={**state, "sweep_cooldown_until": now + plugin.maze.sweep_cooldown_s},
    )
    lines = [
        f"扫荡完成：第 1 ~ {best} 层",
        f"获得灵力：+{total_spirit}",
        f"获得辰：+{total_coins}",
        f"剩余魔力：{mp}",
        "【累计掉落】",
    ]
    lines += [f"　· {k} ×{v}" for k, v in list(drops_all.items())[:12]]
    if len(drops_all) > 12:
        lines.append(f"　……共 {len(drops_all)} 种")
    lines.append(f"扫荡冷却 {plugin.maze.sweep_cooldown_s // 3600} 小时")
    return render_text_card("迷宫扫荡", lines, accent_lines=[f"扫荡完成：第 1 ~ {best} 层"]), None

