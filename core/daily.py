"""每日签到：连续签到叠加奖励，里程碑额外送材料."""

from __future__ import annotations

import time

from .render import render_text_card

# 奖励倍数：连续 n 天 = 1 + n × 0.1（封顶 30 天 → 4 倍）
_MULT_CAP = 30
_MULT_PER_DAY = 0.1


def _today(cfg: dict) -> str:
    """按配置的 reset_hour 判断「今天」是哪一天（凌晨几点前算前一天）."""
    reset = cfg.get("reset_hour", 5)
    return time.strftime("%Y-%m-%d", time.localtime(time.time() - reset * 3600))


def signin(plugin, uid: str, player: dict):
    store = plugin.store
    cfg = plugin.eco.signin
    today = _today(cfg)

    state = dict(player.get("signin") or {"last_day": "", "streak": 0})
    state.setdefault("last_day", "")
    state.setdefault("streak", 0)
    last = state.get("last_day") or ""
    streak = state.get("streak", 0)

    if last == today:
        lines = [
            "今天已经签到过了。",
            f"连续签到：{streak} 天",
            f"当前倍数：{1 + streak * _MULT_PER_DAY:.1f}×",
        ]
        return None, "\n".join(lines)

    # 昨天签过 → 连上；更早或第一次签 → 重新计
    if last and last != _yesterday(today):
        streak = 0
    streak += 1

    mult = 1 + min(streak, _MULT_CAP) * _MULT_PER_DAY
    coins = int(cfg["base_coins"] * mult)
    spirit = int(cfg["base_spirit"] * mult)

    lines = [
        f"连续签到第 {streak} 天（倍数 {mult:.1f}×）",
        f"获得辰：+{coins}",
        f"获得灵力：+{spirit}",
    ]
    milestone = None
    if str(streak) in cfg["streak_rewards"]:
        milestone = cfg["streak_rewards"][str(streak)]
        coins += milestone.get("coins", 0)
        lines.append(f"★ {streak} 天里程碑奖励：辰 +{milestone.get('coins', 0)}")

    inv = dict(player.get("inventory") or {})
    if milestone:
        for m, n in (milestone.get("materials") or {}).items():
            inv[m] = inv.get(m, 0) + n
            lines.append(f"　· {m} ×{n}")

    store.update_player(
        uid, coins=player.get("coins", 0) + coins,
        spirit=player.get("spirit", 0) + spirit, inventory=inv,
        signin={"last_day": today, "streak": streak},
    )

    # 下一个里程碑提示
    keys = sorted(int(k) for k in cfg["streak_rewards"])
    nxt = next((k for k in keys if k > streak), None)
    if nxt:
        lines.append(f"再签 {nxt - streak} 天有里程碑奖励")

    return render_text_card("每日签到", lines,
                            accent_lines=[f"获得辰：+{coins}"]), None


def signin_view(plugin, player: dict):
    cfg = plugin.eco.signin
    today = _today(cfg)
    state = player.get("signin") or {}
    signed = state.get("last_day") == today
    streak = state.get("streak", 0)

    lines = [
        f"连续签到：{streak} 天",
        f"当前倍数：{1 + min(streak, _MULT_CAP) * _MULT_PER_DAY:.1f}×",
        f"今日：{'已签到' if signed else '未签到'}",
        "",
        "【里程碑奖励】",
    ]
    for k in sorted(cfg["streak_rewards"], key=int):
        rw = cfg["streak_rewards"][k]
        mark = "✓" if streak >= int(k) else "·"
        mats = "、".join(f"{m}×{n}" for m, n in (rw.get("materials") or {}).items())
        lines.append(f"{mark} 连续 {k} 天　辰 +{rw.get('coins', 0)}" + (f"　{mats}" if mats else ""))
    lines.append("")
    lines.append("发 `签到` 领取今日奖励")
    return render_text_card("每日签到", lines), None


def _yesterday(day: str) -> str:
    """返回 day 的前一天（YYYY-MM-DD）."""
    ts = time.mktime(time.strptime(day, "%Y-%m-%d")) - 86400
    return time.strftime("%Y-%m-%d", time.localtime(ts))