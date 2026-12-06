"""宗门加成与宗门任务系统."""

from __future__ import annotations

import json
import random
import time
from pathlib import Path

from .render import render_text_card

_CORE = Path(__file__).resolve().parent
_DATA = json.loads((_CORE / "sect_data.json").read_text(encoding="utf-8"))
SECT_BUFFS: dict[str, dict] = _DATA["sect_buffs"]
SECT_QUESTS: list[dict] = _DATA["sect_quests"]
BUFF_NAMES = list(SECT_BUFFS.keys())

DAILY_QUEST_COUNT = 3  # 每天随机刷 3 个宗门任务


# ---------------- 创建宗门时随机分配加成 ----------------

def roll_buff() -> str:
    return random.choice(BUFF_NAMES)


# ---------------- 加成生效：修改数值 ----------------

def apply_buff(buff_name: str, player: dict, context: str, value: float | int) -> float | int:
    """根据宗门加成修改数值.

    context: sell_coins / spirit_gain / maze_spirit / enhance_rate / cooldown_s
    value: 原始值（返回修改后的值）
    """
    if not buff_name:
        return value
    cfg = SECT_BUFFS.get(buff_name, {})

    if context == "sell_coins":
        return int(value * (1 + cfg.get("sell_bonus", 0)))
    if context == "spirit_gain":
        return int(value * (1 + cfg.get("spirit_pct", 0)))
    if context == "maze_spirit":
        return int(value * (1 + cfg.get("maze_spirit_pct", 0)))
    if context == "enhance_rate":
        return min(1.0, value + cfg.get("lucky", 0))
    if context == "cooldown_s":
        return max(0, int(value * (1 - cfg.get("cooldown_reduce", 0))))
    if context == "craft_minutes":
        return max(1, int(value * (1 - cfg.get("craft_discount", 0))))
    return value


def equip_bonus(buff_name: str) -> dict:
    """返回装备属性加成字典（armor_flat / hp_flat / atk_pct / dmg_reduce）."""
    if not buff_name:
        return {}
    cfg = SECT_BUFFS.get(buff_name, {})
    out = {}
    for k in ("armor_flat", "hp_flat", "atk_pct", "dmg_reduce"):
        if k in cfg:
            out[k] = cfg[k]
    return out


# ---------------- 宗门任务 ----------------

def get_daily_quests(sect_name: str) -> list[dict]:
    """按宗门名作为种子，返回今天的 3 个宗门任务."""
    today = time.strftime("%Y-%m-%d")
    seed = hash(f"{sect_name}{today}") & 0xFFFF
    rng = random.Random(seed)
    return rng.sample(SECT_QUESTS, k=min(DAILY_QUEST_COUNT, len(SECT_QUESTS)))


def sect_quest_view(plugin, uid: str, player: dict):
    """查看宗门任务."""
    sects = plugin.sects
    sect = sects.sect_of(uid)
    if not sect:
        return None, "你还没加入宗门，发 `宗门列表` 看看，或 `创建宗门 <名>` 开宗立派。"

    quests = get_daily_quests(sect["name"])
    today = time.strftime("%Y-%m-%d")
    done = set((player.get("sect_quests") or {}).get(today, []))

    buff_name = sect.get("buff", "")
    buff_desc = SECT_BUFFS.get(buff_name, {}).get("desc", "无")
    contrib = (player.get("sect_quests") or {}).get("contribution", 0)
    store = plugin.store

    lines = [
        f"宗门：{sect['name']}（{len(sect['members'])} 人）",
        f"宗门加成：{buff_name}　{buff_desc}",
        f"你的宗门贡献：{contrib} 点",
        "",
        "【今日宗门任务】",
    ]
    for q in quests:
        mark = "✓" if q["name"] in done else "·"
        rw = q["reward"]
        rw_str = "　".join(f"+{v} {k}" for k, v in rw.items() if k != "contribution")
        lines.append(f"{mark} {q['name']}　（贡献 {rw['contribution']}　{rw_str}）")
        lines.append(f"　  {q['desc']}")
    lines.append("")
    lines.append("发 `完成宗门任务 <名字>` 领取已满足条件的任务")
    return render_text_card("宗门任务", lines), None


