"""经济系统：货币（辰）、商店出售、NPC（铁匠/药剂师）、装备与强化.

纯逻辑，不碰消息收发。
"""

from __future__ import annotations

import json
import random
import time
from pathlib import Path

from .render import render_text_card

_CORE = Path(__file__).resolve().parent


def _load(name: str) -> dict:
    return json.loads((_CORE / name).read_text(encoding="utf-8"))


class Economy:
    """商店 / 装备 / 药水的静态配置."""

    def __init__(self):
        shop = _load("shop.json")
        self.prices: dict[str, int] = shop["material_prices"]
        self.potions = shop["potions"]
        self.potion_by_name = {p["name"]: p for p in self.potions}
        # JSON 的 dict 键会变成字符串，统一转成 int 方便按等级取
        craft = shop["craft"]
        self.goods = list(shop.get("goods", {}).items())  # [(名, {price,quality})]
        self.craft = {
            "rarity_by_level": {int(k): v for k, v in craft["rarity_by_level"].items()},
            "minutes_by_level": {int(k): v for k, v in craft["minutes_by_level"].items()},
            "fee_by_level": {int(k): v for k, v in craft["fee_by_level"].items()},
            "material_count": craft["material_count"],
        }
        self.enhance = shop["enhance"]
        self.enhance_materials = shop.get("enhance_materials", {})
        self.breakthrough_materials = shop.get("breakthrough_materials", {})
        self.xu_pavilion = shop.get("xu_pavilion", {})
        self.buy_equip_mult = shop.get("buy_equip_multiplier", 3.0)
        self.body_training = shop.get("body_training", {})
        self.signin = shop.get("daily_signin", {})
        self.equip = _load("equipment.json")["sets"]
        # 装备名 -> (件定义, 套装定义)
        self.item_by_name: dict[str, tuple[dict, dict]] = {}
        self.set_by_name: dict[str, dict] = {}
        self.sets_index: dict[tuple[str, int], list[dict]] = {}
        for cls, sets in self.equip.items():
            for s in sets:
                self.set_by_name[s["set_name"]] = s
                self.sets_index.setdefault((cls, s["level"]), []).append(s)
                for p in s["parts"]:
                    self.item_by_name[p["name"]] = (p, s)

    def price_of(self, material_name: str, materials: dict) -> int:
        r = (materials.get(material_name) or {}).get("rarity", "常见")
        return self.prices.get(r, 5)

    def set_of(self, char_class: str, level: int) -> list[dict]:
        return self.sets_index.get((char_class, level), [])

    def craft_cfg(self, level: int) -> dict | None:
        """按等级取锻造配置（费用/稀有度/工时），等级未开放时返回 None."""
        lv = int(level or 1)
        fee = self.craft["fee_by_level"].get(lv)
        if fee is None:
            return None
        return {
            "fee": fee,
            "rarity": self.craft["rarity_by_level"].get(lv, "？"),
            "minutes": self.craft["minutes_by_level"].get(lv, 0),
        }


# ---------------- 装备栏（未装备的装备件） ----------------

def _bag_items(player: dict) -> list[dict]:
    """装备栏：身上没穿的装备件，[{name, plus}]."""
    out = []
    for it in player.get("equip_bag") or []:
        if isinstance(it, dict) and it.get("name"):
            out.append({"name": it["name"], "plus": int(it.get("plus", 0) or 0)})
    return out


def _add_to_bag(bag: list[dict], name: str, plus: int = 0) -> list[dict]:
    """往装备栏放一件（直接 append，保证件数守恒）。"""
    bag.append({"name": name, "plus": int(plus or 0)})
    return bag


# ---------------- 装备属性计算 ----------------

# 等级基础属性：突破即 ×1.6 成长（方案 B：职业分化）
# 剑士偏肉偏稳，法师偏脆偏爆
LEVEL_BASE = {
    "剑士":   {"atk": 10, "hp": 320, "def": 5,  "atk_m": 1.6, "hp_m": 1.6, "def_m": 1.2},
    "魔法师": {"atk": 18, "hp": 224, "def": 20, "atk_m": 1.8, "hp_m": 1.4, "def_m": 0.8},
}
LEVEL_CAP = 10


def level_stats(char_class: str, level: int) -> dict:
    """按境界等级算出的基础属性（突破一次乘一次成长系数）."""
    cfg = LEVEL_BASE.get(char_class) or LEVEL_BASE["剑士"]
    lv = max(1, min(int(level or 1), LEVEL_CAP))
    step = lv - 1
    return {
        "attack": int(cfg["atk"] * (cfg["atk_m"] ** step)),
        "hp": int(cfg["hp"] * (cfg["hp_m"] ** step)),
        "defense": int(cfg["def"] * (cfg["def_m"] ** step)),
    }


def equip_stats(economy: Economy, player: dict) -> dict:
    """汇总玩家已装备的属性，含强化加成与套装奖励."""
    worn = player.get("equipped") or {}
    total = {"armor": 0, "attack": 0, "magic": 0, "mp_reduce": 0.0, "dmg_reduce": 0.0, "elem_all": 0.0}
    set_count: dict[str, int] = {}
    for slot, rec in worn.items():
        item = economy.item_by_name.get(rec["name"])
        if not item:
            continue
        base, setdef = item
        # 强化：每级 +12%
        mult = 1 + economy.enhance["per_level_pct"] * rec.get("plus", 0)
        total["armor"] += int(base.get("armor", 0) * mult)
        total["attack"] += int(base.get("attack", 0) * mult)
        total["magic"] += int(base.get("magic", 0) * mult)
        total["mp_reduce"] += base.get("mp_reduce", 0)
        total["dmg_reduce"] += base.get("dmg_reduce", 0)
        set_count[setdef["set_name"]] = set_count.get(setdef["set_name"], 0) + 1

    # 套装奖励：2 件 / 4 件
    for set_name, n in set_count.items():
        if n < 2:
            continue
        setdef = economy.set_by_name.get(set_name)
        if not setdef:
            continue
        b2 = setdef["bonus_2"]["pct"]
        for k in ("armor", "attack", "magic"):
            total[k] = int(total[k] * (1 + b2))
        if n >= 4:
            b4 = setdef["bonus_4"]
            for k in ("armor", "attack", "magic"):
                total[k] = int(total[k] * (1 + b4["pct"]))
            total["mp_reduce"] += b4.get("mp_reduce", 0)
            total["dmg_reduce"] += b4.get("dmg_reduce", 0)
            total["elem_all"] += b4.get("elem_all", 0)

    # 境界基础属性（突破即成长，按方案 B 职业分化）
    lv_stats = level_stats(player.get("char_class", "剑士"), player.get("level", 1))
    total["attack"] += lv_stats["attack"]
    total["armor"] += lv_stats["defense"]
    total["bonus_hp"] = lv_stats["hp"]
    total["lv_base"] = lv_stats

    # 体修加成
    trained = player.get("trained") or {}
    total["attack"] += trained.get("attack", 0)
    total["armor"] += trained.get("defense", 0)
    total["bonus_hp"] += trained.get("hp", 0)

    total["mp_reduce"] = min(0.5, round(total["mp_reduce"], 3))
    total["dmg_reduce"] = min(0.5, round(total["dmg_reduce"], 3))
    total["sets"] = set_count
    return total


