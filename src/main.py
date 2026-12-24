"""alpha-radar 统一 CLI 入口。

用法:
  python -m src.main --mode radar [--dry-run]
  python -m src.main --mode monitor [--dry-run]
  python -m src.main --mode finance [--dry-run]
  python -m src.main --mode build [--data-dir PATH]
  python -m src.main --mode weekly [--dry-run]
"""
from __future__ import annotations

import argparse
import logging
import sys
from pathlib import Path
from typing import Sequence

from src.config_loader import data_paths, load_env, load_yaml, project_root, today_str
from src.collectors.ai_feeds import collect_feeds
from src.collectors.ai_github import collect_github
from src.models import RadarItem
from src.notifiers.base import dispatch
from src.storage.exporter import (
    build_digest_text,
    export_ai_projects_csv,
    export_daily_markdown,
    upsert_finance_section,
)
from src.storage.state_db import StateDB
from src.summarizer.deepseek_client import summarize_items

logging.basicConfig(
    level=logging.INFO,
    format="%(asctime)s [%(levelname)s] %(name)s: %(message)s",
    datefmt="%H:%M:%S",
)
logger = logging.getLogger("alpha-radar")


def _dedupe_by_id(items: list[RadarItem]) -> list[RadarItem]:
    best: dict[str, RadarItem] = {}
    for it in items:
        prev = best.get(it.id)
        if prev is None or (it.stars or 0) > (prev.stars or 0):
            best[it.id] = it
    return list(best.values())


def run_radar(*, dry_run: bool = False) -> int:
    load_env()
    root = project_root()
    day = today_str()
    paths = data_paths(dry_run=dry_run)
    logger.info(
        "=== Alpha-Radar radar 模式 === day=%s dry_run=%s root=%s data=%s",
        day,
        dry_run,
        root,
        paths["base"],
    )

    sources = load_yaml("sources.yaml")
    logger.info("开始采集 GitHub …")
    gh_items = collect_github(sources)
    logger.info("GitHub 采集 %s 条", len(gh_items))

    logger.info("开始采集 HF / HN / RSS / Releases …")
    feed_items = collect_feeds(sources)
    logger.info("Feeds 采集 %s 条", len(feed_items))

    items = _dedupe_by_id(gh_items + feed_items)
    logger.info("合并去重后 %s 条", len(items))

    db = StateDB(path=paths["db"])
    try:
        items = db.attach_star_deltas(items, day)
        fresh = db.filter_new(items, mark=False)
        logger.info("相对历史库的新条目 %s / 本轮 %s", len(fresh), len(items))
        report_items = fresh if fresh else items[:30]
        if not fresh and items:
            logger.warning(
                "今日无全新条目（可能均已收录），dry-run 仍导出本轮样本前 %s 条",
                len(report_items),
            )

        summary_status: dict = {}
        report_items, degraded = summarize_items(
            report_items, force_degrade=dry_run, status_out=summary_status
        )
        status = summary_status.get("status")
        summary_note = status.note() if status is not None else None

        md_path = export_daily_markdown(
            report_items,
            day,
            out_dir=paths["daily"],
            degraded=degraded,
            summary_note=summary_note,
        )
        csv_path = export_ai_projects_csv(report_items, day, csv_path=paths["csv"])

        title = f"Alpha-Radar 日报 {day}"
        body = build_digest_text(report_items, day)

        results = dispatch(
            title,
            body,
            dry_run=True if dry_run else False,
            mock_all_formats=dry_run,
        )
        for r in results:
            flag = "SKIP" if r.skipped else ("OK" if r.ok else "FAIL")
            logger.info("推送[%s] %s — %s", r.channel, flag, r.message)
            if dry_run and r.preview:
                preview = r.preview if len(r.preview) <= 400 else r.preview[:400] + "…"
                flat = preview.replace("\n", " | ")
                logger.info("推送[%s] 预览: %s", r.channel, flat)

        if not dry_run:
            db.mark_seen(report_items, day)

        logger.info("日报: %s", md_path)
        logger.info("CSV : %s", csv_path)
        logger.info(
            "DeepSeek: %s",
            status.log_text() if status is not None else ("降级(规则提取)" if degraded else "已调用 API"),
        )
        logger.info("样本条目数: %s", len(report_items))
        for it in report_items[:8]:
            logger.info(
                "  - %s | %s | %s",
                it.title,
                it.url,
                (it.chinese_one_liner or "")[:60],
            )
    finally:
        db.close()

    logger.info("=== radar 完成 ===")
    return 0


def run_monitor(*, dry_run: bool = False) -> int:
    load_env()
    from src.monitors.web_watcher import run_web_monitors

    paths = data_paths(dry_run=dry_run)
    logger.info(
        "=== Alpha-Radar monitor 模式 === dry_run=%s data=%s",
        dry_run,
        paths["base"],
    )
    return run_web_monitors(dry_run=dry_run, paths=paths)


