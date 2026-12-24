"""生成零后端静态看板（输出到 site/，供 GitHub Pages 发布）。"""
from __future__ import annotations

import csv
import json
import logging
import re
import shutil
from datetime import datetime, timedelta, timezone
from pathlib import Path
from typing import Any

from src.config_loader import DATA_DIR, project_root, today_str

logger = logging.getLogger(__name__)

TEMPLATES = Path(__file__).resolve().parent / "templates"

CAT_LABELS = {
    "github_repo": "GitHub 仓库",
    "github_trending": "GitHub 趋势",
    "hf_model": "HF 模型",
    "hf_space": "HF Space",
    "hf_paper": "HF 论文",
    "hf_dataset": "HF 数据集",
    "release": "Release",
    "rss": "RSS",
    "hn": "Hacker News",
}


def _has_usable_data(base: Path) -> bool:
    if not base.is_dir():
        return False
    daily = base / "daily"
    if daily.is_dir() and any(p.suffix == ".md" and p.stat().st_size > 0 for p in daily.iterdir()):
        return True
    csv_path = base / "ai_projects.csv"
    if csv_path.is_file() and csv_path.stat().st_size > 20:
        return True
    snap = base / "finance_snapshot.json"
    if snap.is_file() and snap.stat().st_size > 20:
        return True
    return False


def resolve_data_dir(explicit: Path | None = None) -> tuple[Path, str]:
    """优先正式 data/；否则回退 data/dry_run/。不修改任何数据。"""
    if explicit is not None:
        p = explicit.resolve()
        return p, f"explicit:{p}"
    formal = DATA_DIR
    dry = DATA_DIR / "dry_run"
    if _has_usable_data(formal):
        return formal, "formal:data/"
    if _has_usable_data(dry):
        logger.warning("正式 data/ 无可用内容，回退使用 data/dry_run/")
        return dry, "fallback:data/dry_run/"
    logger.warning("正式与 dry_run 均无可用数据，仍以 data/ 为输入（站点可能为空）")
    return formal, "empty:data/"


def _read_csv_rows(path: Path) -> list[dict[str, str]]:
    if not path.is_file():
        return []
    with path.open("r", encoding="utf-8", newline="") as f:
        return list(csv.DictReader(f))


def _load_projects(data_dir: Path) -> list[dict[str, Any]]:
    rows = _read_csv_rows(data_dir / "ai_projects.csv")
    out: list[dict[str, Any]] = []
    for r in rows:
        tags_raw = (r.get("tags") or "").strip()
        tags = [t for t in tags_raw.split("|") if t] if tags_raw else []
        stars = r.get("stars") or ""
        try:
            stars_n = int(float(stars)) if stars not in ("", None) else None
        except ValueError:
            stars_n = None
        raw_score = r.get("score") or ""
        try:
            score_n = int(float(raw_score)) if raw_score not in ("", None) else None
        except ValueError:
            score_n = None
        gem_flag = str(r.get("is_hidden_gem") or "").strip().lower() in {"1", "true", "yes"}
        if not gem_flag and score_n is not None and score_n >= 4 and stars_n is not None and 50 <= stars_n <= 2500:
            gem_flag = True
        out.append(
            {
                "name": r.get("name") or "",
                "link": r.get("link") or "",
                "stars": stars_n,
                "stars_delta": r.get("stars_delta") or "",
                "one_liner_zh": r.get("one_liner_zh") or "",
                "audience": r.get("audience") or "",
                "tags": tags,
                "free_or_oss": r.get("free_or_oss") or "",
                "source": r.get("source") or "",
                "category": r.get("category") or "",
                "category_label": CAT_LABELS.get(r.get("category") or "", r.get("category") or ""),
                "date": r.get("date") or "",
                "score": score_n,
                "is_hidden_gem": gem_flag,
            }
        )
    return out


def _load_finance(data_dir: Path) -> dict[str, Any]:
    snap_path = data_dir / "finance_snapshot.json"
    snap: dict[str, Any] = {}
    if snap_path.is_file():
        try:
            snap = json.loads(snap_path.read_text(encoding="utf-8"))
        except json.JSONDecodeError as exc:
            logger.warning("finance_snapshot.json 解析失败: %s", exc)
    history = _read_csv_rows(data_dir / "finance_history.csv")
    return {"snapshot": snap, "history": history}


