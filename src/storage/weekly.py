"""周报生成：只读汇总近 7 天数据，不修改 state.sqlite3。"""
from __future__ import annotations

import csv
import logging
import re
from datetime import datetime, timedelta, timezone
from pathlib import Path
from typing import Any

from src.config_loader import DATA_DIR, data_paths, today_str

logger = logging.getLogger(__name__)

_CHANGE_MD_RE = re.compile(r"^\d{4}-\d{2}-\d{2}_.+\.md$")
TZ8 = timezone(timedelta(hours=8))


def _parse_day(s: str) -> datetime | None:
    try:
        return datetime.strptime(s[:10], "%Y-%m-%d").replace(tzinfo=TZ8)
    except (TypeError, ValueError):
        return None


def _window_start(end_day: str, days: int = 7) -> str:
    end = _parse_day(end_day) or datetime.now(TZ8)
    return (end - timedelta(days=days - 1)).strftime("%Y-%m-%d")


def resolve_weekly_input(dry_run: bool) -> tuple[Path, str]:
    """周报输入数据目录：优先正式 data/；dry-run 时可回退 dry_run。

    写出目录始终由 data_paths(dry_run)['weekly'] 决定，与输入可分离。
    """
    formal = DATA_DIR
    dry = DATA_DIR / "dry_run"

    def usable(base: Path) -> bool:
        if not base.is_dir():
            return False
        daily = base / "daily"
        if daily.is_dir() and any(p.suffix == ".md" and p.stat().st_size > 0 for p in daily.iterdir()):
            return True
        csv_path = base / "ai_projects.csv"
        if csv_path.is_file() and csv_path.stat().st_size > 20:
            return True
        fin = base / "finance_history.csv"
        if fin.is_file() and fin.stat().st_size > 20:
            return True
        return False

    if usable(formal):
        return formal, "formal:data/"
    if usable(dry):
        logger.warning("正式 data/ 无可用内容，周报输入回退 data/dry_run/")
        return dry, "fallback:data/dry_run/"
    # 仍指向 formal，生成空周报骨架
    return formal, "empty:data/"


def _read_csv(path: Path) -> list[dict[str, str]]:
    if not path.is_file():
        return []
    with path.open("r", encoding="utf-8", newline="") as f:
        return list(csv.DictReader(f))


def _top5_projects(rows: list[dict[str, str]], start: str, end: str) -> list[dict[str, str]]:
    """近窗内项目：优先高星、高增速、开源/免费，去重按 link/name。"""
    scored: list[tuple[float, dict[str, str]]] = []
    seen: set[str] = set()
    # 只统计过去 7 天窗口内的行：有日期且落在窗口外的行一律排除。
    in_window: list[dict[str, str]] = []
    undated: list[dict[str, str]] = []
    for r in rows:
        day = (r.get("date") or "")[:10]
        if not day:
            undated.append(r)
        elif start <= day <= end:
            in_window.append(r)
        # else: 窗口外的旧行，排除
    # 无日期的行：仅当窗口内没有任何带日期的行时才作为兜底纳入，
    # 否则无法判断其是否属于本周，排除以免旧条目混入 Top 5。
    candidates = in_window if in_window else undated
    for r in candidates:
        key = (r.get("link") or r.get("name") or "").strip().lower()
        if not key or key in seen:
            continue
        seen.add(key)
        try:
            stars = float(r.get("stars") or 0)
        except ValueError:
            stars = 0.0
        try:
            delta = float(r.get("stars_delta") or 0)
        except ValueError:
            delta = 0.0
        cat = (r.get("category") or "").lower()
        oss = (r.get("free_or_oss") or "").lower()
        bonus = 0.0
        if cat in {"github_repo", "github_trending", "release"}:
            bonus += 50
        if "开源" in oss or "oss" in oss or "free" in oss or oss in {"是", "yes", "true", "1"}:
            bonus += 30
        if (r.get("one_liner_zh") or "").strip():
            bonus += 10
        score = stars + delta * 5 + bonus
        scored.append((score, r))
    scored.sort(key=lambda x: x[0], reverse=True)
    return [r for _, r in scored[:5]]


