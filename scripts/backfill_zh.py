#!/usr/bin/env python3
"""一次性补译并评分 data/ai_projects.csv 中的所有存量条目，刷新今日日报、周报与静态看板。"""
from __future__ import annotations

import csv
import logging
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))

from src.config_loader import DATA_DIR, load_env, today_str
from src.models import RadarItem
from src.storage.exporter import CSV_HEADERS, export_daily_markdown
from src.storage.weekly import write_weekly
from src.summarizer.deepseek_client import summarize_items
from src.web_builder.build_site import build_site

logging.basicConfig(
    level=logging.INFO,
    format="%(asctime)s [%(levelname)s] %(name)s: %(message)s",
    datefmt="%H:%M:%S",
)
logger = logging.getLogger("backfill-zh")


def main() -> int:
    load_env()
    import os
    csv_path = DATA_DIR / "ai_projects.csv"
    if not csv_path.is_file():
        logger.error("未找到 %s", csv_path)
        return 1

    with csv_path.open("r", encoding="utf-8", newline="") as f:
        rows = list(csv.DictReader(f))
    if not rows:
        logger.warning("CSV 为空")
        return 0

    items: list[RadarItem] = []
    dates: list[str] = []
    for idx, r in enumerate(rows):
        stars = None
        if r.get("stars"):
            try:
                stars = int(float(r["stars"]))
            except ValueError:
                pass
        delta = None
        if r.get("stars_delta"):
            try:
                delta = int(float(r["stars_delta"]))
            except ValueError:
                pass
        tags = [t for t in (r.get("tags") or "").split("|") if t]
        # 把旧简介放在 summary，清空 chinese_one_liner 以便 DeepSeek 统一出中文+评分
        items.append(
            RadarItem(
                id=f"row:{idx}",
                title=r.get("name") or "",
                url=r.get("link") or "",
                source=r.get("source") or "",
                category=r.get("category") or "misc",
                summary=r.get("one_liner_zh") or "",
                stars=stars,
                stars_delta=delta,
                tags=tags,
                free_or_oss=r.get("free_or_oss") or "unknown",
                audience=r.get("audience") or "",
                published_at=r.get("date") or "",
            )
        )
        dates.append(r.get("date") or today_str())

    os.environ["DEEPSEEK_MAX_ITEMS_PER_DAY"] = str(max(len(items), 200))
    logger.info("准备用 DeepSeek 统一补译并评分 %s 条项目…", len(items))
    status_out: dict = {}
    items, degraded = summarize_items(items, force_degrade=False, batch_size=12, status_out=status_out)
    status = status_out.get("status")
    logger.info("DeepSeek 结果: %s", status.log_text() if status else degraded)
    if status is not None and status.api_items == 0:
        logger.error("DeepSeek 未成功处理任何条目，放弃覆盖 CSV")
        return 1

    with csv_path.open("w", encoding="utf-8", newline="") as f:
        writer = csv.DictWriter(f, fieldnames=CSV_HEADERS)
        writer.writeheader()
        for it, dt in zip(items, dates):
            writer.writerow(
                {
                    "name": it.title,
                    "link": it.url,
                    "stars": it.stars if it.stars is not None else "",
                    "stars_delta": it.stars_delta if it.stars_delta is not None else "",
                    "one_liner_zh": it.chinese_one_liner,
                    "audience": it.audience,
                    "tags": "|".join(it.tags),
                    "free_or_oss": it.free_or_oss,
                    "source": it.source,
                    "category": it.category,
                    "date": dt,
                    "score": it.score if it.score is not None else "",
                    "is_hidden_gem": "1" if it.is_hidden_gem else "",
                }
            )
    logger.info("已更新 %s", csv_path)

    day = dates[-1] if dates else today_str()
    today_items = [it for it, dt in zip(items, dates) if dt == day]
    if today_items:
        export_daily_markdown(
            today_items,
            day,
            degraded=degraded,
            summary_note=status.note() if status else None,
        )
    write_weekly(dry_run=False, day=day, notify=False)
    build_site()
    logger.info("全部补译与重建完成！")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