_CHANGE_MD_RE = re.compile(r"^\d{4}-\d{2}-\d{2}_.+\.md$")


def _extract_at(text: str) -> str:
    m = re.search(r"-\s*at:\s*(.+)", text)
    return m.group(1).strip() if m else ""


def _load_changes(data_dir: Path) -> list[dict[str, Any]]:
    change_dir = data_dir / "monitor_changes"
    items: list[dict[str, Any]] = []
    if not change_dir.is_dir():
        return items
    for p in sorted(change_dir.iterdir(), key=lambda x: x.name, reverse=True):
        if p.name.startswith(".") or p.name == ".gitkeep":
            continue
        if p.suffix == ".md" and _CHANGE_MD_RE.match(p.name):
            text = p.read_text(encoding="utf-8", errors="replace")
            day = p.name[:10]
            mid = p.name[11:-3] if len(p.name) > 14 else p.stem
            title = mid
            m = re.search(r"^#\s*变更\s*(.+)$", text, re.M)
            if m:
                title = m.group(1).strip()
            summary = ""
            sm = re.search(r"##\s*摘要\s*\n([\s\S]*?)(?:\n##|\Z)", text)
            if sm:
                summary = sm.group(1).strip()[:500]
            items.append(
                {
                    "kind": "change",
                    "id": mid,
                    "title": title,
                    "day": day,
                    "file": p.name,
                    "summary": summary,
                    "body": text[:4000],
                    "at": _extract_at(text) or day,
                }
            )
        elif p.name.endswith(".baseline.txt"):
            mid = p.name[: -len(".baseline.txt")]
            excerpt = p.read_text(encoding="utf-8", errors="replace")[:400]
            mtime = datetime.fromtimestamp(p.stat().st_mtime, tz=timezone(timedelta(hours=8)))
            items.append(
                {
                    "kind": "baseline",
                    "id": mid,
                    "title": f"{mid}（基线）",
                    "day": mtime.strftime("%Y-%m-%d"),
                    "file": p.name,
                    "summary": "首次/当前基线快照（尚无变更告警记录）",
                    "body": excerpt,
                    "at": mtime.strftime("%Y-%m-%d %H:%M:%S +08"),
                }
            )
    changed_ids = {i["id"] for i in items if i["kind"] == "change"}
    items = [i for i in items if not (i["kind"] == "baseline" and i["id"] in changed_ids)]
    items.sort(key=lambda x: (x.get("at") or "", x.get("file") or ""), reverse=True)
    return items


def _load_daily_files(data_dir: Path) -> list[dict[str, Any]]:
    daily_dir = data_dir / "daily"
    out: list[dict[str, Any]] = []
    if not daily_dir.is_dir():
        return out
    for p in sorted(daily_dir.glob("*.md"), reverse=True):
        if p.stat().st_size == 0:
            continue
        text = p.read_text(encoding="utf-8", errors="replace")
        out.append({"date": p.stem, "file": p.name, "markdown": text, "size": p.stat().st_size})
    return out


def _load_weekly_files(data_dir: Path) -> list[dict[str, Any]]:
    weekly_dir = data_dir / "weekly"
    out: list[dict[str, Any]] = []
    if not weekly_dir.is_dir():
        return out
    for p in sorted(weekly_dir.glob("*.md"), reverse=True):
        if p.stat().st_size == 0 or p.name == ".gitkeep":
            continue
        text = p.read_text(encoding="utf-8", errors="replace")
        out.append(
            {
                "date": p.stem,
                "file": p.name,
                "markdown": text,
                "size": p.stat().st_size,
                "kind": "weekly",
            }
        )
    return out


def _now_label() -> str:
    return datetime.now(timezone(timedelta(hours=8))).strftime("%Y-%m-%d %H:%M:%S Asia/Shanghai")


