"""Hugging Face / HN / 精选 RSS / GitHub Releases 采集。"""
from __future__ import annotations

import hashlib
import logging
import re
from datetime import datetime, timedelta, timezone
from email.utils import parsedate_to_datetime
from typing import Any
from urllib.parse import urlparse

import feedparser

from src.config_loader import get_defaults
from src.http_util import request_json, request_text
from src.models import RadarItem

logger = logging.getLogger(__name__)

# 预发布版本标签（大小写不敏感）
_PRERELEASE_RE = re.compile(
    r"(?i)(?:^|[\s._\-/])(?:alpha|beta|rc)(?:\d*[a-z0-9]*)?(?:$|[\s._\-/])"
)
# 单仓库每次最多保留条数（降噪）
_MAX_RELEASES_PER_REPO = 2


def _stable_id(prefix: str, url: str) -> str:
    host_path = urlparse(url)._replace(query="", fragment="").geturl()
    digest = hashlib.sha1(host_path.encode("utf-8")).hexdigest()[:12]
    return f"{prefix}:{digest}"


def _parse_date(value: Any) -> datetime | None:
    if value is None:
        return None
    if isinstance(value, datetime):
        return value if value.tzinfo else value.replace(tzinfo=timezone.utc)
    if isinstance(value, (int, float)):
        try:
            return datetime.fromtimestamp(value, tz=timezone.utc)
        except (OverflowError, OSError, ValueError):
            return None
    text = str(value).strip()
    if not text:
        return None
    try:
        if text.endswith("Z"):
            text = text[:-1] + "+00:00"
        return datetime.fromisoformat(text)
    except ValueError:
        pass
    try:
        dt = parsedate_to_datetime(text)
        return dt if dt.tzinfo else dt.replace(tzinfo=timezone.utc)
    except (TypeError, ValueError, IndexError):
        return None


def _within_age(dt: datetime | None, max_age_days: int) -> bool:
    if dt is None or max_age_days <= 0:
        return True
    now = datetime.now(timezone.utc)
    if dt.tzinfo is None:
        dt = dt.replace(tzinfo=timezone.utc)
    return dt >= now - timedelta(days=max_age_days)


def _hf_link(kind: str, model_id: str) -> str:
    """按 HF 资源类型拼正确 URL。"""
    mid = str(model_id).lstrip("/")
    if kind == "space":
        # 有的 API 已带 spaces/ 前缀，避免重复
        if mid.startswith("spaces/"):
            mid = mid[len("spaces/") :]
        return f"https://huggingface.co/spaces/{mid}"
    if kind == "dataset":
        if mid.startswith("datasets/"):
            mid = mid[len("datasets/") :]
        return f"https://huggingface.co/datasets/{mid}"
    return f"https://huggingface.co/{mid}"


def collect_huggingface(sources: dict[str, Any]) -> list[RadarItem]:
    hf = sources.get("huggingface") or {}
    if not hf.get("enabled", True):
        return []
    defaults = get_defaults(sources)
    timeout = float(defaults["timeout_seconds"])
    retries = int(defaults["max_retries"])
    ua = str(defaults["user_agent"])
    max_per = int(defaults["max_items_per_source"])
    items: list[RadarItem] = []
    for ep in hf.get("endpoints") or []:
        if not ep.get("enabled", True):
            continue
        eid = ep.get("id") or "hf"
        url = ep.get("url")
        if not url:
            continue
        try:
            data = request_json(
                "GET",
                url,
                headers={"User-Agent": ua, "Accept": "application/json"},
                timeout=timeout,
                max_retries=retries,
            )
        except Exception as e:  # noqa: BLE001
            logger.error("HF 失败 %s: %s", eid, e)
            continue
        rows = data if isinstance(data, list) else (data.get("items") or data.get("data") or [])
        kept = 0
        for row in rows:
            if not isinstance(row, dict):
                continue
            if "paper" in row and isinstance(row.get("paper"), dict):
                paper = row["paper"]
                title = paper.get("title") or "paper"
                pid = paper.get("id") or title
                link = f"https://huggingface.co/papers/{pid}" if paper.get("id") else ""
                likes = row.get("reactions") or paper.get("upvotes") or 0
                item = RadarItem(
                    id=f"hf_paper:{pid}",
                    title=str(title),
                    url=link or "https://huggingface.co/papers",
                    source=eid,
                    category="hf_paper",
                    summary=(paper.get("summary") or "")[:400],
                    stars=int(likes) if likes else None,
                    tags=["paper"],
                    free_or_oss="free",
                )
            else:
                model_id = row.get("modelId") or row.get("id") or row.get("name") or "unknown"
                kind = "space" if "space" in eid else ("dataset" if "dataset" in eid else "model")
                link = _hf_link(kind, str(model_id))
                likes = row.get("likes") or row.get("likesCount")
                item = RadarItem(
                    id=f"hf_{kind}:{model_id}",
                    title=str(model_id),
                    url=link,
                    source=eid,
                    category=f"hf_{kind}",
                    summary=str(row.get("pipeline_tag") or row.get("description") or "")[:300],
                    stars=int(likes) if likes is not None else None,
                    tags=list(row.get("tags") or [])[:10],
                    free_or_oss="open-source" if kind != "space" else "free",
                )
            items.append(item)
            kept += 1
            if kept >= max_per:
                break
        logger.info("HF [%s] 保留 %s 条", eid, kept)
    return items