def run_finance(*, dry_run: bool = False) -> int:
    """金融宏观快照 + 阈值检查。单源失败不阻断；dry-run 只写 data/dry_run/。"""
    load_env()
    from src.collectors.finance_data import (
        collect_finance,
        finance_paths,
        render_finance_markdown,
        save_snapshot_json,
        write_finance_history,
    )
    from src.monitors.threshold_watcher import check_thresholds, render_threshold_summary

    day = today_str()
    fp = finance_paths(dry_run=dry_run)
    logger.info("=== Alpha-Radar finance 模式 === day=%s dry_run=%s data=%s", day, dry_run, fp["base"])
    cfg = load_yaml("finance.yaml")
    snap = collect_finance(cfg, day)

    ok = sum(1 for q in snap.quotes if q.status == "ok")
    logger.info("金融行情：成功 %s / %s；日历来源 %s，事件 %s 条", ok, len(snap.quotes), snap.calendar_source, len(snap.events))
    for q in snap.quotes:
        if q.status != "ok":
            logger.warning("  行情失败 %s: %s", q.id, q.note)
        elif q.fallback_used:
            logger.warning("  %s 使用 fallback 源 %s（%s）", q.id, q.provider, q.note)

    write_finance_history(snap, fp["history"])
    save_snapshot_json(snap, fp["snapshot"])

    report = check_thresholds(
        snap.quotes, cfg, state_path=fp["alert_state"], dry_run=dry_run
    )
    cooldown_h = float((cfg.get("defaults") or {}).get("alert_cooldown_hours", 24))
    section = render_finance_markdown(snap, render_threshold_summary(report, cooldown_h))
    md_path = upsert_finance_section(fp["daily"], day, section)
    logger.info("日报（金融区块）: %s", md_path)
    logger.info("金融历史: %s", fp["history"])
    for line in section.splitlines():
        logger.info("  | %s", line)
    logger.info("=== finance 完成 ===")
    # 金融模块失败不应让整个流程崩溃；全部行情失败时返回非 0 以便发现
    return 0 if ok or not snap.quotes else 1


def run_build(*, data_dir: str | None = None) -> int:
    """生成 site/ 静态看板。只读数据，不修改 formal data/。"""
    from pathlib import Path

    from src.web_builder.build_site import build_site

    explicit = Path(data_dir).expanduser() if data_dir else None
    logger.info("=== Alpha-Radar build 模式 === data_dir=%s", explicit or "(auto formal→dry_run)")
    out = build_site(data_dir=explicit)
    logger.info("=== build 完成 → %s ===", out)
    return 0



def run_weekly(*, dry_run: bool = False) -> int:
    """只读汇总近 7 天 → data/weekly/YYYY-MM-DD.md；不修改 state.sqlite3。"""
    load_env()
    from src.storage.weekly import write_weekly
    from src.config_loader import data_paths

    day = today_str()
    paths = data_paths(dry_run=dry_run)
    logger.info(
        "=== Alpha-Radar weekly 模式 === day=%s dry_run=%s out=%s",
        day,
        dry_run,
        paths["weekly"],
    )
    # 故意不打开 StateDB / state.sqlite3
    out = write_weekly(dry_run=dry_run, day=day, notify=True)
    logger.info("周报: %s", out)
    logger.info("=== weekly 完成 ===")
    return 0


def run_placeholder(mode: str) -> int:
    logger.error("模式 %s 尚未实现（后续 Phase）", mode)
    return 2


def build_parser() -> argparse.ArgumentParser:
    p = argparse.ArgumentParser(prog="alpha-radar", description="AI + 金融情报雷达")
    p.add_argument(
        "--mode",
        required=True,
        choices=["radar", "monitor", "finance", "weekly", "build"],
        help="运行模式",
    )
    p.add_argument(
        "--dry-run",
        action="store_true",
        help="试运行：写入 data/dry_run/ 隔离目录；强制 DeepSeek 降级；不真正推送；不标记正式已读",
    )
    p.add_argument(
        "--data-dir",
        default=None,
        help="仅 --mode build：显式指定数据目录（默认自动选择 formal data/ 或回退 dry_run/）",
    )
    return p


def main(argv: Sequence[str] | None = None) -> int:
    args = build_parser().parse_args(list(argv) if argv is not None else None)
    if args.mode == "radar":
        return run_radar(dry_run=args.dry_run)
    if args.mode == "monitor":
        return run_monitor(dry_run=args.dry_run)
    if args.mode == "finance":
        return run_finance(dry_run=args.dry_run)
    if args.mode == "build":
        return run_build(data_dir=args.data_dir)
    if args.mode == "weekly":
        return run_weekly(dry_run=args.dry_run)
    return run_placeholder(args.mode)


if __name__ == "__main__":
    raise SystemExit(main())
