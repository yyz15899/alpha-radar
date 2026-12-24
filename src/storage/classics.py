"""经典殿堂库加载与每日轮播抽卡（只读，不修改 state.sqlite3）。"""
from __future__ import annotations

import logging
from datetime import datetime, timedelta, timezone
from typing import Any

from src.config_loader import CONFIG_DIR, load_yaml, today_str

logger = logging.getLogger(__name__)
SH_TZ = timezone(timedelta(hours=8))


def load_classics_config() -> dict[str, Any]:
    path = CONFIG_DIR / "classics.yaml"
    if not path.is_file():
        return {"version": 1, "daily_pick_count": 2, "categories": [], "items": []}
    try:
        return load_yaml("classics.yaml")
    except Exception as exc:  # noqa: BLE001
        logger.warning("读取 config/classics.yaml 失败: %s", exc)
        return {"version": 1, "daily_pick_count": 2, "categories": [], "items": []}


def pick_daily_classics(
    day: str | None = None,
    cfg: dict[str, Any] | None = None,
) -> list[dict[str, Any]]:
    """按日期稳定轮播抽取今日经典项目（优先 1 工具 + 1 学习/金融，满轮后再循环）。"""
    cfg = cfg if cfg is not None else load_classics_config()
    items = [it for it in (cfg.get("items") or []) if isinstance(it, dict) and it.get("enabled", True)]
    if not items:
        return []
    day = day or today_str()
    try:
        dt = datetime.strptime(day[:10], "%Y-%m-%d").replace(tzinfo=SH_TZ)
        ordinal = dt.toordinal()
    except ValueError:
        ordinal = datetime.now(SH_TZ).toordinal()

    count = max(1, int(cfg.get("daily_pick_count") or 2))
    tools = [it for it in items if it.get("category") == "ai_tools"]
    study = [it for it in items if it.get("category") in {"learning", "finance_learning"}]

    picks: list[dict[str, Any]] = []
    used_ids: set[str] = set()

    if count >= 2 and tools and study:
        t = tools[ordinal % len(tools)]
        s = study[ordinal % len(study)]
        picks.append(t)
        used_ids.add(str(t.get("id") or t.get("name")))
        if str(s.get("id") or s.get("name")) not in used_ids:
            picks.append(s)
            used_ids.add(str(s.get("id") or s.get("name")))

    idx = ordinal % len(items)
    for offset in range(len(items)):
        if len(picks) >= count:
            break
        cand = items[(idx + offset) % len(items)]
        cid = str(cand.get("id") or cand.get("name"))
        if cid not in used_ids:
            picks.append(cand)
            used_ids.add(cid)

    return picks


def build_classics_payload(day: str | None = None) -> dict[str, Any]:
    cfg = load_classics_config()
    cats = cfg.get("categories") or [
        {"id": "ai_tools", "label": "AI 与效率神工具"},
        {"id": "learning", "label": "AI 与编程学习宝库"},
        {"id": "finance_learning", "label": "金融投资与量化经典"},
    ]
    cat_map = {str(c.get("id")): str(c.get("label") or c.get("id")) for c in cats if isinstance(c, dict)}
    raw_items = [it for it in (cfg.get("items") or []) if isinstance(it, dict) and it.get("enabled", True)]
    items: list[dict[str, Any]] = []
    for it in raw_items:
        c = str(it.get("category") or "ai_tools")
        items.append(
            {
                "id": str(it.get("id") or it.get("name") or ""),
                "name": str(it.get("name") or ""),
                "url": str(it.get("url") or ""),
                "category": c,
                "category_label": cat_map.get(c, c),
                "one_liner_zh": str(it.get("one_liner_zh") or ""),
                "why_classic": str(it.get("why_classic") or ""),
                "getting_started": str(it.get("getting_started") or ""),
                "audience": str(it.get("audience") or ""),
                "tags": list(it.get("tags") or []),
            }
        )
    picks = pick_daily_classics(day=day, cfg=cfg)
    pick_ids = {str(p.get("id") or p.get("name")) for p in picks}
    daily_picks = [it for it in items if it["id"] in pick_ids]
    return {
        "day": day or today_str(),
        "categories": cats,
        "daily_picks": daily_picks,
        "items": items,
    }