def collect_hackernews(sources: dict[str, Any]) -> list[RadarItem]:
    hn = sources.get("hackernews") or {}
    if not hn.get("enabled", True):
        return []
    defaults = get_defaults(sources)
    timeout = float(defaults["timeout_seconds"])
    retries = int(defaults["max_retries"])
    ua = str(defaults["user_agent"])
    max_per = int(defaults["max_items_per_source"])
    max_age = int(defaults["max_age_days"])
    keywords = [k.lower() for k in (hn.get("ai_keywords") or [])]
    items: list[RadarItem] = []
    for ep in hn.get("endpoints") or []:
        if not ep.get("enabled", True):
            continue
        eid = ep.get("id") or "hn"
        url = ep.get("url")
        if not url:
            continue
        min_points = int(ep.get("min_points") or 0)
        try:
            data = request_json(
                "GET",
                url,
                headers={"User-Agent": ua, "Accept": "application/json"},
                timeout=timeout,
                max_retries=retries,
            )
        except Exception as e:  # noqa: BLE001
            logger.error("HN 失败 %s: %s", eid, e)
            continue
        hits = data.get("hits") if isinstance(data, dict) else None
        if not isinstance(hits, list):
            logger.warning("HN [%s] 非 Algolia hits 结构，跳过", eid)
            continue
        kept = 0
        for hit in hits:
            title = (hit.get("title") or "").strip()
            if not title:
                continue
            blob = f"{title} {hit.get('story_text') or ''}".lower()
            if keywords and not any(k.lower() in blob for k in keywords):
                if "ai" not in blob and "llm" not in blob:
                    continue
            points = int(hit.get("points") or 0)
            if points < min_points:
                continue
            created = _parse_date(hit.get("created_at") or hit.get("created_at_i"))
            if not _within_age(created, max_age):
                continue
            object_id = hit.get("objectID") or hit.get("story_id") or title
            story_url = hit.get("url") or f"https://news.ycombinator.com/item?id={object_id}"
            items.append(
                RadarItem(
                    id=f"hn:{object_id}",
                    title=title,
                    url=story_url,
                    source=eid,
                    category="hn",
                    summary=f"HN points={points}",
                    stars=points,
                    tags=["hackernews"],
                    free_or_oss="unknown",
                    published_at=(created.strftime("%Y-%m-%d") if created else ""),
                )
            )
            kept += 1
            if kept >= max_per:
                break
        logger.info("HN [%s] 保留 %s 条", eid, kept)
    return items


def _feed_entries(url: str, timeout: float, retries: int, ua: str) -> list[Any]:
    """先用带超时/重试的 request_text 拉正文，再交给 feedparser（禁止 feedparser 直接打 URL）。"""
    text = request_text(
        "GET",
        url,
        headers={
            "User-Agent": ua,
            "Accept": "application/rss+xml, application/atom+xml, application/xml, text/xml, */*",
        },
        timeout=timeout,
        max_retries=retries,
    )
    parsed = feedparser.parse(text)
    return list(parsed.entries)