# ---------------- 命令处理 ----------------

GROUP_DESC = {
 "灵材": "可直接服用，吃了回灵力",
 "丹材": "炼药辅材，需与灵材合成药水",
 "器材": "锻造装备的原料",
 "奇物": "凭证与特殊素材，用于任务与高级合成",
}


def material_bag(plugin, player: dict, group: str = ""):
    """材料背包：按灵材/丹材/器材/奇物分类查看，并显示每种可卖多少辰."""
    eco, mats = plugin.eco, plugin.materials
    inv = player.get("inventory") or {}
    if not inv:
        return None, "背包里还没有材料，去做任务或闯迷宫吧。"

    grouped: dict[str, list] = {}
    for name, cnt in inv.items():
        info = mats.get(name) or {}
        grouped.setdefault(info.get("group", "奇物"), []).append((name, cnt, info))

    want = (group or "").strip()
    show = {want: grouped[want]} if want in grouped else grouped

    lines = [f"当前辰：{player.get('coins', 0)}",
             f"材料共 {len(inv)} 种 / {sum(inv.values())} 件", ""]
    for g in ("灵材", "丹材", "器材", "奇物"):
        if g not in show:
            continue
        items = sorted(show[g], key=lambda x: -x[1])
        lines.append(f"【{g}】{GROUP_DESC.get(g, '')}")
        for name, cnt, info in items[:12]:
            direct = "可直接服用" if info.get("use") == "direct" else "需合成/锻造"
            price = eco.price_of(name, mats)
            lines.append(
                f"· {name} ×{cnt}　{info.get('rarity', '')}　{direct}"
                f"　售 {price * cnt} 辰（单价 {price}）"
            )
        if len(items) > 12:
            lines.append(f"　……还有 {len(items) - 12} 种")
        lines.append("")
    lines.append("发 材料 灵材 / 丹材 / 器材 / 奇物 只看一类")
    lines.append("发 出售 <材料名> [数量] 卖掉换辰")
    return render_text_card("材料背包", lines), None


def sell(plugin, uid: str, player: dict, raw: str):
    """出售材料换辰。raw 为空时列出可卖材料."""
    eco, store = plugin.eco, plugin.store
    inv = player.get("inventory") or {}
    raw = (raw or "").strip()

    if not raw:
        if not inv:
            return None, "背包里没有可出售的材料。"
        lines = [f"当前辰：{player.get('coins', 0)}", "【可出售材料】"]
        total = 0
        for name, cnt in list(inv.items())[:15]:
            p = eco.price_of(name, plugin.materials)
            total += p * cnt
            lines.append(f"· {name} ×{cnt}　单价 {p} 辰")
        if len(inv) > 15:
            lines.append(f"……共 {len(inv)} 种，全部价值 {total} 辰")
        lines.append("发送 出售 <材料名> [数量] 出售")
        return render_text_card("商店 · 出售", lines), None

    parts = raw.rsplit(" ", 1)
    name, cnt = raw, 1
    if len(parts) == 2 and parts[1].isdigit():
        name, cnt = parts[0].strip(), int(parts[1])
    if name not in inv:
        return None, f"背包里没有 {name}。"
    cnt = min(cnt, inv[name])
    unit = eco.price_of(name, plugin.materials)
    gain = unit * cnt
    inv[name] -= cnt
    if inv[name] <= 0:
        del inv[name]
    store.update_player(uid, inventory=inv, coins=player.get("coins", 0) + gain)
    return None, f"出售 {name} ×{cnt}，获得 {gain} 辰。当前辰：{player.get('coins', 0) + gain}"


RARITY_ORDER = ["常见", "少见", "稀有", "史诗", "传说", "神话", "神域", "圣域", "彼岸"]


def bulk_sell(plugin, uid: str, player: dict, rarity: str):
    """一键出售某个品级及以下的全部材料."""
    eco, store = plugin.eco, plugin.store
    rarity = (rarity or "").strip()
    if rarity not in RARITY_ORDER:
        return None, (f"没有「{rarity}」这个品级。可选：{'、'.join(RARITY_ORDER)}\n"
                      f"用法：一键出售 稀有")
    limit = RARITY_ORDER.index(rarity)
    inv = player.get("inventory") or {}
    kept, sold = {}, {}
    total = 0
    for name, cnt in inv.items():
        r = (plugin.materials.get(name) or {}).get("rarity", "常见")
        if RARITY_ORDER.index(r) <= limit:
            price = eco.price_of(name, plugin.materials)
            total += price * cnt
            sold[name] = cnt
        else:
            kept[name] = cnt
    if not sold:
        return None, f"背包里没有 {rarity} 及以下的材料。"
    store.update_player(uid, inventory=kept, coins=player.get("coins", 0) + total)
    lines = [f"出售 {rarity} 及以下材料，共获得 {total} 辰",
             f"当前辰：{player.get('coins', 0) + total}",
             f"已出售 {len(sold)} 种材料："]
    lines += [f"　· {n} ×{c}" for n, c in list(sold.items())[:12]]
    if len(sold) > 12:
        lines.append(f"　……等 {len(sold)} 种")
    if kept:
        lines.append(f"保留 {len(kept)} 种更高品级材料")
    return render_text_card("一键出售", lines, accent_lines=[f"共获得 {total} 辰"]), None


