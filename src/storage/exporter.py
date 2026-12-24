"""导出 Markdown 日报与累计 CSV。"""
from __future__ import annotations

import csv
import logging
import re
from pathlib import Path

from src.config_loader import DATA_DIR
from src.models import RadarItem

logger = logging.getLogger(__name__)

CSV_HEADERS = [
    "name",
    "link",
    "stars",
    "stars_delta",
    "one_liner_zh",
    "audience",
    "tags",
    "free_or_oss",
    "source",
    "category",
    "date",
    "score",
    "is_hidden_gem",
]

FINANCE_START = "<!-- finance-snapshot:start -->"
FINANCE_END = "<!-- finance-snapshot:end -->"

_FINANCE_BLOCK_RE = re.compile(
    re.escape(FINANCE_START) + r".*?" + re.escape(FINANCE_END),
    re.DOTALL,
)


def extract_finance_block(text: str) -> str | None:
    """若 Markdown 中含金融快照区块，返回完整区块（含起止注释）；否则 None。"""
    m = _FINANCE_BLOCK_RE.search(text or "")
    return m.group(0).strip() if m else None


def export_daily_markdown(
    items: list[RadarItem],
    day: str,
    *,
    out_dir: Path | None = None,
    degraded: bool = False,
    summary_note: str | None = None,
) -> Path:
    out_dir = out_dir or (DATA_DIR / "daily")
    out_dir.mkdir(parents=True, exist_ok=True)
    path = out_dir / f"{day}.md"
    if summary_note is None:
        # 兼容旧调用：只传 degraded 布尔值
        summary_note = "（DeepSeek 摘要已降级为规则提取）" if degraded else ""

    # 同日重跑 radar 时保留已有金融快照，避免覆盖掉 finance 区块
    preserved_finance = ""
    if path.is_file():
        try:
            old_text = path.read_text(encoding="utf-8")
            block = extract_finance_block(old_text)
            if block:
                preserved_finance = block
                logger.info("保留已有金融快照区块 (%s 字符) → 将附回日报末尾", len(block))
        except OSError as exc:
            logger.warning("读取旧日报失败，无法保留金融区块: %s", exc)

    lines: list[str] = [
        f"# Alpha-Radar 日报 {day}",
        "",
        f"> 共 {len(items)} 条新条目。" + summary_note,
        "",
    ]
    by_cat: dict[str, list[RadarItem]] = {}
    for it in items:
        by_cat.setdefault(it.category, []).append(it)

    order = [
        "github_repo",
        "github_trending",
        "hf_model",
        "hf_space",
        "hf_paper",
        "release",
        "rss",
        "hn",
    ]
    cats = [c for c in order if c in by_cat] + [c for c in by_cat if c not in order]

    for cat in cats:
        lines.append(f"## {cat}")
        lines.append("")
        for it in by_cat[cat]:
            star_bit = ""
            if it.stars is not None:
                star_bit = f" ★{it.stars}"
                if it.stars_delta is not None:
                    star_bit += f" (Δ{it.stars_delta:+d})"
            score_bit = f" · ⭐{it.score}/5" if it.score else ""
            gem_bit = " · 💎小众宝藏" if it.is_hidden_gem else ""
            lines.append(f"### [{it.title}]({it.url}){star_bit}{score_bit}{gem_bit}")
            if it.chinese_one_liner:
                lines.append(f"- **一句话**：{it.chinese_one_liner}")
            if it.audience:
                lines.append(f"- **适用**：{it.audience}")
            if it.summary and it.summary != it.chinese_one_liner:
                lines.append(f"- **摘要**：{it.summary[:300]}")
            if it.tags:
                lines.append(f"- **标签**：{', '.join(it.tags)}")
            lines.append(f"- **来源**：{it.source} · {it.free_or_oss}")
            if it.published_at:
                lines.append(f"- **日期**：{it.published_at}")
            lines.append("")

    text = "\n".join(lines) + "\n"
    if preserved_finance:
        text = text.rstrip("\n") + "\n\n" + preserved_finance + "\n"
    path.write_text(text, encoding="utf-8")
    logger.info("已写日报: %s", path)
    return path