def collect_rss(sources: dict[str, Any]) -> list[RadarItem]:
    defaults = get_defaults(sources)
    timeout = float(defaults["timeout_seconds"])
    retries = int(defaults["max_retries"])
    ua = str(defaults["user_agent"])
    max_per = int(defaults["max_items_per_source"])
    max_age = int(defaults["max_age_days"])
    items: list[RadarItem] = []
    for feed in sources.get("rss_feeds") or []:
        if not feed.get("enabled", True):
            continue
        fid = feed.get("id") or "rss"
        url = feed.get("url")
        if not url:
            continue
        try:
            entries = _feed_entries(url, timeout, retries, ua)
        except Exception as e:  # noqa: BLE001
            logger.error("RSS 失败 %s: %s", fid, e)
            continue
        kept = 0
        for entry in entries:
            link = (getattr(entry, "link", None) or "").strip()
            title = (getattr(entry, "title", None) or "").strip() or link
            if not link:
                continue
            published = _parse_date(
                getattr(entry, "published", None)
                or getattr(entry, "updated", None)
                or (entry.get("published") if isinstance(entry, dict) else None)
            )
            if not _within_age(published, max_age):
                continue
            summary = ""
            if getattr(entry, "summary", None):
                summary = BeautifulSoup_strip(entry.summary)[:400]
            items.append(
                RadarItem(
                    id=_stable_id(f"rss_{fid}", link),
                    title=title,
                    url=link,
                    source=fid,
                    category="rss",
                    summary=summary,
                    tags=[feed.get("category") or "rss"],
                    free_or_oss="free",
                    published_at=(published.strftime("%Y-%m-%d") if published else ""),
                )
            )
            kept += 1
            if kept >= max_per:
                break
        logger.info("RSS [%s] 保留 %s 条（原始 %s）", fid, kept, len(entries))
    return items


def BeautifulSoup_strip(html: str) -> str:
    try:
        from bs4 import BeautifulSoup

        return BeautifulSoup(html, "lxml").get_text(" ", strip=True)
    except Exception:  # noqa: BLE001
        return re.sub(r"<[^>]+>", " ", html)


def _is_prerelease(title: str, link: str = "") -> bool:
    blob = f"{title} {link}"
    return bool(_PRERELEASE_RE.search(blob))


def collect_releases(sources: dict[str, Any]) -> list[RadarItem]:
    block = sources.get("github_releases") or {}
    if not block.get("enabled", True):
        return []
    defaults = get_defaults(sources)
    timeout = float(defaults["timeout_seconds"])
    retries = int(defaults["max_retries"])
    ua = str(defaults["user_agent"])
    max_age = int(defaults["max_age_days"])
    # 单仓库硬顶 2 条，避免 llama.cpp / openai/codex 刷屏
    max_per_repo = min(_MAX_RELEASES_PER_REPO, int(defaults["max_items_per_source"]))
    skip_prerelease = bool(block.get("skip_prerelease", True))
    items: list[RadarItem] = []
    for repo in block.get("repos") or []:
        if not repo.get("enabled", True):
            continue
        name = repo.get("repo") or "repo"
        url = repo.get("url")
        if not url:
            continue
        try:
            entries = _feed_entries(url, timeout, retries, ua)
        except Exception as e:  # noqa: BLE001
            logger.error("Release Atom 失败 %s: %s", name, e)
            continue
        kept = 0
        skipped_pre = 0
        for entry in entries:
            link = (getattr(entry, "link", None) or "").strip()
            title = (getattr(entry, "title", None) or "").strip() or link
            if not link:
                continue
            if skip_prerelease and _is_prerelease(title, link):
                skipped_pre += 1
                continue
            published = _parse_date(getattr(entry, "updated", None) or getattr(entry, "published", None))
            if not _within_age(published, max_age):
                continue
            items.append(
                RadarItem(
                    id=_stable_id(f"rel_{name}", link),
                    title=f"{name}: {title}",
                    url=link,
                    source=f"release:{name}",
                    category="release",
                    summary="",
                    tags=["release", name.split("/")[-1]],
                    free_or_oss="open-source",
                    published_at=(published.strftime("%Y-%m-%d") if published else ""),
                )
            )
            kept += 1
            if kept >= max_per_repo:
                break
        logger.info(
            "Release [%s] 保留 %s 条（跳过预发布 %s）",
            name,
            kept,
            skipped_pre,
        )
    return items


def collect_feeds(sources: dict[str, Any]) -> list[RadarItem]:
    return (
        collect_huggingface(sources)
        + collect_hackernews(sources)
        + collect_rss(sources)
        + collect_releases(sources)
    )