def shop_list(plugin, player: dict):
    """米灵药剂铺：出售药水."""
    eco = plugin.eco
    lines = [f"当前辰：{player.get('coins', 0)}", "【米灵 · 药剂铺】"]
    order = ["普通", "精良", "稀有", "史诗", "传说"]
    for q in order:
        group = [p for p in eco.potions if p.get("quality") == q]
        if not group:
            continue
        lines.append(f"—— {q} ——")
        for p in group:
            lines.append(f"· {p['name']}　{p['price']} 辰　{p['desc']}")
        lines.append("")
    lines.append("发送 购买 <药水名> 买下")
    return render_text_card("米灵 · 药剂铺", lines), None


def buy_potion(plugin, uid: str, player: dict, name: str):
    eco, store = plugin.eco, plugin.store
    p = eco.potion_by_name.get(name.strip())
    if not p:
        return None, f"没有叫「{name}」的药水，发 `药剂铺` 看看。"
    coins = player.get("coins", 0)
    if coins < p["price"]:
        return None, f"辰不够，{p['name']} 需要 {p['price']} 辰，你有 {coins}。"
    inv = dict(player.get("inventory") or {})
    inv[p["name"]] = inv.get(p["name"], 0) + 1
    store.update_player(uid, coins=coins - p["price"], inventory=inv)
    return None, f"购买 {p['name']} 成功，花费 {p['price']} 辰，剩余 {coins - p['price']} 辰。"


def use_potion(plugin, uid: str, player: dict, name: str):
    eco, store, book = plugin.eco, plugin.store, plugin.book
    inv = dict(player.get("inventory") or {})
    name = name.strip()
    if name not in inv:
        return None, f"背包里没有 {name}。"
    p = eco.potion_by_name.get(name)
    if not p:
        return None, f"没有叫「{name}」的药水。"
    level = player.get("level", 1)
    if p["effect"] == "heal":
        return None, f"{name} 是切磋中回气血的，留着对战的时候喝。"

    if p["effect"] == "element":
        # 万象轮回丹：重选元素（只换元素，不影响已学技能的威力计算）
        cur = player.get("element", "")
        pool = [e for e in plugin.elements if e["name"] != cur]
        new_el = random.choice(pool)["name"]
        plugin.store.update_player(uid, inventory=inv, element=new_el)
        skill_cnt = len(player.get("skills") or {})
        warn = ""
        if skill_cnt:
            warn = (f"\n注意：你已学的 {skill_cnt} 个技能属于「{cur}」系，如不匹配将无法在战斗中生效。\n"
                    f"建议先用 `遗忘技能` 清空，或去 `技能列表` 重新学{new_el}系技能。")
        return None, f"万象轮转，元素亲和从「{cur}」转为「{new_el}」！{warn}"
    inv[name] -= 1
    if inv[name] <= 0:
        del inv[name]

    eff, val = p["effect"], p["value"]
    if eff == "spirit":
        new = player.get("spirit", 0) + val
        store.update_player(uid, inventory=inv, spirit=new)
        return None, f"服下 {name}，灵力 +{val}，当前 {new}。"
    if eff == "mp":
        cap = book.max_mp(level)
        new = min(cap, player.get("mp", cap) + val)
        store.update_player(uid, inventory=inv, mp=new)
        return None, f"服下 {name}，魔力 +{val}，当前 {new}/{cap}。"
    # 迷宫临时增益
    buffs = dict(player.get("buffs") or {})
    buffs[eff] = val
    store.update_player(uid, inventory=inv, buffs=buffs)
    return None, f"服下 {name}，{p['desc']}。"


def mall(plugin, player: dict):
    """商城总览：四个分区."""
    eco = plugin.eco
    lines = [f"当前辰：{player.get('coins', 0)}", "",
             "【材料 · 杂货铺】20~60 辰（购买杂货 <名>）",
             "【药水 · 药剂铺】120~2400 辰（购买 <药水>）",
             "【强化材料】"]
    for name, cfg in eco.enhance_materials.items():
        lines.append(f"　· {name}　{cfg['price']} 辰　{cfg['desc']}")
    lv = player.get("level", 1)
    cur_cfg = eco.craft_cfg(lv)
    if cur_cfg is None:
        # 等级未开放直购（如 10 级），按最高开放等级估价，避免 KeyError
        cur_cfg = eco.craft_cfg(max(eco.craft["fee_by_level"]))
    price = int(cur_cfg["fee"] * eco.buy_equip_mult)
    lines += ["【装备 · 成品直购】",
              f"　当前 {lv} 级装备每件约 {price} 辰（比自制贵 3 倍，但不用等）",
              "　购买装备 <装备名> 直接到手",
              "", "发 `商店` 看材料售价，`铁匠铺` 看可造装备与强化"]
    return render_text_card("万宝商城", lines), None


def buy_enhance_material(plugin, uid: str, player: dict, raw: str):
    """购买强化材料."""
    eco, store = plugin.eco, plugin.store
    raw = (raw or "").strip()
    if not raw:
        return None, "用法：购买强化材料 <名字> [数量]"
    parts = raw.rsplit(" ", 1)
    name, cnt = raw, 1
    if len(parts) == 2 and parts[1].isdigit():
        name, cnt = parts[0].strip(), int(parts[1])
    cfg = eco.enhance_materials.get(name)
    if not cfg:
        return None, f"商城没有「{name}」，发 `商城` 看看。"
    total = cfg["price"] * cnt
    coins = player.get("coins", 0)
    if coins < total:
        return None, f"辰不够，{name} ×{cnt} 需要 {total} 辰，你有 {coins}。"
    inv = dict(player.get("inventory") or {})
    inv[name] = inv.get(name, 0) + cnt
    store.update_player(uid, coins=coins - total, inventory=inv)
    return None, f"购买 {name} ×{cnt}，花费 {total} 辰，剩余 {coins - total} 辰。"