def finish_sect_quest(plugin, uid: str, player: dict, name: str):
    """尝试领取一条宗门任务."""
    sects, store = plugin.sects, plugin.store
    sect = sects.sect_of(uid)
    if not sect:
        return None, "你还没加入宗门。"

    today = time.strftime("%Y-%m-%d")
    sect_q = dict(player.get("sect_quests") or {})
    done_today = list(sect_q.get(today, []))
    if name in done_today:
        return None, f"「{name}」今天已经领过了。"

    quests = get_daily_quests(sect["name"])
    q = next((x for x in quests if x["name"] == name), None)
    if not q:
        return None, f"今天的宗门任务里没有「{name}」，发 `宗门任务` 看今日任务。"

    # 检查任务条件
    ok, reason = _check_quest(q, player, plugin.materials)
    if not ok:
        return None, f"条件未满足：{reason}"

    # 结算奖励
    rw = q["reward"]
    contrib = sect_q.get("contribution", 0) + rw["contribution"]
    done_today.append(name)
    sect_q.update({today: done_today, "contribution": contrib})
    store.update_player(uid,
        sect_quests=sect_q,
        coins=player.get("coins", 0) + rw.get("coins", 0),
        spirit=player.get("spirit", 0) + rw.get("spirit", 0),
    )

    lines = [
        f"完成宗门任务：{name}",
        f"贡献点 +{rw['contribution']}（累计 {contrib}）",
    ]
    if rw.get("coins"):
        lines.append(f"辰 +{rw['coins']}")
    if rw.get("spirit"):
        lines.append(f"灵力 +{rw['spirit']}")
    return render_text_card("宗门任务完成", lines), None


def _check_quest(q: dict, player: dict, materials: dict) -> tuple[bool, str]:
    qtype = q["type"]
    req = q["require"]
    today = time.strftime("%Y-%m-%d")
    sq = player.get("sect_quests") or {}
    prog = sq.get(f"progress_{today}") or {}

    if qtype == "donate":
        inv = player.get("inventory") or {}
        total = sum(inv.values())
        if total < req["materials"]:
            return False, f"背包材料共 {total} 件，需要 {req['materials']} 件"
        return True, ""
    if qtype == "quest_count":
        done = prog.get("quests", 0)
        if done < req["quests"]:
            return False, f"今日做任务 {done} 次，需要 {req['quests']} 次"
        return True, ""
    if qtype == "maze_floors":
        done = prog.get("maze_floors", 0)
        if done < req["floors"]:
            return False, f"今日迷宫通过 {done} 层，需要 {req['floors']} 层"
        return True, ""
    if qtype == "pvp_count":
        done = prog.get("pvp", 0)
        if done < req["pvp"]:
            return False, f"今日切磋 {done} 场，需要 {req['pvp']} 场"
        return True, ""
    if qtype == "enhance_count":
        done = prog.get("enhance", 0)
        if done < req["enhance"]:
            return False, f"今日强化 {done} 次，需要 {req['enhance']} 次"
        return True, ""
    if qtype == "train_count":
        done = prog.get("train", 0)
        if done < req["train"]:
            return False, f"今日体修 {done} 次，需要 {req['train']} 次"
        return True, ""
    if qtype == "meditate_count":
        done = prog.get("meditate", 0)
        if done < req["meditate"]:
            return False, f"今日打坐 {done} 次，需要 {req['meditate']} 次"
        return True, ""
    if qtype == "has_danmat":
        inv = player.get("inventory") or {}
        dan_kinds = {k for k in inv if (materials.get(k) or {}).get("group") == "丹材"}
        if len(dan_kinds) < req["kinds"]:
            return False, f"背包中有 {len(dan_kinds)} 种丹材，需要 {req['kinds']} 种"
        return True, ""
    if qtype == "story_quest":
        done = prog.get("story_quests", 0)
        if done < req["quests"]:
            return False, f"今日完成主线支线 {done} 条，需要 {req['quests']} 条"
        return True, ""
    if qtype == "recruit":
        done = prog.get("recruit", 0)
        if done < req["members"]:
            return False, f"今日招募 {done} 人，需要 {req['members']} 人"
        return True, ""
    return True, ""  # 未知类型直接通过


def bump_progress(plugin, uid: str, event_type: str, amount: int = 1):
    """记录行为进度（做任务/切磋/迷宫/打坐/体修/强化/主线/招募）."""
    today = time.strftime("%Y-%m-%d")
    sq = dict((plugin.store.get_player(uid) or {}).get("sect_quests") or {})
    prog = dict(sq.get(f"progress_{today}") or {})
    prog[event_type] = prog.get(event_type, 0) + amount
    sq[f"progress_{today}"] = prog
    plugin.store.update_player(uid, sect_quests=sq)