def export_ai_projects_csv(
    items: list[RadarItem],
    day: str,
    *,
    csv_path: Path | None = None,
) -> Path:
    csv_path = csv_path or (DATA_DIR / "ai_projects.csv")
    csv_path.parent.mkdir(parents=True, exist_ok=True)
    existing_rows: list[dict[str, str]] = []
    existing_ids: set[str] = set()
    need_rewrite = False
    file_exists = csv_path.is_file()
    if file_exists:
        with csv_path.open("r", encoding="utf-8", newline="") as f:
            reader = csv.DictReader(f)
            old_fields = list(reader.fieldnames or [])
            if old_fields != CSV_HEADERS:
                need_rewrite = True
            for row in reader:
                existing_rows.append(row)
                if row.get("link"):
                    existing_ids.add(row["link"])

    new_rows = [it for it in items if it.url not in existing_ids]

    def _to_row(it: RadarItem) -> dict[str, object]:
        return {
            "name": it.title,
            "link": it.url,
            "stars": it.stars if it.stars is not None else "",
            "stars_delta": it.stars_delta if it.stars_delta is not None else "",
            "one_liner_zh": it.chinese_one_liner or it.summary[:120],
            "audience": it.audience,
            "tags": "|".join(it.tags),
            "free_or_oss": it.free_or_oss,
            "source": it.source,
            "category": it.category,
            "date": day,
            "score": it.score if it.score is not None else "",
            "is_hidden_gem": "1" if it.is_hidden_gem else "",
        }

    if need_rewrite:
        with csv_path.open("w", encoding="utf-8", newline="") as f:
            writer = csv.DictWriter(f, fieldnames=CSV_HEADERS)
            writer.writeheader()
            for r in existing_rows:
                writer.writerow({k: r.get(k, "") for k in CSV_HEADERS})
            for it in new_rows:
                writer.writerow(_to_row(it))
    else:
        with csv_path.open("a", encoding="utf-8", newline="") as f:
            writer = csv.DictWriter(f, fieldnames=CSV_HEADERS)
            if not file_exists:
                writer.writeheader()
            for it in new_rows:
                writer.writerow(_to_row(it))
    logger.info("已追加 CSV %s 行 → %s", len(new_rows), csv_path)
    return csv_path


def build_digest_text(items: list[RadarItem], day: str, *, limit: int = 10) -> str:
    """推送用精炼短文本：优先推高分精选 Top 10，并附上今日经典回味。"""
    ranked = sorted(
        items,
        key=lambda it: (
            it.score if it.score is not None else 3,
            1 if it.is_hidden_gem else 0,
            it.stars or 0,
        ),
        reverse=True,
    )
    lines = [f"Alpha-Radar {day} · 今日精选（共收录 {len(items)} 条）", ""]
    for i, it in enumerate(ranked[:limit], 1):
        one = it.chinese_one_liner or it.summary or ""
        one = one.replace("\n", " ")[:80]
        star = f" ★{it.stars}" if it.stars is not None else ""
        badge = ""
        if it.is_hidden_gem:
            badge += " 💎宝藏"
        if it.score:
            badge += f" ⭐{it.score}分"
        lines.append(f"{i}. {it.title}{star}{badge}")
        if one:
            lines.append(f"   {one}")
        lines.append(f"   {it.url}")
        lines.append("")
    if len(items) > limit:
        lines.append(f"… 另有 {len(items) - limit} 条，完整请看网页看板或 data/daily/{day}.md")

    try:
        from src.storage.classics import pick_daily_classics

        picks = pick_daily_classics(day=day)
        if picks:
            lines.append("")
            lines.append("🏛️ 今日经典回味（老牌工具 / 学习神库）")
            for p in picks:
                lines.append(f"• {p.get('name')} — {p.get('one_liner_zh')}")
                lines.append(f"  {p.get('url')}")
    except Exception as exc:  # noqa: BLE001
        logger.debug("附加今日经典回味跳过: %s", exc)

    return "\n".join(lines)


def upsert_finance_section(daily_dir: Path, day: str, section_md: str) -> Path:
    """把金融宏观快照写入日报底部；重复运行时替换旧的金融区块而不是重复追加。

    若当天日报尚不存在（例如单独运行 --mode finance），则新建一份只含金融快照的日报。
    """
    daily_dir.mkdir(parents=True, exist_ok=True)
    path = daily_dir / f"{day}.md"
    block = f"{FINANCE_START}\n{section_md.rstrip()}\n{FINANCE_END}\n"
    if path.is_file():
        text = path.read_text(encoding="utf-8")
        if FINANCE_START in text and FINANCE_END in text:
            pre = text[: text.index(FINANCE_START)]
            post = text[text.index(FINANCE_END) + len(FINANCE_END) :].lstrip("\n")
            text = pre.rstrip("\n") + "\n\n" + block + (("\n" + post) if post else "")
        else:
            text = text.rstrip("\n") + "\n\n" + block
    else:
        text = f"# Alpha-Radar 日报 {day}\n\n" + block
    path.write_text(text, encoding="utf-8")
    logger.info("已写入日报金融快照区块: %s", path)
    return path