def buy_equipment(plugin, uid: str, player: dict, name: str):
    """成品装备直购：比自制贵，但立即到手."""
    eco, store = plugin.eco, plugin.store
    name = (name or "").strip()
    if name not in eco.item_by_name:
        return None, f"没有叫「{name}」的装备。发 `铁匠铺` 看看本职业套装。"
    item, setdef = eco.item_by_name[name]
    if setdef["class"] != player["char_class"]:
        return None, f"{name} 是{setdef['class']}的装备。"
    if item["learn_level"] > player.get("level", 1):
        return None, f"{name} 需要 {item['learn_level']} 级。"
    if (player.get("equipped") or {}).get(item["slot"], {}).get("name") == name:
        return None, f"你已经装备着 {name} 了。"

    price = int(eco.craft["fee_by_level"][item["learn_level"]] * eco.buy_equip_mult)
    coins = player.get("coins", 0)
    if coins < price:
        return None, f"辰不够，{name} 售价 {price} 辰，你有 {coins}。"
    equipped = dict(player.get("equipped") or {})
    bag = _bag_items(player)
    cur = equipped.get(item["slot"])
    if cur and cur.get("name") and cur["name"] != name:
        _add_to_bag(bag, cur["name"], cur.get("plus", 0))
    equipped[item["slot"]] = {"name": name, "plus": 0}
    store.update_player(uid, coins=coins - price, equipped=equipped, equip_bag=bag)
    return None, f"购买 {name} 并装备，花费 {price} 辰，剩余 {coins - price} 辰。"


def general_store(plugin, player: dict):
    """伍珉贤杂货铺：卖常规材料与杂货."""
    eco = plugin.eco
    lines = [f"当前辰：{player.get('coins', 0)}", "【伍珉贤 · 杂货铺】"]
    order = ["常见","少见","稀有","史诗","传说","神话","神域","圣域","彼岸"]
    for q in order:
        group = [(n, i) for n, i in eco.goods if i.get("quality") == q]
        if not group:
            continue
        lines.append(f"—— {q} ——")
        for name, info in group:
            lines.append(f"· {name}　{info['price']} 辰")
        lines.append("")
    lines.append("发送 购买杂货 <名字> [数量] 买下")
    return render_text_card("伍珉贤 · 杂货铺", lines), None


def buy_goods(plugin, uid: str, player: dict, raw: str):
    eco, store = plugin.eco, plugin.store
    raw = (raw or "").strip()
    if not raw:
        return None, "用法：购买杂货 <名字> [数量]"
    parts = raw.rsplit(" ", 1)
    name, cnt = raw, 1
    if len(parts) == 2 and parts[1].isdigit():
        name, cnt = parts[0].strip(), int(parts[1])
    info = dict(eco.goods).get(name)
    if not info:
        return None, f"杂货铺没有「{name}」，发 `杂货铺` 看看。"
    price = price_info["price"]
    total = price * cnt
    coins = player.get("coins", 0)
    if coins < total:
        return None, f"辰不够，{name} ×{cnt} 需要 {total} 辰，你有 {coins}。"
    inv = dict(player.get("inventory") or {})
    inv[name] = inv.get(name, 0) + cnt
    store.update_player(uid, coins=coins - total, inventory=inv)
    return None, f"购买 {name} ×{cnt}，花费 {total} 辰，剩余 {coins - total} 辰。"


def forge_list(plugin, player: dict):
    """诺瓦德铁匠铺：制造 / 强化 / 查看装备."""
    eco = plugin.eco
    level = player.get("level", 1)
    cur = eco.craft_cfg(level)
    if cur is None:
        # 该等级尚未开放锻造（如满级 10 级）：不抛异常，用最高可造等级兜底并提示
        max_lv = max(eco.craft["fee_by_level"])
        cur = eco.craft_cfg(max_lv)
        lv_hint = f"　⚠ Lv.{level} 暂未开放，最高可造 Lv.{max_lv}"
    else:
        lv_hint = ""
    fee = cur["fee"]
    rar = cur["rarity"]
    lines = [f"当前辰：{player.get('coins', 0)}",
             f"【诺瓦德 · 铁匠铺】{player['char_class']} 全等级套装{lv_hint}",
             "◉=当前可造  ○=以后再来",
             "发 查看装备材料 <套装名> 看每件要什么材料",
             "发 装备背包 看已有装备，换装备 <装备名> 换装", ""]
    for lv in range(1, 11):
        lv_sets = eco.set_of(player["char_class"], lv)
        if not lv_sets:
            continue
        can_make = "◉" if lv == level else "○"
        f_lv = eco.craft["fee_by_level"].get(lv) or 0
        r_lv = eco.craft["rarity_by_level"].get(lv) or "？"
        need_c = eco.craft.get("material_count", 3)
        mins = eco.craft["minutes_by_level"].get(lv) or 0
        h = mins // 60
        lines.append(f"{can_make} Lv.{lv}　{f_lv} 辰 + {need_c} 个{r_lv}材料　（{h}小时）" if h else
                     f"{can_make} Lv.{lv}　{f_lv} 辰 + {need_c} 个{r_lv}材料　（{mins}分钟）")
        for st_ in lv_sets:
            lines.append(f"    【{st_['set_name']}】" + " / ".join(pt["name"] for pt in st_["parts"]))
        lines.append("")
    lines.append("发送 制造装备 <装备名> / 强化装备 <部位> / 我的装备")
    return render_text_card("诺瓦德 · 铁匠铺", lines), None


def craft_equip(plugin, uid: str, player: dict, name: str):
    eco, store = plugin.eco, plugin.store
    name = name.strip()
    if name not in eco.item_by_name:
        return None, f"没有叫「{name}」的装备。发 `铁匠铺` 看看能造什么。"
    item, setdef = eco.item_by_name[name]
    if setdef["class"] != player["char_class"]:
        return None, f"{name} 是{setdef['class']}的装备。"
    level = player.get("level", 1)
    if item["learn_level"] > level:
        return None, f"{name} 需要 {item['learn_level']} 级才能制造。"
    if (player.get("equipped") or {}).get(item["slot"], {}).get("name") == name:
        return None, f"你已经装备着 {name} 了。"

    fee = eco.craft["fee_by_level"][item["learn_level"]]
    if player.get("coins", 0) < fee:
        return None, f"辰不够，制造 {name} 需要 {fee} 辰。"
    needed = dict(item.get("materials") or {})
    inv = dict(player.get("inventory") or {})
    missing = {m: n - inv.get(m, 0) for m, n in needed.items() if inv.get(m, 0) < n}
    if missing:
        miss_txt = "、".join(f"{m}×{n}" for m, n in missing.items())
        return None, f"材料不够，还缺：{miss_txt}\n发 `查看装备材料 {setdef['set_name']}` 看整套需求"
    picked = []
    for m, n in needed.items():
        inv[m] -= n
        if inv[m] <= 0:
            del inv[m]
        picked.append(f"{m}×{n}")

    # 进制造队列
    queue = list(player.get("craft_queue") or [])
    minutes = eco.craft["minutes_by_level"][item["learn_level"]]
    queue.append({"name": name, "slot": item["slot"], "level": item["learn_level"],
                  "ready_at": time.time() + minutes * 60})
    store.update_player(uid, inventory=inv, coins=player.get("coins", 0) - fee, craft_queue=queue)
    return None, (f"开始制造 {name}，消耗 {'、'.join(picked)} 和 {fee} 辰。\n"
                  f"需要 {minutes} 分钟，期间可以继续闯荡，回来发 `锻造进度` 领取。")


