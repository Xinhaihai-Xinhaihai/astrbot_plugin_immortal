"""主线剧情：残魂永夜。

从 story.json 读章节与支线配置，实现：
- story_view：查看当前章节故事、支线清单、进度
- do_side_quest：完成一条支线，发奖励；每章 3 条解锁下一章，跳过的可回头补

支线规则：
- 每章 5 条支线，做完 3 条自动解锁下一章
- 被跳过的支线不会消失，随时可以回头做完领全额奖励
- 同一条支线只能做一次（不重复刷）
- 支线冷却由 story.json 的 cooldown_minutes 控制
"""

from __future__ import annotations

import json
import random
import time
from pathlib import Path

from .render import render_text_card
from . import economy

_CORE = Path(__file__).resolve().parent


def _load_story() -> dict:
    return json.loads((_CORE / "story.json").read_text(encoding="utf-8"))


STORY = _load_story()
CHAPTERS = STORY["chapters"]
COOLDOWN_MINUTES = STORY.get("cooldown_minutes", 30)
NEED_PER_CHAPTER = 3          # 每章做 3 条解锁下一章
TOTAL_QUESTS = sum(len(ch["side_quests"]) for ch in CHAPTERS)


def story_progress(player: dict) -> dict:
    """当前剧情进度：{chapter, done: [支线id]}."""
    prog = player.get("story") or {}
    return {"chapter": prog.get("chapter", 1), "done": list(prog.get("done", []))}


def _chapter_of(chapter: int) -> dict:
    return CHAPTERS[min(chapter, len(CHAPTERS)) - 1]


def story_view(plugin, player: dict):
    """查看主线进度：当前章节故事、支线清单与完成情况."""
    prog = story_progress(player)
    ch = _chapter_of(prog["chapter"])
    done = set(prog["done"])
    rw = ch["reward"]
    extra = rw.get("extra") or {}

    lines = [
        f"主线 · {STORY['title']}",
        f"第 {ch['chapter']} 章 · {ch['title']}",
        "",
        ch["story"],
        "",
        f"支线进度：{sum(1 for q in ch['side_quests'] if q['id'] in done)}"
        f"/{NEED_PER_CHAPTER}（完成 {NEED_PER_CHAPTER} 条解锁下一章）",
        "",
        "【本章支线】",
    ]
    for q in ch["side_quests"]:
        mark = "✓" if q["id"] in done else "·"
        lock = "" if q["level_need"] <= player.get("level", 1) else f"（需 {q['level_need']} 级）"
        lines.append(f"  {mark} {q['name']}{lock}")

    lines += ["", "【本章奖励】",
              f"  辰 +{rw['coins']:,}　灵力 +{rw['spirit']:,}",
              f"  材料 {rw['material_kinds']} 种（{rw['rarity']}）",
              f"  成功率 {int(rw['success_rate'] * 100)}%"]
    if extra.get("enhance"):
        lines.append("  强化材料：" + "、".join(f"{k}×{v}" for k, v in extra["enhance"].items()))
    if extra.get("potions"):
        lines.append("  药水：" + "、".join(f"{k}×{v}" for k, v in extra["potions"].items()))
    if extra.get("equip"):
        lines.append(f"  装备：{extra['equip']} 级整套一件")

    lines += ["", "发 `做支线 <支线名>` 推进剧情"]
    return render_text_card("主线", lines), None