def _collect_changes(change_dir: Path, start: str, end: str) -> list[dict[str, str]]:
    out: list[dict[str, str]] = []
    if not change_dir.is_dir():
        return out
    for p in sorted(change_dir.iterdir(), reverse=True):
        if p.name.startswith(".") or p.name == ".gitkeep":
            continue
        if not (p.suffix == ".md" and _CHANGE_MD_RE.match(p.name)):
            continue
        day = p.name[:10]
        if day < start or day > end:
            continue
        text = p.read_text(encoding="utf-8", errors="replace")
        mid = p.name[11:-3] if len(p.name) > 14 else p.stem
        title = mid
        m = re.search(r"^#\s*变更\s*(.+)$", text, re.M)
        if m:
            title = m.group(1).strip()
        summary = ""
        sm = re.search(r"##\s*摘要\s*\n([\s\S]*?)(?:\n##|\Z)", text)
        if sm:
            summary = sm.group(1).strip().splitlines()[0][:200] if sm.group(1).strip() else ""
        out.append({"day": day, "id": mid, "title": title, "summary": summary, "file": p.name})
    return out


def _finance_review(rows: list[dict[str, str]], start: str, end: str) -> list[str]:
    lines: list[str] = []
    if not rows:
        lines.append("本周尚无 `data/finance_history.csv` 记录（daily_radar 的 finance 步骤尚未落盘）。")
        return lines
    in_window = [r for r in rows if start <= (r.get("run_date") or "")[:10] <= end]
    use = in_window or rows
    runs = sorted({(r.get("run_date") or "")[:10] for r in use if r.get("run_date")})
    last = runs[-1] if runs else ""
    latest = [r for r in use if (r.get("run_date") or "")[:10] == last]
    lines.append(f"覆盖记录日 {len(runs)} 个（{runs[0] if runs else '—'} → {last or '—'}），以下取最新日 `{last or '—'}`：")
    lines.append("")
    lines.append("| 指标 | 最新 | 日涨跌幅 | 周涨跌幅 | 数据日期 | 来源 |")
    lines.append("|---|---:|---:|---:|---|---|")

    def _pct(x: Any) -> str:
        try:
            return f"{float(x):+.2f}%"
        except (TypeError, ValueError):
            return "—"

    for r in latest:
        name = r.get("name") or r.get("id") or "—"
        if r.get("status") and r.get("status") != "ok":
            lines.append(f"| {name} | 获取失败 | — | — | — | — |")
            continue
        unit = f" {r['unit']}" if r.get("unit") else ""
        src = r.get("provider") or ""
        if str(r.get("fallback_used")).lower() in {"true", "1", "yes"}:
            src += "（fallback）"
        val = r.get("value") or "—"
        lines.append(
            f"| {name} | {val}{unit} | {_pct(r.get('change_pct'))} | "
            f"{_pct(r.get('week_change_pct'))} | {r.get('quote_date') or '—'} | {src} |"
        )
    # 周内波动摘要：取有 week_change_pct 的标的
    movers: list[tuple[float, str]] = []
    for r in latest:
        try:
            w = abs(float(r.get("week_change_pct") or 0))
        except ValueError:
            continue
        if r.get("status") and r.get("status") != "ok":
            continue
        movers.append((w, r.get("name") or r.get("id") or ""))
    movers.sort(reverse=True)
    if movers:
        lines.append("")
        names = "、".join(n for _, n in movers[:3] if n)
        lines.append(f"**周内波动较大（按 |周涨跌幅|）**：{names or '—'}")
    return lines


def _list_dailies(daily_dir: Path, start: str, end: str) -> list[Path]:
    if not daily_dir.is_dir():
        return []
    out = []
    for p in sorted(daily_dir.glob("*.md")):
        if p.stat().st_size == 0:
            continue
        day = p.stem[:10]
        if start <= day <= end:
            out.append(p)
    return out