def craft_progress(plugin, uid: str, player: dict):
    store = plugin.store
    queue = list(player.get("craft_queue") or [])
    if not queue:
        return None, "没有正在制造的装备。"
    now = time.time()
    done, waiting = [], []
    equipped = dict(player.get("equipped") or {})
    bag = _bag_items(player)
    for it in queue:
        if it["ready_at"] <= now:
            cur = equipped.get(it["slot"])
            if cur and cur.get("name") and cur["name"] != it["name"]:
                # 该部位已有别的装备，换下来的进装备栏
                _add_to_bag(bag, cur["name"], cur.get("plus", 0))
            equipped[it["slot"]] = {"name": it["name"], "plus": 0}
            done.append(it["name"])
        else:
            waiting.append(it)
    if done:
        store.update_player(uid, craft_queue=waiting, equipped=equipped, equip_bag=bag)
    lines = []
    if done:
        lines.append("已打造完成并自动装备：" + "、".join(done))
    for it in waiting:
        left = int(it["ready_at"] - now)
        lines.append(f"{it['name']}：还需 {left // 60} 分 {left % 60} 秒")
    return render_text_card("锻造进度", lines), None


def enhance(plugin, uid: str, player: dict, slot: str):
    eco, store = plugin.eco, plugin.store
    slot = slot.strip()
    if slot not in ("头", "身", "裤", "鞋"):
        return None, "用法：强化装备 头/身/裤/鞋"
    equipped = dict(player.get("equipped") or {})
    rec = equipped.get(slot)
    if not rec:
        return None, f"{slot}部还没装备。"
    plus = rec.get("plus", 0)
    if plus >= eco.enhance["max_level"]:
        return None, f"{rec['name']} 已经 +{plus}，到顶了。"
    target = plus + 1
    fee = eco.enhance["fee_by_target"][target]
    if player.get("coins", 0) < fee:
        return None, f"强化到 +{target} 需要 {fee} 辰，你只有 {player.get('coins', 0)}。"

    # 可选择消耗强化材料提升成功率（精炼石/星尘砂用第一个可用的）
    inv = dict(player.get("inventory") or {})
    used_mat, bonus, protect = None, 0.0, False
    # 优先消耗带成功率加成的材料，保护型留到最后兜底
    ordered = sorted(eco.enhance_materials.items(),
                     key=lambda kv: (kv[1].get("protect", False),
                                     -kv[1].get("bonus_rate", 0)))
    for mname, mcfg in ordered:
        if inv.get(mname, 0) > 0:
            used_mat = mname
            bonus = mcfg.get("bonus_rate", 0)
            protect = mcfg.get("protect", False)
            inv[mname] -= 1
            if inv[mname] <= 0:
                del inv[mname]
            break

    store.update_player(uid, coins=player.get("coins", 0) - fee, inventory=inv)
    cfg = eco.enhance
    base_rate = cfg["success_by_target"].get(str(target), 0.3)
    rate = min(1.0, base_rate + bonus)
    extra = f"（消耗 {used_mat}，成功率 +{bonus * 100:.0f}%）" if used_mat else ""

    if random.random() < rate:
        rec["plus"] = target
        equipped[slot] = rec
        store.update_player(uid, equipped=equipped)
        return None, f"强化成功！{rec['name']} 现在是 +{target}（成功率 {rate*100:.0f}%）。"

    # 失败：+9 有概率直接碎掉，+5 起掉一级，低于 +5 只是白花辰
    if protect:
        equipped[slot] = rec
        store.update_player(uid, equipped=equipped)
        return None, f"强化失败，但 {used_mat} 护住了装备，{rec['name']} 仍是 +{plus}{extra}。"
    if target >= cfg["fail_destroy_from"] and random.random() < cfg["destroy_chance"]:
        del equipped[slot]
        store.update_player(uid, equipped=equipped)
        return None, f"强化失败！{rec['name']} 承受不住力量，碎裂了。{fee} 辰打了水漂。"
    if target >= cfg["fail_drop_from"]:
        rec["plus"] = max(0, plus - 1)
        equipped[slot] = rec
        store.update_player(uid, equipped=equipped)
        return None, f"强化失败！{rec['name']} 掉到 +{rec['plus']}（成功率 {rate*100:.0f}%），{fee} 辰没了。"
    equipped[slot] = rec
    store.update_player(uid, equipped=equipped)
    return None, f"强化失败！{rec['name']} 保持 +{plus}（成功率 {rate*100:.0f}%），{fee} 辰没了。"


def _body_exp_need(cfg: dict, level: int) -> int:
    """从 level 升到 level+1 需要的淬体经验."""
    return int(cfg["exp_base"] * cfg["exp_growth"] ** (level - 1))