def story_pending(plugin, player: dict, chapter_filter: str = ""):
    """查看未完成支线：按章节分组列出所有还没做的支线.

    chapter_filter 支持章号（如 "3"）、章节标题关键字或 "全部"；
    已全部完成的章节不列，全部做完时提示。
    """
    prog = story_progress(player)
    done = set(prog["done"])
    level = player.get("level", 1)

    want = (chapter_filter or "").strip()
    want_all = want in ("全部", "all", "所有", "ALL", "All")

    def _match(ch: dict) -> bool:
        if want_all or not want:
            return True
        if want.isdigit():
            return int(want) == ch["chapter"]
        return want in ch["title"] or ch["title"] in want

    total_pending = 0
    groups: list[tuple[dict, list[dict]]] = []
    matched_any = False
    for ch in CHAPTERS:
        if _match(ch):
            matched_any = True
        pending = [q for q in ch["side_quests"] if q["id"] not in done]
        if not pending:
            continue
        if _match(ch):
            groups.append((ch, pending))
        total_pending += len(pending)

    if want and not matched_any:
        return None, f"没有找到章节「{want}」。可以发章号（如 `未完成支线 3`）或章节标题关键字。"

    if total_pending == 0:
        return None, "50 条支线全部完成，主线剧情已经通关啦！"

    lines = [
        f"{STORY['title']} · 未完成支线",
        f"总进度：{len(done)}/50 条，待做 {total_pending} 条",
        f"当前章节：第 {prog['chapter']} 章 · {_chapter_of(prog['chapter'])['title']}",
        "",
    ]

    accent: list[str] = []
    for ch, pending in groups:
        head = f"【第 {ch['chapter']} 章 · {ch['title']}】"
        if ch["chapter"] == prog["chapter"]:
            head += "（当前）"
        done_n = len(ch["side_quests"]) - len(pending)
        head += f" 已完成 {done_n}/{len(ch['side_quests'])}"
        lines.append(head)
        if ch["chapter"] == prog["chapter"]:
            accent.append(head)
        for q in pending:
            mark = "○"
            note = f"需 {q['level_need']} 级"
            if level < q["level_need"]:
                note += f" · 你 {level} 级"
            lines.append(f"  {mark} {q['name']}（{note}）")
        lines.append("")

    lines.append("发 `做支线 <支线名>` 推进剧情，做过的不会重复")
    if want and not want_all:
        lines.append("发 `未完成支线` 或 `未完成支线 全部` 看全部章节")
    return render_text_card("未完成支线", lines, accent_lines=accent), None