def build_weekly_markdown(
    *,
    input_dir: Path,
    day: str,
    source_label: str,
) -> str:
    start = _window_start(day, 7)
    rows = _read_csv(input_dir / "ai_projects.csv")
    top5 = _top5_projects(rows, start, day)
    changes = _collect_changes(input_dir / "monitor_changes", start, day)
    fin_rows = _read_csv(input_dir / "finance_history.csv")
    dailies = _list_dailies(input_dir / "daily", start, day)

    lines: list[str] = [
        f"# Alpha-Radar 周报 {day}",
        "",
        f"> 覆盖窗口：{start} → {day}（含首尾共 7 天）",
        f"> 数据源：{source_label}",
        "> 本周报只读汇总，**不修改** `data/state.sqlite3`，不运行 radar / monitor。",
        "",
        "## 本周最值得试的 AI 开源 Top 5",
        "",
    ]
    if not top5:
        lines.append("近窗内暂无可用项目（`ai_projects.csv` 为空或缺失）。")
        lines.append("")
    else:
        lines.append("| # | 名称 | 星标 | Δ星 | 一句话 | 分类 | 链接 |")
        lines.append("|---:|---|---:|---:|---|---|---|")
        for i, r in enumerate(top5, 1):
            name = (r.get("name") or "—").replace("|", "/")
            stars = r.get("stars") or "—"
            delta = r.get("stars_delta") or "—"
            one = (r.get("one_liner_zh") or r.get("summary") or "—").replace("|", "/").replace("\n", " ")
            if len(one) > 80:
                one = one[:77] + "…"
            cat = r.get("category") or "—"
            link = r.get("link") or ""
            link_md = f"[打开]({link})" if link else "—"
            lines.append(f"| {i} | {name} | {stars} | {delta} | {one} | {cat} | {link_md} |")
        lines.append("")

    lines.append("## 网页变更汇总")
    lines.append("")
    if not changes:
        lines.append("本周无监控变更 Markdown（仅有基线或不在窗口内）。")
        lines.append("")
    else:
        lines.append(f"共 {len(changes)} 条变更记录：")
        lines.append("")
        for c in changes[:30]:
            sm = f" — {c['summary']}" if c.get("summary") else ""
            lines.append(f"- **{c['day']}** [{c['title']}](../monitor_changes/{c['file']}){sm}")
        if len(changes) > 30:
            lines.append(f"- … 另有 {len(changes) - 30} 条省略")
        lines.append("")

    lines.append("## 金融周度复盘")
    lines.append("")
    lines.extend(_finance_review(fin_rows, start, day))
    lines.append("")

    lines.append("## 附件索引")
    lines.append("")
    lines.append(f"- 窗口内日报：{len(dailies)} 份" + (f"（{dailies[0].name} … {dailies[-1].name}）" if dailies else ""))
    lines.append(f"- CSV 累计行：{len(rows)}")
    lines.append(f"- 监控变更（窗口内）：{len(changes)}")
    lines.append("")
    lines.append("---")
    lines.append("")
    lines.append("*由 `python -m src.main --mode weekly` 生成*")
    lines.append("")
    return "\n".join(lines)


def write_weekly(
    *,
    dry_run: bool = False,
    day: str | None = None,
    notify: bool = True,
) -> Path:
    """生成周报 Markdown。绝不打开或写入 state.sqlite3。"""
    day = day or today_str()
    paths = data_paths(dry_run=dry_run)
    input_dir, source_label = resolve_weekly_input(dry_run)
    # dry-run：即使输入来自 formal，也只写到 dry_run/weekly/
    out_dir = paths["weekly"]
    out_dir.mkdir(parents=True, exist_ok=True)
    text = build_weekly_markdown(input_dir=input_dir, day=day, source_label=source_label)
    out = out_dir / f"{day}.md"
    out.write_text(text, encoding="utf-8")
    logger.info("周报已写入 %s（输入=%s dry_run=%s）", out, source_label, dry_run)

    if notify:
        from src.notifiers.base import dispatch

        # 推送正文取前若干行，避免过长
        body_lines = text.splitlines()
        body = "\n".join(body_lines[:80])
        if len(body_lines) > 80:
            body += "\n\n…（完整见 data/weekly/）"
        results = dispatch(
            f"Alpha-Radar 周报 {day}",
            body,
            dry_run=True if dry_run else False,
            mock_all_formats=dry_run,
        )
        for r in results:
            flag = "SKIP" if r.skipped else ("OK" if r.ok else "FAIL")
            logger.info("推送[%s] %s — %s", r.channel, flag, r.message)
    return out