def body_train(plugin, uid: str, player: dict):
    """体修：锻炼肉体，累积淬体经验，等级提升带来永久属性."""
    eco, store = plugin.eco, plugin.store
    cfg = eco.body_training
    now = time.time()
    today = time.strftime("%Y-%m-%d")

    state = dict(player.get("body") or {})
    if state.get("date") != today:
        state = {"date": today, "times": 0, "last": 0,
                 "level": state.get("level", 1), "exp": state.get("exp", 0)}
    state.setdefault("level", 1)
    state.setdefault("exp", 0)

    left_cd = state.get("last", 0) + cfg["cooldown_minutes"] * 60 - now
    if left_cd > 0:
        return None, f"肉体还没缓过来，还需 {int(left_cd // 60)} 分 {int(left_cd % 60)} 秒。"
    if state["times"] >= cfg["max_per_day"]:
        return None, f"今日已锻炼 {cfg['max_per_day']} 次，过量伤身，明天再来。"

    fee = cfg["fee_per_train"]
    coins = player.get("coins", 0)
    if coins < fee:
        return None, f"锻炼需要 {fee} 辰（药浴），你只有 {coins}。"

    lo, hi = cfg["exp_per_train"]
    gain_exp = random.randint(lo, hi)
    old_level = state["level"]
    state["exp"] += gain_exp

    # 连续升级
    leveled = []
    while state["level"] < cfg["max_level"]:
        need = _body_exp_need(cfg, state["level"])
        if state["exp"] < need:
            break
        state["exp"] -= need
        state["level"] += 1
        leveled.append(state["level"])

    state.update(times=state["times"] + 1, last=now)

    # 属性按体修等级重算：剑士偏肉体，收益比法师高
    per_class = cfg.get("by_class") or {}
    gl = (per_class.get(player.get("char_class")) or {}).get("gain_per_level") or cfg["gain_per_level"]
    trained = {
        "attack": int(gl["attack"] * state["level"]),
        "hp": int(gl["hp"] * state["level"]),
        "defense": int(gl["defense"] * state["level"]),
    }
    store.update_player(uid, coins=coins - fee, trained=trained, body=state)

    if state["level"] >= cfg["max_level"]:
        exp_line = "体修等级：Lv.100（已达巅峰）"
        bar_line = "经验：MAX"
    else:
        need = _body_exp_need(cfg, state["level"])
        pct = state["exp"] / max(1, need)
        filled = int(pct * 10)
        bar = "█" * filled + "░" * (10 - filled)
        exp_line = f"体修等级：Lv.{state['level']}"
        bar_line = f"经验：{bar} {state['exp']}/{need}（{pct * 100:.0f}%）"
    lines = [
        "你打熬筋骨、药浴淬体。",
        f"消耗辰：{fee}",
        f"炼体经验 +{gain_exp}",
        exp_line,
        bar_line,
    ]
    if leveled:
        lines.append(f"★ 连升 {len(leveled)} 级 → Lv.{state['level']}")
    lines += [
        "",
        f"当前加成：攻击 +{trained['attack']}　气血 +{trained['hp']}　防御 +{trained['defense']}",
        f"今日已锻炼 {state['times']}/{cfg['max_per_day']} 次",
        f"下次锻炼需 {cfg['cooldown_minutes']} 分钟后",
    ]
    if leveled:
        return render_text_card("锻炼 · 淬体突破", lines,
                                accent_lines=[f"★ 连升 {len(leveled)} 级 → Lv.{state['level']}"]), None
    return render_text_card("锻炼 · 淬体", lines,
                            accent_lines=[f"炼体经验 +{gain_exp}"]), None


PAVILION_MIN_LEVEL = 6        # 剑鬼/法鬼（Lv.6）才能进
PAVILION_DAILY_COUNT = 10     # 每天刷新 10 种高级材料


def _pavilion_today() -> str:
    import time
    return time.strftime("%Y-%m-%d")


def _pavilion_stock(plugin) -> dict:
    """取今日珍宝阁货架：每天刷新一次，材料随机抽，突破/强化固定常驻."""
    import random
    eco = plugin.eco
    pav = eco.xu_pavilion
    today = _pavilion_today()
    key = f"pavilion_stock_{today}"

    stock = plugin._pavilion_cache.get(key)
    if stock is not None:
        return stock

    mats = pav.get("materials", {})
    picks = random.sample(list(mats.keys()), min(PAVILION_DAILY_COUNT, len(mats)))
    stock = {
        "materials": {n: mats[n] for n in picks},
        "breakthrough": pav.get("breakthrough", {}),
        "enhance": pav.get("enhance", {}),
    }
    plugin._pavilion_cache = {key: stock}
    return stock


def xuji_pavilion(plugin, player: dict):
    """旭无极 · 珍宝阁：等级门槛 + 每日刷新的高级货."""
    eco = plugin.eco
    level = player.get("level", 1)
    if level < PAVILION_MIN_LEVEL:
        return None, (f"旭无极抬眼看了看你：「修为不够，出去。」\n"
                      f"需 {PAVILION_MIN_LEVEL} 级（剑鬼/法鬼）才能入内，你现在 {level} 级。")
    stock = _pavilion_stock(plugin)
    lines = [f"当前辰：{player.get('coins', 0)}",
             f"【旭无极 · 珍宝阁】（今日货架 {_pavilion_today()}）",
             "高级材料每日刷新，突破/强化道具常驻", ""]
    lines.append("—— 今日高级材料 ——")
    for name, info in stock["materials"].items():
        lines.append(f"  {info.get('quality', '')} · {name}　{info['price']} 辰")
    lines.append("")
    lines.append("—— 突破道具（常驻）——")
    for name, cfg in stock["breakthrough"].items():
        lines.append(f"  · {name}　{cfg['price']} 辰　{cfg['desc']}")
    lines.append("")
    lines.append("—— 强化道具（常驻）——")
    for name, cfg in stock["enhance"].items():
        lines.append(f"  · {name}　{cfg['price']} 辰　{cfg['desc']}")
    lines.append("")
    lines.append("发送 购买 <物品名> [数量]")
    return render_text_card("旭无极 · 珍宝阁", lines), None


def buy_pavilion_item(plugin, uid: str, player: dict, raw: str):
    """珍宝阁统一购买：自动判别材料/突破/强化，每日刷新的货只有当天能买."""
    eco, store = plugin.eco, plugin.store
    raw = (raw or "").strip()
    level = player.get("level", 1)
    if level < PAVILION_MIN_LEVEL:
        return None, f"修为不足，{PAVILION_MIN_LEVEL} 级（剑鬼/法鬼）才能购买。"

    if not raw:
        return None, "用法：购买 <物品名> [数量]，先发 `珍宝阁` 看货"
    parts = raw.rsplit(" ", 1)
    name, cnt = raw, 1
    if len(parts) == 2 and parts[1].isdigit():
        name, cnt = parts[0].strip(), int(parts[1])

    stock = _pavilion_stock(plugin)
    info = (stock["materials"].get(name)
            or stock["breakthrough"].get(name)
            or stock["enhance"].get(name))
    if not info:
        return None, f"珍宝阁今天没有「{name}」（高级材料每日刷新，明天请早）。"
    price = info.get("price", 0) if isinstance(info, dict) else info
    total = price * cnt
    coins = player.get("coins", 0)
    if coins < total:
        return None, f"辰不够，{name} ×{cnt} 需要 {total} 辰，你有 {coins}。"
    inv = dict(player.get("inventory") or {})
    inv[name] = inv.get(name, 0) + cnt
    store.update_player(uid, coins=coins - total, inventory=inv)
    return None, f"购买 {name} ×{cnt}，花费 {total} 辰，剩余 {coins - total} 辰。"


