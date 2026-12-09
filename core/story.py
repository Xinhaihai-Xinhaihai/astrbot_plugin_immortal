"""主线剧情：10 章 × 5 条支线 = 50 条支线.

推进规则：必须按顺序推进；每章要完成 3 条支线才能解锁下一章。
每个支线要求达到对应等级，完成给辰和灵力。
"""

from __future__ import annotations

import json
import time
import random
import time
from pathlib import Path

from .render import render_text_card

_CORE = Path(__file__).resolve().parent


def _load_story() -> dict:
    return json.loads((_CORE / "story.json").read_text(encoding="utf-8"))


STORY = _load_story()
SIDE_COOLDOWN_S = STORY.get("cooldown_minutes", 15) * 60
CHAPTERS = STORY["chapters"]

NEED_PER_CHAPTER = 3   # 每章完成 3 条支线解锁下一章


def story_progress(player: dict) -> dict:
    """当前剧情进度：{chapter, done: [支线id]}."""
    prog = player.get("story") or {}
    return {"chapter": prog.get("chapter", 1), "done": prog.get("done", [])}


def story_view(plugin, player: dict):
    """主线进度：当前章节故事 + 支线列表."""
    prog = story_progress(player)
    ch = CHAPTERS[min(prog["chapter"], len(CHAPTERS)) - 1]
    done = set(prog["done"])
    lines = [f"第 {ch['chapter']} 章 · {ch['title']}", ch["story"], "",
             f"支线进度：{sum(1 for q in ch['side_quests'] if q['id'] in done)}/{NEED_PER_CHAPTER}（完成 3 条解锁下一章）",
             f"本章奖励：{ch['reward']['coins']} 辰 + {ch['reward']['spirit']} 灵力 + "
             f"{ch['reward']['material_kinds']} 种{ch['reward']['rarity']}材料",
             f"支线难度：{int(ch['reward']['success_rate'] * 100)}%（等级越高越稳）",
             "额外奖励：" + "、".join(
                 ([f"强化材料{'/'.join(ch['reward']['extra']['enhance'].keys())}"]
                  if ch['reward'].get('extra', {}).get('enhance') else [])
                 + ([f"药水{'/'.join(ch['reward']['extra']['potions'].keys())}"]
                    if ch['reward'].get('extra', {}).get('potions') else [])
                 + ([f"{ch['reward']['extra']['equip']}级整件装备"]
                    if ch['reward'].get('extra', {}).get('equip') else [])
             ),
             "【支线】"]
    for q in ch["side_quests"]:
        mark = "✓" if q["id"] in done else "·"
        lock = "" if q["level_need"] <= player.get("level", 1) else f"（需 {q['level_need']} 级）"
        lines.append(f"{mark} {q['name']}{lock}")
    left = SIDE_COOLDOWN_S - (time.time() - player.get("last_side_quest", 0))
    if left > 0:
        lines.append(f"冷却中，还需 {int(left // 60)} 分 {int(left % 60)} 秒")
    lines.append("发送 做支线 <支线名> 推进剧情（15 分钟冷却）")
    return render_text_card("主线 · 残魂永夜", lines), None


