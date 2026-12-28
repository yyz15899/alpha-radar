"""网页 / Changelog / Pricing / Feed 变更检测。

- 优先 markdown_url（DeepSeek / xAI）
- httpx + BeautifulSoup；Playwright 仅可选回退（非硬依赖）
- 首次运行只建基线；后续实质变化才告警
- 忽略相对时间、导航/页脚/促销卡、Cookie 标签和定价页地区货币席位价；提取规则升级时静默重建基线
- dry-run：写入隔离目录、不真正推送
"""
from __future__ import annotations

import hashlib
import html as html_lib
import json
import logging
import os
import re
from dataclasses import dataclass, field
from datetime import datetime, timezone
from pathlib import Path
from typing import Any
from urllib.parse import urlparse

from src.config_loader import data_paths, load_yaml, project_root, today_str
from src.http_util import request_text
from src.notifiers.base import dispatch
from src.storage.state_db import StateDB

logger = logging.getLogger(__name__)

_SCRIPT_STYLE_RE = re.compile(r"(?is)<(script|style|noscript|svg)[^>]*>.*?</\1>")
_TAG_RE = re.compile(r"(?s)<[^>]+>")
_WS_RE = re.compile(r"[ \t\f\r]+")
_BLANK_RE = re.compile(r"\n{3,}")
# 提取/归一化规则版本。变更后旧快照只重建基线、不告警，避免规则升级本身触发误报。
EXTRACT_VERSION = 3
# 常见噪音：Unix 毫秒时间戳、Cloudflare Ray ID、长随机 hex
_DEFAULT_IGNORE = [
    r"\b\d{10,13}\b",
    r"(?i)Ray ID:\s*[0-9a-f]+",
    r"(?i)cf-ray[:\s]+[0-9a-f-]+",
    r"(?i)nonce=[\"']?[0-9a-zA-Z_-]+",
    r"(?i)build[_-]?id[\"'\s:=]+[0-9a-zA-Z_-]+",
]
# Help Center 等页面的相对时间会随抓取时刻变化，例如 "Updated: 15 hours ago"
_RELATIVE_TIME_RES = [
    re.compile(
        r"(?i)\b(?:updated|edited|published|posted|modified)\s*:?\s*"
        r"(?:just now|yesterday|"
        r"(?:\d+|an?)\s+(?:seconds?|minutes?|hours?|days?|weeks?|months?|years?)\s+ago)"
    ),
    re.compile(
        r"(?im)^\s*(?:just now|"
        r"(?:\d+|an?)\s+(?:seconds?|minutes?|hours?|days?|weeks?|months?|years?)\s+ago)\s*$"
    ),
    re.compile(
        r"(?i)(?:更新于|更新於|发布于|發布於)\s*"
        r"(?:刚刚|剛剛|\d+\s*(?:秒|分钟|分鐘|小时|小時|天|周|週|个月|個月|年)前)"
    ),
]
# Cookie / privacy 横幅文案会随地区或 CMP 状态在两种标签间切换
_COOKIE_LABEL_RE = re.compile(
    r"(?im)^\s*(?:Your privacy choices|Manage Cookies|Cookie settings|Privacy choices)\s*$"
)
# ChatGPT 席位月费会随 GitHub Actions runner 地区显示 USD / CAD / JPY 等，
# 但 API 的 `$x / 1M tokens` 单价保持美元，不能按“所有货币行”一刀切。
_CURRENCY_AMOUNT = (
    r"(?:US\$|CA\$|AU\$|NZ\$|HK\$|SG\$|A\$|S\$|R\$|\$|¥|€|£|₹|₩)"
    r"\s*\d{1,3}(?:,\d{3})*(?:\.\d+)?"
)
_SEAT_PRICE_LINE_RES = [
    re.compile(rf"^\s*{_CURRENCY_AMOUNT}\s*$"),
    re.compile(
        rf"^\s*{_CURRENCY_AMOUNT}/month if billed annually\.\s+"
        rf"{_CURRENCY_AMOUNT}/month if billed monthly\.?\s*$",
        re.I,
    ),
]
_CHROME_TAGS = ("nav", "footer", "aside")
_CHROME_ROLE_SELECTORS = (
    "[role='navigation']",
    "[role='banner']",
    "[role='contentinfo']",
    "[role='complementary']",
)