def build_site(
    *,
    data_dir: Path | None = None,
    out_dir: Path | None = None,
) -> Path:
    """读取 data（或 dry_run 回退），生成 site/ 静态文件。不修改输入数据。"""
    root = project_root()
    src_dir, source_label = resolve_data_dir(data_dir)
    dest = out_dir or (root / "site")
    if dest.exists():
        shutil.rmtree(dest)
    (dest / "data").mkdir(parents=True)
    (dest / "assets").mkdir(parents=True)

    projects = _load_projects(src_dir)
    finance = _load_finance(src_dir)
    changes = _load_changes(src_dir)
    dailies = _load_daily_files(src_dir)
    weeklies = _load_weekly_files(src_dir)

    categories = sorted({p["category"] for p in projects if p.get("category")})
    all_tags: set[str] = set()
    for p in projects:
        all_tags.update(p.get("tags") or [])

    meta = {
        "built_at": _now_label(),
        "data_source": source_label,
        "data_dir": str(src_dir),
        "project_count": len(projects),
        "change_count": len(changes),
        "daily_count": len(dailies),
        "weekly_count": len(weeklies),
        "categories": categories,
        "category_labels": {c: CAT_LABELS.get(c, c) for c in categories},
        "tags": sorted(all_tags)[:80],
        "latest_daily": dailies[0]["date"] if dailies else None,
        "today": today_str(),
    }

    def dump(name: str, obj: Any) -> None:
        (dest / "data" / name).write_text(
            json.dumps(obj, ensure_ascii=False, indent=2 if name.endswith("meta.json") or name.endswith("index.json") else None),
            encoding="utf-8",
        )

    from src.storage.classics import build_classics_payload

    classics = build_classics_payload(day=today_str())
    (dest / "data" / "meta.json").write_text(json.dumps(meta, ensure_ascii=False, indent=2), encoding="utf-8")
    (dest / "data" / "projects.json").write_text(json.dumps(projects, ensure_ascii=False), encoding="utf-8")
    (dest / "data" / "finance.json").write_text(json.dumps(finance, ensure_ascii=False), encoding="utf-8")
    (dest / "data" / "changes.json").write_text(json.dumps(changes, ensure_ascii=False), encoding="utf-8")
    (dest / "data" / "classics.json").write_text(json.dumps(classics, ensure_ascii=False), encoding="utf-8")
    (dest / "data" / "daily_index.json").write_text(
        json.dumps([{"date": d["date"], "file": d["file"], "size": d["size"], "kind": "daily"} for d in dailies], ensure_ascii=False, indent=2),
        encoding="utf-8",
    )
    (dest / "data" / "weekly_index.json").write_text(
        json.dumps([{"date": w["date"], "file": w["file"], "size": w["size"], "kind": "weekly"} for w in weeklies], ensure_ascii=False, indent=2),
        encoding="utf-8",
    )
    daily_out = dest / "data" / "daily"
    daily_out.mkdir(exist_ok=True)
    for d in dailies:
        (daily_out / f"{d['date']}.md").write_text(d["markdown"], encoding="utf-8")
    weekly_out = dest / "data" / "weekly"
    weekly_out.mkdir(exist_ok=True)
    for w in weeklies:
        (weekly_out / f"{w['date']}.md").write_text(w["markdown"], encoding="utf-8")

    for name in ("ai_projects.csv", "finance_history.csv"):
        src = src_dir / name
        if src.is_file():
            shutil.copy2(src, dest / "data" / name)
        else:
            (dest / "data" / name).write_text("", encoding="utf-8")

    for fname, dest_name in (
        ("index.html", "index.html"),
        ("style.css", "assets/style.css"),
        ("app.js", "assets/app.js"),
    ):
        src = TEMPLATES / fname
        if not src.is_file():
            raise FileNotFoundError(f"缺少模板: {src}")
        target = dest / dest_name
        target.parent.mkdir(parents=True, exist_ok=True)
        shutil.copy2(src, target)

    logger.info(
        "看板已生成 → %s | 数据源=%s | 项目=%s | 变更=%s | 日报=%s | 周报=%s",
        dest,
        source_label,
        len(projects),
        len(changes),
        len(dailies),
        len(weeklies),
    )
    print(
        f"[build] out={dest} source={source_label} "
        f"projects={len(projects)} changes={len(changes)} dailies={len(dailies)} weeklies={len(weeklies)}"
    )
    return dest


if __name__ == "__main__":
    logging.basicConfig(level=logging.INFO)
    build_site()