def buy_breakthrough_material(plugin, uid: str, player: dict, raw: str):
    """购买突破道具."""
    eco, store = plugin.eco, plugin.store
    raw = (raw or "").strip()
    if not raw:
        lines = [f"当前辰：{player.get('coins', 0)}", "【突破道具】"]
        for name, cfg in eco.breakthrough_materials.items():
            lines.append(f"· {name}　{cfg['price']} 辰　{cfg['desc']}")
        lines.append("发送 购买突破材料 <名字> [数量]")
        return render_text_card("突破道具铺", lines), None
    parts = raw.rsplit(" ", 1)
    name, cnt = raw, 1
    if len(parts) == 2 and parts[1].isdigit():
        name, cnt = parts[0].strip(), int(parts[1])
    cfg = eco.breakthrough_materials.get(name)
    if not cfg:
        return None, f"没有叫「{name}」的突破道具，发 `购买突破材料` 看看。"
    total = cfg["price"] * cnt
    coins = player.get("coins", 0)
    if coins < total:
        return None, f"辰不够，{name} ×{cnt} 需要 {total} 辰，你有 {coins}。"
    inv = dict(player.get("inventory") or {})
    inv[name] = inv.get(name, 0) + cnt
    store.update_player(uid, coins=coins - total, inventory=inv)
    return None, f"购买 {name} ×{cnt}，花费 {total} 辰，剩余 {coins - total} 辰。"


def change_element(plugin, uid: str, player: dict):
    """万象轮回丹：转换元素（只改元素亲和，技能建议跟着换）."""
    eco, store = plugin.eco, plugin.store
    inv = dict(player.get("inventory") or {})
    name = "万象轮回丹"
    if inv.get(name, 0) <= 0:
        return None, f"背包里没有 {name}。"
    cur = player.get("element", "")
    pool = [e["name"] for e in plugin.elements if e["name"] != cur]
    if not pool:
        return None, "没有可选的元素。"
    new_el = random.choice(pool)
    inv[name] -= 1
    if inv[name] <= 0:
        del inv[name]
    store.update_player(uid, inventory=inv, element=new_el)
    skills = player.get("skills") or {}
    warn = ""
    if skills:
        warn = (f"\n注意：你已学的 {len(skills)} 个技能是「{cur}」系的，元素不匹配将无法在战斗中生效。"
                f"\n建议 `遗忘技能` 清空后，去 `技能列表` 重新学{new_el}系。")
    return None, f"万象轮转，元素亲和从「{cur}」转为「{new_el}」！{warn}"


def swap_equipment(plugin, uid: str, player: dict, raw: str):
    """换装备：穿上装备栏里已有的装备."""
    eco, store = plugin.eco, plugin.store
    raw = (raw or "").strip()
    bag = _bag_items(player)
    inv = player.get("inventory") or {}
    if not raw:
        # 列出可穿的：装备栏 + 老数据里背包里的装备件
        owned = []
        seen = set()
        for it in bag:
            key = (it["name"], it["plus"])
            if key in seen:
                continue
            seen.add(key)
            owned.append(it)
        for n, c in inv.items():
            if n in eco.item_by_name:
                owned.append({"name": n, "plus": 0})
        if not owned:
            return None, "装备栏里没有可穿的装备。去 `铁匠铺` 打造，或 `购买装备`。"
        lines = ["【可穿戴装备】"]
        for it in owned[:15]:
            tag = f" +{it['plus']}" if it.get("plus") else ""
            lines.append(f"· {it['name']}{tag}（{eco.item_by_name[it['name']][1]['set_name']}）")
        lines.append("")
        lines.append("发送 换装备 <装备名>")
        return render_text_card("换装备", lines), None

    name = raw
    if name not in eco.item_by_name:
        return None, f"没有叫「{name}」的装备。"
    item, setdef = eco.item_by_name[name]
    if setdef["class"] != player["char_class"]:
        return None, f"{name} 是{setdef['class']}的装备。"
    slot = item["slot"]
    cur = (player.get("equipped") or {}).get(slot)
    # 先找装备栏里的
    pick = None
    for i, it in enumerate(bag):
        if it["name"] == name:
            pick = i
            break
    inv = dict(inv)
    if pick is None:
        # 兼容旧数据：装备件存在材料背包里
        if inv.get(name, 0) <= 0:
            return None, f"装备栏里没有 {name}。"
        inv[name] -= 1
        if inv[name] <= 0:
            del inv[name]
        plus = 0
    else:
        plus = bag[pick]["plus"]
        bag.pop(pick)
    equipped = dict(player.get("equipped") or {})
    # 换下来的（连强化等级）进装备栏
    if cur and cur.get("name"):
        _add_to_bag(bag, cur["name"], cur.get("plus", 0))
    equipped[slot] = {"name": name, "plus": plus}
    store.update_player(uid, equipped=equipped, equip_bag=bag, inventory=inv)
    old = cur["name"] if cur else "空"
    return None, f"已换上 {name}（{slot}部位）+{plus}，换下 {old}。"


def equip_bag(plugin, player: dict):
    """装备背包：查看身上和背包里已有的装备."""
    eco = plugin.eco
    lines = [f"身上装备（{player.get('char_class')}）"]
    for slot in ("头", "身", "裤", "鞋"):
        rec = (player.get("equipped") or {}).get(slot)
        if not rec:
            lines.append(f"  {slot}：空")
            continue
        item, setdef = eco.item_by_name.get(rec["name"], ({}, {}))
        mult = 1 + eco.enhance["per_level_pct"] * rec.get("plus", 0)
        props = []
        if item.get("armor"):
            props.append(f"护甲{int(item['armor'] * mult)}")
        if item.get("attack"):
            props.append(f"攻{int(item['attack'] * mult)}")
        if item.get("magic"):
            props.append(f"法强{int(item['magic'] * mult)}")
        lines.append(f"  {slot}：{rec['name']} +{rec.get('plus', 0)}　" + "　".join(props))

    bag = _bag_items(player)
    lines.append("")
    lines.append(f"装备栏（{len(bag)} 件）")
    if not bag:
        lines.append("  无")
    else:
        for rec in bag[:15]:
            lines.append(f"  · {rec['name']} +{rec['plus']}")
        if len(bag) > 15:
            lines.append(f"  ……还有 {len(bag) - 15} 件")

    inv = player.get("inventory") or {}
    owned = [n for n, c in inv.items() if n in eco.item_by_name]
    if owned:
        lines.append("")
        lines.append(f"旧背包遗留装备（{len(owned)} 件）")
        for n in owned[:15]:
            lines.append(f"  · {n} ×{inv[n]}")
        if len(owned) > 15:
            lines.append(f"  ……还有 {len(owned) - 15} 件")
    lines.append("")
    lines.append("发 换装备 <装备名> 换上新装备（换下的会留在装备栏）")
    return render_text_card("装备背包", lines), None