@dataclass
class MonitorResult:
    monitor_id: str
    name: str
    status: str  # baseline | unchanged | changed | skipped | error
    url_used: str = ""
    content_hash: str = ""
    message: str = ""
    diff_excerpt: str = ""
    summary: str = ""


@dataclass
class FetchOutcome:
    text: str
    url_used: str
    kind: str  # markdown | html | feed | raw
    error: str = ""


def _now_iso() -> str:
    return datetime.now(timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ")


def _enabled_id_filter() -> set[str] | None:
    raw = (os.environ.get("ALPHA_RADAR_MONITOR_IDS") or "").strip()
    if not raw:
        return None
    return {x.strip() for x in raw.split(",") if x.strip()}


def _force_enable_ids() -> set[str]:
    raw = (os.environ.get("ALPHA_RADAR_MONITOR_FORCE") or "").strip()
    if not raw:
        return set()
    return {x.strip() for x in raw.split(",") if x.strip()}


def _compile_ignores(patterns: list[str]) -> list[re.Pattern[str]]:
    out: list[re.Pattern[str]] = []
    for p in patterns:
        try:
            out.append(re.compile(p))
        except re.error as e:
            logger.warning("忽略正则无效 %r: %s", p, e)
    return out


def normalize_text(
    text: str,
    ignore_patterns: list[re.Pattern[str]],
    *,
    kind: str = "",
    drop_seat_prices: bool = False,
) -> str:
    """降噪：去脚本样式、压空白、抹时间戳/随机 token。

    kind="raw"（extract: raw_embedded）时，text 已由 _extract_raw_embedded()
    从 <script>/<noscript> 嵌入数据中提取成纯文本，这里不再剥离脚本，
    避免把 Gemini 放在 <noscript> 里的 Markdown 正文误删。

    drop_seat_prices=True 时去掉随 runner 地区变化的 ChatGPT 席位月费行，
    保留 `$x / 1M tokens` 这类 API 单价。
    """
    t = text or ""
    if kind != "raw":
        t = _SCRIPT_STYLE_RE.sub(" ", t)
    # 若仍含大量标签，剥掉
    if "<" in t and ">" in t and t.count("<") > 3:
        try:
            from bs4 import BeautifulSoup

            t = BeautifulSoup(t, "lxml").get_text("\n", strip=True)
        except Exception:  # noqa: BLE001
            t = _TAG_RE.sub(" ", t)
    t = _strip_relative_times(t)
    t = _strip_cookie_labels(t)
    if drop_seat_prices:
        t = _strip_subscription_seat_prices(t)
    for pat in ignore_patterns:
        t = pat.sub(" ", t)
    t = _WS_RE.sub(" ", t)
    t = _BLANK_RE.sub("\n\n", t)
    t = t.strip()
    if kind == "raw":
        # Next.js Flight 分块的先后顺序在不同请求间可能不同（实测 openai.com 定价页
        # 同一内容会给出两种行序），按行排序后再比较，避免顺序抖动造成误报。
        t = "\n".join(sorted(ln.strip() for ln in t.splitlines() if ln.strip()))
    return t


def content_hash(normalized: str) -> str:
    return hashlib.sha256(normalized.encode("utf-8")).hexdigest()


def _strip_relative_times(text: str) -> str:
    """抹掉随抓取时刻漂移的相对时间，保留正文里的普通时长表述。"""
    t = text or ""
    for pat in _RELATIVE_TIME_RES:
        t = pat.sub(" ", t)
    return t


def _strip_cookie_labels(text: str) -> str:
    """去掉 Cookie / privacy 横幅的整行标签，避免 Your privacy choices ↔ Manage Cookies 误报。"""
    return _COOKIE_LABEL_RE.sub(" ", text or "")


def _strip_subscription_seat_prices(text: str) -> str:
    """去掉本地化 ChatGPT 席位月费行，保留 API token / 分钟单价。"""
    kept: list[str] = []
    for ln in (text or "").splitlines():
        raw = ln.strip()
        if raw and any(pat.match(raw) for pat in _SEAT_PRICE_LINE_RES):
            continue
        kept.append(ln)
    return "\n".join(kept)


def _strip_page_chrome(soup: Any) -> None:
    """去掉站点导航 / 页脚 / 侧栏等易抖动外壳，保留 main/article 内正文。"""
    for tag in soup(list(_CHROME_TAGS)):
        tag.decompose()
    # 页面级 header（Claude 促销卡、Products 菜单）去掉；article/main 内 header 保留
    for tag in list(soup.find_all("header")):
        if tag.find_parent(["article", "main"]) is None:
            tag.decompose()
    for sel in _CHROME_ROLE_SELECTORS:
        for tag in list(soup.select(sel)):
            if tag.name in {"main", "article", "body", "html"}:
                continue
            if tag.find_parent(["main", "article"]) is not None and tag.name not in {
                "nav",
                "footer",
                "aside",
                "header",
            }:
                continue
            tag.decompose()


def _read_local(url: str) -> str:
    """支持 file:///path 或相对项目根的本地路径。"""
    if url.startswith("file:"):
        parsed = urlparse(url)
        path = Path(parsed.path)
        return path.read_text(encoding="utf-8")
    path = Path(url)
    if not path.is_file():
        path = project_root() / url
    if path.is_file():
        return path.read_text(encoding="utf-8")
    raise FileNotFoundError(url)


def _extract_html(raw: str, selector: str = "", *, strip_chrome: bool = True) -> str:
    try:
        from bs4 import BeautifulSoup

        soup = BeautifulSoup(raw, "lxml")
        for tag in soup(["script", "style", "noscript", "svg"]):
            tag.decompose()
        # 只去掉明确的广告块。不要用 [class*='ad'] / [id*='ad']：
        # 它会误删 header / heading / padding / shadow / markdown / badge 等正常节点。
        for tag in soup.select(
            ".advertisement, .advertisements, .ads, .adsbygoogle, .ad-banner, .ad-container, .ad-slot"
        ):
            tag.decompose()
        if strip_chrome:
            _strip_page_chrome(soup)
        node = soup
        if selector:
            found = soup.select_one(selector)
            if found is not None:
                node = found
            else:
                logger.warning("选择器未命中 %s，回退全文", selector)
        return node.get_text("\n", strip=True)
    except Exception as e:  # noqa: BLE001
        logger.warning("BeautifulSoup 解析失败，回退正则: %s", e)
        return _TAG_RE.sub(" ", raw)


def _extract_feed(raw: str) -> str:
    import feedparser

    parsed = feedparser.parse(raw)
    lines: list[str] = []
    for entry in list(parsed.entries)[:30]:
        title = (getattr(entry, "title", None) or "").strip()
        link = (getattr(entry, "link", None) or "").strip()
        updated = (
            getattr(entry, "updated", None)
            or getattr(entry, "published", None)
            or ""
        )
        lines.append(f"{title}\n{link}\n{updated}")
    if not lines and getattr(parsed, "feed", None):
        lines.append(str(getattr(parsed.feed, "title", "") or ""))
    return "\n---\n".join(lines)


# Gemini / AI Studio：正文 Markdown 放在 <noscript><pre> 中（页面靠 JS 渲染）
_NOSCRIPT_RE = re.compile(r"(?is)<noscript\b[^>]*>(.*?)</noscript>")
# Next.js App Router（openai.com）：页面数据以 self.__next_f.push([1,"..."]) 分块嵌入
_NEXT_F_RE = re.compile(
    r'''self\.__next_f\.push\(\[\s*\d+\s*,\s*("(?:[^"\\]|\\.)*")\s*\]\)''',
    re.S,
)
# Flight 数据中的可读文本字段
_FLIGHT_TEXT_RE = re.compile(
    r'"(?:children|current|previous|label|title|description|alt|caption|text)"\s*:\s*"((?:[^"\\]|\\.)*)"'
)
_NOISE_TEXT_RE = re.compile(
    r"^(?:\$[\w@]*|\s*|[.\u2060]|\d{1,3}|/(?:_next|cdn)/.*|.*\.(?:js|css|woff2?))$"
)


def _clean_lines(text: str) -> list[str]:
    out: list[str] = []
    for ln in (text or "").splitlines():
        ln = _WS_RE.sub(" ", ln).strip()
        if ln:
            out.append(ln)
    return out


def _noscript_markdown(raw: str) -> list[str]:
    """提取 <noscript> 中的正文（Gemini 页面是转义后的 Markdown）。"""
    lines: list[str] = []
    for block in _NOSCRIPT_RE.findall(raw or ""):
        if "googletagmanager" in block and len(block) < 600:
            continue
        txt = html_lib.unescape(block)
        # Markdown 内可能带 <table> 等 HTML，转成文本保留单元格
        if "<" in txt and ">" in txt:
            try:
                from bs4 import BeautifulSoup

                txt = BeautifulSoup(txt, "lxml").get_text("\n", strip=True)
            except Exception:  # noqa: BLE001
                txt = _TAG_RE.sub(" ", txt)
        got = _clean_lines(txt)
        if sum(len(x) for x in got) >= 200:
            lines.extend(got)
    return lines


def _next_flight_text(raw: str) -> list[str]:
    """解码 Next.js Flight 数据，按出现顺序提取标题/价格等可读文本。"""
    chunks: list[str] = []
    for lit in _NEXT_F_RE.findall(raw or ""):
        try:
            chunks.append(json.loads(lit))
        except Exception:  # noqa: BLE001
            continue
    if not chunks:
        return []
    flight = "".join(chunks)
    lines: list[str] = []
    for m in _FLIGHT_TEXT_RE.finditer(flight):
        try:
            val = json.loads('"' + m.group(1) + '"')
        except Exception:  # noqa: BLE001
            val = m.group(1)
        val = val.replace("$$", "$")  # Flight 中 $$ 表示字面量 $
        for ln in _clean_lines(val):
            if _NOISE_TEXT_RE.match(ln):
                continue
            lines.append(ln)
    return lines


def _extract_raw_embedded(raw: str, *, strip_chrome: bool = True) -> str:
    """extract: raw_embedded —— 正文/价格嵌在 <script>/<noscript> 里的页面。

    返回纯文本（不含标签），包含：
      1) 可见 HTML 文本；
      2) <noscript> 中的 Markdown 正文（Gemini changelog / pricing）；
      3) Next.js Flight 脚本数据中的标题与价格（openai.com/api/pricing）。
    三者都没有实质内容时，退回原始 HTML 去标签。
    """
    visible = _extract_html(raw, strip_chrome=strip_chrome)
    embedded = _noscript_markdown(raw) + _next_flight_text(raw)
    parts: list[str] = []
    if visible.strip():
        parts.append(visible.strip())
    if embedded:
        parts.append("[embedded]")
        parts.extend(embedded)
    if not parts:
        return html_lib.unescape(_TAG_RE.sub(" ", _SCRIPT_STYLE_RE.sub(" ", raw or "")))
    return "\n".join(parts)


def fetch_monitor(
    mon: dict[str, Any],
    *,
    timeout: float,
    retries: int,
    ua: str,
) -> FetchOutcome:
    """优先 markdown_url，再 url；支持 file:// 本地夹具。"""
    extract = (mon.get("extract") or "html_text").lower()
    selector = (mon.get("selector") or "").strip()
    strip_chrome = bool(mon.get("strip_chrome", True))
    candidates: list[tuple[str, str]] = []
    md = (mon.get("markdown_url") or "").strip()
    url = (mon.get("url") or "").strip()
    if md:
        candidates.append((md, "markdown"))
    if url:
        kind = "feed" if extract == "feed" else ("raw" if extract == "raw_embedded" else "html")
        candidates.append((url, kind))
    if not candidates:
        return FetchOutcome("", "", "", error="无 url/markdown_url")

    headers = {
        "User-Agent": ua,
        "Accept": "text/markdown, text/html, application/xhtml+xml, application/xml, application/rss+xml, */*;q=0.8",
    }
    last_err = ""
    for candidate, kind in candidates:
        try:
            local_candidate = candidate.startswith("file:") or Path(candidate).is_file() or (project_root() / candidate).is_file()
            if local_candidate:
                raw = _read_local(candidate)
            else:
                raw = request_text(
                    "GET",
                    candidate,
                    headers=headers,
                    timeout=timeout,
                    max_retries=retries,
                )
            if kind == "markdown":
                text = raw
            elif kind == "feed" or extract == "feed":
                text = _extract_feed(raw)
                kind = "feed"
            elif extract == "raw_embedded" or kind == "raw":
                text = _extract_raw_embedded(raw, strip_chrome=strip_chrome)
                kind = "raw"
            else:
                text = _extract_html(raw, selector=selector, strip_chrome=strip_chrome)
                kind = "html"
            if not (text or "").strip():
                last_err = f"空内容: {candidate}"
                logger.warning(last_err)
                continue
            return FetchOutcome(text=text, url_used=candidate, kind=kind)
        except Exception as e:  # noqa: BLE001
            last_err = f"{candidate}: {e}"
            logger.warning("抓取失败，尝试下一候选: %s", last_err)
            continue
    return FetchOutcome("", "", "", error=last_err or "全部候选失败")


def _simple_diff(old: str, new: str, *, limit: int = 800) -> str:
    """轻量行级差异摘要（不引入 difflib 噪音过多的 unified 全文）。"""
    old_lines = [ln for ln in old.splitlines() if ln.strip()]
    new_lines = [ln for ln in new.splitlines() if ln.strip()]
    old_set = set(old_lines)
    new_set = set(new_lines)
    added = [ln for ln in new_lines if ln not in old_set][:12]
    removed = [ln for ln in old_lines if ln not in new_set][:12]
    parts: list[str] = []
    if added:
        parts.append("新增片段:")
        parts.extend(f"  + {ln[:160]}" for ln in added)
    if removed:
        parts.append("消失片段:")
        parts.extend(f"  - {ln[:160]}" for ln in removed)
    if not parts:
        parts.append("(哈希变化但行级差异不明显，可能是空白/噪声)")
    text = "\n".join(parts)
    return text[:limit]


def _optional_change_summary(name: str, diff: str, *, dry_run: bool) -> str:
    """变更摘要：dry-run / 无 Key 时用规则摘要，不强制花 DeepSeek 额度。"""
    if dry_run or not (os.environ.get("DEEPSEEK_API_KEY") or "").strip():
        first = diff.splitlines()[:6]
        return f"{name} 页面内容发生变化。\n" + "\n".join(first)
    # 有 Key 且非 dry-run：仍优先规则摘要，避免 Phase 2 验收烧额度；
    # 真正调用留给正式上线后按需打开（环境变量 ALPHA_RADAR_SUMMARIZE_DIFF=1）
    if (os.environ.get("ALPHA_RADAR_SUMMARIZE_DIFF") or "").strip() not in {
        "1",
        "true",
        "yes",
    }:
        first = diff.splitlines()[:8]
        return f"{name} 检测到实质变更。\n" + "\n".join(first)
    try:
        from src.summarizer.deepseek_client import normalize_chat_completions_url
        from src.config_loader import deepseek_settings
        import httpx

        settings = deepseek_settings()
        url = normalize_chat_completions_url(str(settings["base_url"]))
        prompt = (
            f"用中文两句话概括网页「{name}」的变更要点，不要客套：\n{diff[:1500]}"
        )
        with httpx.Client(timeout=float(settings["timeout"])) as client:
            resp = client.post(
                url,
                headers={
                    "Authorization": f"Bearer {settings['api_key']}",
                    "Content-Type": "application/json",
                },
                json={
                    "model": settings["model"],
                    "temperature": 0.2,
                    "max_tokens": 200,
                    "messages": [{"role": "user", "content": prompt}],
                },
            )
            resp.raise_for_status()
            return str(resp.json()["choices"][0]["message"]["content"]).strip()
    except Exception as e:  # noqa: BLE001
        logger.warning("变更 DeepSeek 摘要失败，回退规则: %s", e)
        return f"{name} 检测到实质变更。\n{diff[:400]}"


def _keyword_gate(text: str, keyword: str) -> bool:
    """若配置了 keyword，仅当正文包含它时才视为值得告警的变化。"""
    kw = (keyword or "").strip()
    if not kw:
        return True
    return kw.lower() in text.lower()


def run_web_monitors(
    *,
    dry_run: bool = False,
    paths: dict[str, Path] | None = None,
) -> int:
    paths = paths or data_paths(dry_run=dry_run)
    cfg = load_yaml("monitors.yaml")
    defaults = dict(cfg.get("defaults") or {})
    timeout = float(defaults.get("timeout_seconds") or 25)
    retries = int(defaults.get("max_retries") or 2)
    ua = str(
        defaults.get("user_agent")
        or "Mozilla/5.0 (compatible; alpha-radar/0.2; +https://github.com/)"
    )
    default_ignore_raw = list(defaults.get("ignore_patterns") or []) + list(_DEFAULT_IGNORE)
    id_filter = _enabled_id_filter()
    force_ids = _force_enable_ids()

    db = StateDB(path=paths["db"])
    change_dir = paths["monitor_log"]
    change_dir.mkdir(parents=True, exist_ok=True)
    day = today_str()
    results: list[MonitorResult] = []
    alerts: list[MonitorResult] = []

    try:
        monitors = list(cfg.get("monitors") or [])
        for mon in monitors:
            mid = str(mon.get("id") or "").strip()
            name = str(mon.get("name") or mid)
            if not mid:
                continue
            forced = mid in force_ids
            if not mon.get("enabled", True) and not forced:
                results.append(
                    MonitorResult(mid, name, "skipped", message="enabled=false")
                )
                continue
            if id_filter is not None and mid not in id_filter:
                results.append(
                    MonitorResult(mid, name, "skipped", message="不在 MONITOR_IDS 过滤集")
                )
                continue

            outcome = fetch_monitor(mon, timeout=timeout, retries=retries, ua=ua)
            if outcome.error and not outcome.text:
                results.append(
                    MonitorResult(mid, name, "error", message=outcome.error)
                )
                logger.error("[%s] 抓取失败: %s", mid, outcome.error)
                continue

            ignore = _compile_ignores(
                default_ignore_raw + list(mon.get("ignore_patterns") or [])
            )
            normalized = normalize_text(
                outcome.text,
                ignore,
                kind=outcome.kind,
                drop_seat_prices=bool(mon.get("drop_subscription_seat_prices")),
            )
            digest = content_hash(normalized)
            excerpt = normalized[:500]
            prev = db.get_page_snapshot(mid)
            snap_meta = {
                "url": outcome.url_used,
                "kind": outcome.kind,
                "extract_version": EXTRACT_VERSION,
            }

            if prev is None:
                db.save_page_snapshot(
                    mid,
                    content_hash=digest,
                    updated_at=_now_iso(),
                    excerpt=excerpt,
                    meta=snap_meta,
                )
                # 同步落一份基线正文，便于本地 diff / Round2 模拟
                (change_dir / f"{mid}.baseline.txt").write_text(
                    normalized, encoding="utf-8"
                )
                results.append(
                    MonitorResult(
                        mid,
                        name,
                        "baseline",
                        url_used=outcome.url_used,
                        content_hash=digest,
                        message="首次运行，已建基线，不告警",
                    )
                )
                logger.info("[%s] 基线已建立 hash=%s… url=%s", mid, digest[:12], outcome.url_used)
                continue

            prev_version = (prev.get("meta") or {}).get("extract_version")
            if prev_version != EXTRACT_VERSION:
                db.save_page_snapshot(
                    mid,
                    content_hash=digest,
                    updated_at=_now_iso(),
                    excerpt=excerpt,
                    meta={**snap_meta, "rebaseline": True, "prev_extract_version": prev_version},
                )
                (change_dir / f"{mid}.baseline.txt").write_text(
                    normalized, encoding="utf-8"
                )
                results.append(
                    MonitorResult(
                        mid,
                        name,
                        "baseline",
                        url_used=outcome.url_used,
                        content_hash=digest,
                        message="提取规则升级，已重建基线，不告警",
                    )
                )
                logger.info(
                    "[%s] 提取规则 %s → %s，重建基线 hash=%s…",
                    mid,
                    prev_version,
                    EXTRACT_VERSION,
                    digest[:12],
                )
                continue

            if prev.get("content_hash") == digest:
                results.append(
                    MonitorResult(
                        mid,
                        name,
                        "unchanged",
                        url_used=outcome.url_used,
                        content_hash=digest,
                        message="无变化",
                    )
                )
                logger.info("[%s] 无变化", mid)
                continue

            old_text = ""
            baseline_file = change_dir / f"{mid}.baseline.txt"
            if baseline_file.is_file():
                old_text = baseline_file.read_text(encoding="utf-8")
            elif prev.get("excerpt"):
                old_text = str(prev.get("excerpt") or "")

            diff = _simple_diff(old_text, normalized)
            if not _keyword_gate(normalized, str(mon.get("keyword") or "")):
                db.save_page_snapshot(
                    mid,
                    content_hash=digest,
                    updated_at=_now_iso(),
                    excerpt=excerpt,
                    meta={**snap_meta, "keyword_miss": True},
                )
                baseline_file.write_text(normalized, encoding="utf-8")
                results.append(
                    MonitorResult(
                        mid,
                        name,
                        "unchanged",
                        url_used=outcome.url_used,
                        content_hash=digest,
                        message="哈希变了但未命中 keyword，已更新基线不告警",
                        diff_excerpt=diff,
                    )
                )
                logger.info("[%s] keyword 未命中，跳过告警", mid)
                continue

            summary = _optional_change_summary(name, diff, dry_run=dry_run)
            # 更新基线
            db.save_page_snapshot(
                mid,
                content_hash=digest,
                updated_at=_now_iso(),
                excerpt=excerpt,
                meta={**snap_meta, "changed": True},
            )
            baseline_file.write_text(normalized, encoding="utf-8")
            log_path = change_dir / f"{day}_{mid}.md"
            log_path.write_text(
                f"# 变更 {name}\n\n"
                f"- id: {mid}\n"
                f"- url: {outcome.url_used}\n"
                f"- old_hash: {prev.get('content_hash')}\n"
                f"- new_hash: {digest}\n"
                f"- at: {_now_iso()}\n\n"
                f"## 摘要\n{summary}\n\n"
                f"## Diff\n```\n{diff}\n```\n",
                encoding="utf-8",
            )
            mr = MonitorResult(
                mid,
                name,
                "changed",
                url_used=outcome.url_used,
                content_hash=digest,
                message=f"检测到变更，日志 {log_path.name}",
                diff_excerpt=diff,
                summary=summary,
            )
            results.append(mr)
            alerts.append(mr)
            logger.info("[%s] 变更检测! hash %s → %s", mid, str(prev.get("content_hash"))[:12], digest[:12])

        # 汇总推送
        n_base = sum(1 for r in results if r.status == "baseline")
        n_chg = sum(1 for r in results if r.status == "changed")
        n_same = sum(1 for r in results if r.status == "unchanged")
        n_err = sum(1 for r in results if r.status == "error")
        n_skip = sum(1 for r in results if r.status == "skipped")
        logger.info(
            "监控汇总: baseline=%s changed=%s unchanged=%s error=%s skipped=%s",
            n_base,
            n_chg,
            n_same,
            n_err,
            n_skip,
        )

        if alerts:
            title = f"Alpha-Radar 网页变更 {day} · {len(alerts)} 处"
            body_lines = [title, ""]
            for a in alerts:
                body_lines.append(f"• {a.name} ({a.monitor_id})")
                body_lines.append(f"  {a.url_used}")
                body_lines.append(f"  {(a.summary or a.diff_excerpt)[:300]}")
                body_lines.append("")
            body = "\n".join(body_lines)
            notify_results = dispatch(
                title,
                body,
                dry_run=True if dry_run else False,
                mock_all_formats=dry_run,
            )
            for nr in notify_results:
                flag = "SKIP" if nr.skipped else ("OK" if nr.ok else "FAIL")
                logger.info("推送[%s] %s — %s", nr.channel, flag, nr.message)
        else:
            logger.info("无变更告警，跳过推送")

    finally:
        db.close()

    logger.info("=== monitor 完成 ===")
    # 有 error 不让整 job 红（抓取个别失败常见）；返回 0 便于 Actions
    return 0