def do_side_quest(plugin, uid: str, player: dict, name: str):
    """完成一条支线."""
    prog = story_progress(player)
    ch = CHAPTERS[min(prog["chapter"], len(CHAPTERS)) - 1]
    name = (name or "").strip()
    if not name:
        return None, "用法：做支线 <支线名>，先发 `主线` 看看当前章节。"
    q = next((x for x in ch["side_quests"] if x["name"] == name), None)
    if not q:
        return None, f"当前章节没有叫「{name}」的支线。发 `主线` 查看。"
    if q["id"] in set(prog["done"]):
        return None, f"「{name}」已经做完了。"
    # 支线冷却，防止一口气连做多条
    cd_min = STORY.get("side_quest_cooldown_minutes", 30)
    if cd_min > 0:
        now = time.time()
        left = player.get("last_side_quest", 0) + cd_min * 60 - now
        if left > 0:
            return None, (f"刚做完支线，还需 {int(left // 60)} 分 {int(left % 60)} 秒。\n"
                          f"支线冷却 {cd_min} 分钟，歇口气再来。")
    if player.get("level", 1) < q["level_need"]:
        return None, f"「{name}」需要 {q['level_need']} 级，你现在 {player.get('level', 1)} 级。"

    left = SIDE_COOLDOWN_S - (time.time() - player.get("last_side_quest", 0))
    if left > 0:
        return None, f"刚做完支线，还需 {int(left // 60)} 分 {int(left % 60)} 秒。"

    rw = ch["reward"]
    rate = rw["success_rate"]
    level = player.get("level", 1)
    # 等级超出门槛越多越稳：每高 1 级 +3%，最多算 3 级加成，封顶 99%
    bonus_steps = min(3, max(0, level - q["level_need"]))
    rate = min(0.99, rate + bonus_steps * 0.03)

    if random.random() > rate:
        return render_text_card("支线受阻", [
            f"支线：{q['name']}",
            f"难度判定：{int(rate * 100)}%",
            "这一次没能成事，被打退了。",
            "歇一口气再来吧，失败不消耗进度。",
        ]), None

    done = list(prog["done"])
    done.append(q["id"])
    chapter_done = sum(1 for x in ch["side_quests"] if x["id"] in done)

    coins = rw["coins"]
    spirit = rw["spirit"]
    # 材料：按本章稀有度随机掉
    pool = [m for m, v in plugin.materials.items() if v.get("rarity") == rw["rarity"]]
    drops = {}
    if pool:
        kinds = random.sample(pool, min(len(pool), rw["material_kinds"]))
        for m in kinds:
            drops[m] = random.randint(1, 2 + ch["chapter"] // 2)

    inv = dict(player.get("inventory") or {})
    for m, n in drops.items():
        inv[m] = inv.get(m, 0) + n

    # 额外奖励：强化材料 + 药水 + 关键章节送装备
    extra = rw.get("extra") or {}
    got_enh = dict(extra.get("enhance") or {})
    got_potion = dict(extra.get("potions") or {})
    for name, n in {**got_enh, **got_potion}.items():
        inv[name] = inv.get(name, 0) + n

    equip_name = None
    eq_lv = extra.get("equip")
    if eq_lv:
        # 送本职业该等级第 1 套的「身」部位（护甲最高的那件）
        sets = plugin.eco.set_of(player["char_class"], int(eq_lv))
        if sets:
            body = next((p for p in sets[0]["parts"] if p["slot"] == "身"), None)
            if body:
                equip_name = body["name"]

    update = dict(
        story={"chapter": prog["chapter"], "done": done},
        coins=player.get("coins", 0) + coins,
        spirit=player.get("spirit", 0) + spirit,
        inventory=inv, last_side_quest=time.time(),
    )
    if equip_name:
        worn = dict(player.get("equipped") or {})
        worn["身"] = {"name": equip_name, "plus": 0}
        update["equipped"] = worn
    plugin.store.update_player(uid, **update)

    lines = [f"完成支线：{q['name']}", f"难度判定：{int(rate * 100)}%（成功）",
             f"获得辰：+{coins}", f"获得灵力：+{spirit}"]
    if drops:
        lines.append("【获得材料】")
        lines += [f"　· {m} ×{n}" for m, n in drops.items()]
    if got_enh:
        lines.append("【强化材料】")
        lines += [f"　· {m} ×{n}" for m, n in got_enh.items()]
    if got_potion:
        lines.append("【药水】")
        lines += [f"　· {m} ×{n}" for m, n in got_potion.items()]
    if equip_name:
        lines.append(f"【装备】{equip_name}（已自动穿上）")
    if chapter_done >= NEED_PER_CHAPTER and prog["chapter"] < len(CHAPTERS):
        plugin.store.update_player(uid, story={"chapter": prog["chapter"] + 1, "done": done})
        nxt = CHAPTERS[prog["chapter"]]
        lines += ["", f"第 {ch['chapter']} 章完成！", f"解锁第 {nxt['chapter']} 章 · {nxt['title']}"]
    elif chapter_done >= NEED_PER_CHAPTER:
        lines += ["", "主线已全部走完，洛普西斯的故事还在继续……"]
    else:
        lines.append(f"本章还差 {NEED_PER_CHAPTER - chapter_done} 条支线")
    return render_text_card("主线推进", lines,
                            accent_lines=[f"完成支线：{q['name']}"]), None
