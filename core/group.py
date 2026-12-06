"""同群判定：PVP 只能和本群的人打.

优先用 OneBot 实时拉群成员；拿不到再回退到 AstrBot 本地消息记录（在该群发过言的人）。
"""

from __future__ import annotations

import sqlite3
import time
from pathlib import Path

_cache: dict[str, tuple[float, set[str]]] = {}
_TTL = 600


async def _onebot_members(context, group_id: str) -> set[str]:
    try:
        pm = getattr(context, "platform_manager", None)
        for adapter in (pm.get_insts() if pm else []):
            get_client = getattr(adapter, "get_client", None)
            if not get_client:
                continue
            client = get_client()
            call = getattr(client, "call_action", None)
            if not call:
                continue
            members = await call("get_group_member_list", group_id=int(group_id))
            return {str(m.get("user_id")) for m in members or [] if m.get("user_id")}
    except Exception:
        pass
    return set()


def _db_members(group_id: str) -> set[str]:
    for parent in Path(__file__).resolve().parents:
        db = parent / "data" / "data_v4.db"
        if db.exists():
            break
    else:
        return set()
    try:
        conn = sqlite3.connect(f"file:{db}?mode=ro", uri=True, timeout=3)
        try:
            rows = conn.execute(
                "select distinct sender_id from platform_message_history where user_id like ?",
                (f"%:GroupMessage:{group_id}",),
            ).fetchall()
        finally:
            conn.close()
        return {str(r[0]) for r in rows if r[0]}
    except Exception:
        return set()


async def group_members(context, group_id: str) -> set[str]:
    now = time.time()
    hit = _cache.get(group_id)
    if hit and now - hit[0] < _TTL:
        return hit[1]
    members = await _onebot_members(context, group_id) or _db_members(group_id)
    _cache[group_id] = (now, members)
    return members