def do_side_quest(plugin, uid: str, player: dict, name: str):
    """完成一条支线：跨章节全局搜索，跳过的也能回头做完."""
    name = (name or "").strip()
    if not name:
        return None, f"用法：做支线 <支线名>，先发 `主线` 看当前章节。"

    prog = story_progress(player)
    done = set(prog["done"])

    # 全局搜索这条支线（可能属于之前的章节）
    target = None
    target_ch = None
    for ch in CHAPTERS:
        for q in ch["side_quests"]:
            if q["name"] == name:
                target, target_ch = q, ch
                break
        if target:
            break
    if not target:
        return None, f"没有叫「{name}」的支线。发 `主线` 查看当前章节支线。"
    if target["id"] in done:
        return None, f"「{name}」已经做完了。"
    if player.get("level", 1) < target["level_need"]:
        return None, f"「{name}」需要 {target['level_need']} 级，你现在 {player.get('level', 1)} 级。"

    # 支线冷却
    if COOLDOWN_MINUTES > 0:
        now = time.time()
        left = player.get("last_side_quest", 0) + COOLDOWN_MINUTES * 60 - now
        if left > 0:
            return None, (f"刚做完支线，还需 {int(left // 60)} 分 {int(left % 60)} 秒。\n"
                          f"支线冷却 {COOLDOWN_MINUTES} 分钟。")

    # 难度判定
    rw = target_ch["reward"]
    rate = rw["success_rate"]
    level = player.get("level", 1)
    bonus_steps = min(3, max(0, level - target["level_need"]))
    rate = min(0.99, rate + bonus_steps * 0.03)

    if random.random() > rate:
        return render_text_card("支线受阻", [
            f"支线：{name}",
            f"难度判定：{int(rate * 100)}%",
            "这一次没能成事，被打退了。",
            "失败不消耗进度，歇一口气再来。",
        ]), None

    # 奖励
    coins = rw["coins"]
    spirit = rw["spirit"]
    drops = _roll_materials(rw, plugin)
    inv = dict(player.get("inventory") or {})
    for m, n in drops.items():
        inv[m] = inv.get(m, 0) + n

    extra = rw.get("extra") or {}
    got_enh = dict(extra.get("enhance") or {})
    got_potion = dict(extra.get("potions") or {})
    for k, v in {**got_enh, **got_potion}.items():
        inv[k] = inv.get(k, 0) + v

    # 关键章节送装备
    equip_name = None
    eq_lv = extra.get("equip")
    if eq_lv:
        sets = plugin.eco.set_of(player["char_class"], int(eq_lv))
        if sets:
            body = next((p for p in sets[0]["parts"] if p["slot"] == "身"), None)
            if body:
                equip_name = body["name"]

    new_done = list(prog["done"]) + [target["id"]]
    # 只在"当前章节"支线数满足时推进章节
    cur_ch = _chapter_of(prog["chapter"])
    cur_done_n = sum(1 for q in cur_ch["side_quests"] if q["id"] in set(new_done))
    new_chapter = prog["chapter"]
    unlock_line = ""
    if cur_done_n >= NEED_PER_CHAPTER and prog["chapter"] < len(CHAPTERS):
        new_chapter = prog["chapter"] + 1
        nxt = _chapter_of(new_chapter)
        unlock_line = f"\n第 {cur_ch['chapter']} 章完成！解锁第 {nxt['chapter']} 章 · {nxt['title']}"

    update = dict(
        story={"chapter": new_chapter, "done": new_done},
        coins=player.get("coins", 0) + coins,
        spirit=player.get("spirit", 0) + spirit,
        inventory=inv,
        last_side_quest=time.time(),
    )
    if equip_name:
        # 支线奖励装备直接穿上，身上同部位旧装备进装备栏
        worn = dict(player.get("equipped") or {})
        old = worn.get("身")
        if old and old.get("name"):
            update["equip_bag"] = economy._add_to_bag(
                list(economy._bag_items(player)), old["name"], old.get("plus", 0))
        worn["身"] = {"name": equip_name, "plus": 0}
        update["equipped"] = worn
    plugin.store.update_player(uid, **update)

    lines = [
        f"完成支线：{name}",
        f"（第 {target_ch['chapter']} 章 · {target_ch['title']}）",
        f"难度判定：{int(rate * 100)}%（成功）",
        f"获得辰：+{coins:,}",
        f"获得灵力：+{spirit:,}",
    ]
    if drops:
        lines.append("【获得材料】")
        lines += [f"  · {m} ×{n}" for m, n in drops.items()]
    if got_enh:
        lines.append("【强化材料】")
        lines += [f"  · {m} ×{n}" for m, n in got_enh.items()]
    if got_potion:
        lines.append("【药水】")
        lines += [f"  · {m} ×{n}" for m, n in got_potion.items()]
    if equip_name:
        lines.append(f"【装备】{equip_name}（已自动穿上）")

    if unlock_line:
        lines.append("")
        lines.append(unlock_line.strip())
        # 把本章还没做完的支线列出来，方便回头补
        remain = [q["name"] for q in cur_ch["side_quests"] if q["id"] not in set(new_done)]
        if remain:
            lines.append("本章未完成支线（可回头补完领奖励）：")
            lines += [f"  · {r}" for r in remain]
    return render_text_card("主线推进", lines, accent_lines=[f"完成支线：{name}"]), None


def _roll_materials(rw: dict, plugin) -> dict:
    """按章节稀有度随机掉材料."""
    pool = [m for m, v in plugin.materials.items()
            if v.get("rarity") == rw["rarity"]]
    if not pool:
        return {}
    kinds = random.sample(pool, min(len(pool), rw["material_kinds"]))
    return {m: random.randint(1, 2 + rw["material_kinds"] // 2) for m in kinds}