def view_set_materials(plugin, player: dict, set_name: str):
    """查看某个套装每件装备所需的材料."""
    eco = plugin.eco
    set_name = (set_name or "").strip()
    if not set_name:
        # 列出本职业全部套装名
        all_sets = eco.equip.get(player["char_class"], [])
        seen, ordered = set(), []
        for y in sorted(all_sets, key=lambda z: z["level"]):
            if y["set_name"] not in seen:
                seen.add(y["set_name"])
                ordered.append((y["set_name"], y["level"]))
        lines = ["【套装列表】"]
        for sn, lv in ordered[:30]:
            lines.append(f"· {sn}（{lv} 级）")
        lines.append("")
        lines.append("发送 查看装备材料 <套装名>")
        return render_text_card("套装材料", lines), None

    want = set_name if set_name.endswith("套") else set_name + "套"
    all_sets = eco.equip.get(player["char_class"], [])
    sets = [x for x in all_sets if x["set_name"] == want]
    if not sets:
        sets = [x for x in all_sets if set_name in x["set_name"]]
    if not sets:
        return None, f"没有叫「{set_name}」的套装。发 `查看装备材料` 看全部套装。"
    sd = sets[0]
    lines = [f"{sd['set_name']}（{sd['level']} 级 · 全元素通用）", ""]
    total = {}
    for part in sd["parts"]:
        mats = part.get("materials") or {}
        mat_txt = "　".join(f"{m}×{n}" for m, n in mats.items()) or "（无需材料）"
        lines.append(f"  {part['slot']} · {part['name']}")
        lines.append(f"      {mat_txt}")
        for m, n in mats.items():
            total[m] = total.get(m, 0) + n
    lines.append("")
    lines.append("整套合计：" + "　".join(f"{m}×{n}" for m, n in total.items()))
    # 入手途径
    lv = sd["level"]
    if lv >= 5:
        hint = "高级材料来源：迷宫 60 层往后掉落，或 `珍宝阁` 找旭无极（每日刷新）"
    else:
        hint = "常规材料来源：迷宫 60 层往前掉落，或 `杂货铺` 找伍珉贤随时买"
    lines.append(hint)
    lines.append("发 制造装备 <装备名> 打造")
    return render_text_card(f"{sd['set_name']} · 材料需求", lines), None


def my_panel(plugin, player: dict):
    """个人面板：境界、辰、装备属性、套装效果."""
    eco = plugin.eco
    stats = equip_stats(eco, player)
    equipped = player.get("equipped") or {}
    lv_base = stats.get("lv_base") or {}
    trained = player.get("trained") or {}
    body_lv = (player.get("body") or {}).get("level", 1)
    lv = player.get("level", 1)
    total_hp = 200 + lv * 120 + stats.get("armor", 0) * 2 + stats.get("bonus_hp", 0)
    lines = [
        f"{player['nickname']}　{player['char_class']} Lv.{lv}",
        f"元素：{player['element']}　辰：{player.get('coins', 0)}",
        f"灵力：{player.get('spirit', 0)}　魔力：{player.get('mp', 0)}",
        "【战斗属性】",
        f"  气血：{total_hp}（基础 {lv_base.get('hp', 0)} + 体修 {trained.get('hp', 0)} + 护甲转气血 {stats.get('armor', 0) * 2}）",
        f"  攻击：{stats.get('attack', 0)}（境界 {lv_base.get('attack', 0)} + 体修 {trained.get('attack', 0)} + 装备）",
        f"  护甲：{stats.get('armor', 0)}（境界 {lv_base.get('defense', 0)} + 体修 {trained.get('defense', 0)} + 装备）",
        f"  减伤：{stats['dmg_reduce'] * 100:.0f}%　减蓝耗：{stats['mp_reduce'] * 100:.0f}%",
        f"  全元素伤害：+{stats['elem_all'] * 100:.0f}%",
        f"  体修 Lv.{body_lv}（攻 +{trained.get('attack', 0)} / 血 +{trained.get('hp', 0)} / 防 +{trained.get('defense', 0)}）",
        "【装备】",
    ]
    for slot in ("头", "身", "裤", "鞋"):
        rec = equipped.get(slot)
        if not rec:
            lines.append(f"{slot}：空")
            continue
        item = eco.item_by_name.get(rec["name"])
        if not item:
            lines.append(f"{slot}：{rec['name']}")
            continue
        base, setdef = item
        mult = 1 + eco.enhance["per_level_pct"] * rec.get("plus", 0)
        parts = [f"护甲 {int(base.get('armor', 0) * mult)}"]
        if base.get("attack"):
            parts.append(f"攻击 {int(base['attack'] * mult)}")
        if base.get("magic"):
            parts.append(f"法强 {int(base['magic'] * mult)}")
        if base.get("mp_reduce"):
            parts.append(f"减蓝 {base['mp_reduce'] * 100:.0f}%")
        if base.get("dmg_reduce"):
            parts.append(f"减伤 {base['dmg_reduce'] * 100:.0f}%")
        lines.append(f"{slot}：{rec['name']} +{rec.get('plus', 0)}　" + "　".join(parts))
    bag = _bag_items(player)
    if bag:
        lines.append(f"装备栏：{len(bag)} 件（发 装备背包 查看，换装备 可穿上）")
    if stats["sets"]:
        lines.append("【套装】")
        for sname, n in stats["sets"].items():
            if n >= 2:
                sd = eco.set_by_name.get(sname) or {}
                desc = (sd.get("bonus_4") if n >= 4 else sd.get("bonus_2") or {}).get("desc", "")
                lines.append(f"· {sname}（{n} 件）{desc}")
    return render_text_card("个人面板", lines), None
