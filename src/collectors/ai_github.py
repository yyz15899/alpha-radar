"""GitHub 高增速 AI 开源项目采集。"""
from __future__ import annotations

import logging
import os
import re
from typing import Any

from bs4 import BeautifulSoup

from src.config_loader import expand_days_ago, get_defaults
from src.http_util import request_json, request_text
from src.models import RadarItem

logger = logging.getLogger(__name__)

_AI_HINT = re.compile(
    r"\b(ai|llm|gpt|claude|gemini|agent|rag|transformer|diffusion|openai|"
    r"anthropic|deepseek|ollama|langchain|vector|embedding|inference)\b",
    re.I,
)


def _headers(ua: str) -> dict[str, str]:
    h = {
        "Accept": "application/vnd.github+json",
        "User-Agent": ua,
        "X-GitHub-Api-Version": "2022-11-28",
    }
    token = (os.environ.get("GITHUB_TOKEN") or "").strip()
    if token:
        h["Authorization"] = f"Bearer {token}"
    return h


def _pass_filters(repo: dict[str, Any], filters: dict[str, Any] | None) -> bool:
    f = filters or {}
    stars = int(repo.get("stargazers_count") or 0)
    forks = int(repo.get("forks_count") or 0)
    if stars < int(f.get("min_stars") or 0):
        return False
    if forks < int(f.get("min_forks") or 0):
        return False
    if f.get("exclude_archived") and repo.get("archived"):
        return False
    ratio = f.get("min_fork_star_ratio")
    if ratio is not None and stars > 0:
        if (forks / stars) < float(ratio):
            logger.info("过滤疑似刷星: %s stars=%s forks=%s", repo.get("full_name"), stars, forks)
            return False
    blob = f"{repo.get('name','')} {repo.get('description') or ''}".lower()
    for kw in f.get("exclude_keywords") or []:
        if str(kw).lower() in blob:
            return False
    return True


def _repo_item(repo: dict[str, Any], source_id: str) -> RadarItem:
    full = repo.get("full_name") or repo.get("name") or "unknown"
    desc = (repo.get("description") or "").strip()
    topics = list(repo.get("topics") or [])
    license_info = (repo.get("license") or {}) if isinstance(repo.get("license"), dict) else {}
    lic = license_info.get("spdx_id") or license_info.get("name") or ""
    free = "open-source" if lic and lic != "NOASSERTION" else ("open-source" if repo.get("private") is False else "unknown")
    return RadarItem(
        id=f"github:{full}",
        title=full,
        url=repo.get("html_url") or f"https://github.com/{full}",
        source=source_id,
        category="github_repo",
        summary=desc,
        stars=int(repo.get("stargazers_count") or 0),
        forks=int(repo.get("forks_count") or 0),
        tags=topics[:12],
        free_or_oss=free,
        published_at=(repo.get("created_at") or repo.get("pushed_at") or "")[:10],
        raw={"language": repo.get("language"), "license": lic},
    )


def collect_search(sources: dict[str, Any]) -> list[RadarItem]:
    gh = sources.get("github") or {}
    if not gh.get("enabled", True):
        return []
    defaults = get_defaults(sources)
    timeout = float(defaults["timeout_seconds"])
    retries = int(defaults["max_retries"])
    ua = str(defaults["user_agent"])
    max_per = int(defaults["max_items_per_source"])
    items: list[RadarItem] = []
    for q in gh.get("search_queries") or []:
        if not q.get("enabled", True):
            continue
        qid = q.get("id") or "search"
        api_url = q.get("api_url") or "https://api.github.com/search/repositories"
        q_template = q.get("q_template") or ""
        if not q_template and q.get("url"):
            # 兼容旧配置：完整 URL（可能含 %3E）
            url = expand_days_ago(str(q["url"]))
            try:
                data = request_json("GET", url, headers=_headers(ua), timeout=timeout, max_retries=retries)
            except Exception as e:  # noqa: BLE001
                logger.error("GitHub Search 失败 %s: %s", qid, e)
                continue
        else:
            q_str = expand_days_ago(q_template)
            params = {
                "q": q_str,
                "sort": q.get("sort") or "stars",
                "order": q.get("order") or "desc",
                "per_page": int(q.get("per_page") or 30),
            }
            logger.info("GitHub Search [%s] q=%s", qid, q_str)
            try:
                data = request_json(
                    "GET",
                    api_url,
                    headers=_headers(ua),
                    params=params,
                    timeout=timeout,
                    max_retries=retries,
                )
            except Exception as e:  # noqa: BLE001
                logger.error("GitHub Search 失败 %s: %s", qid, e)
                continue
        repos = data.get("items") or []
        kept = 0
        for repo in repos:
            if not _pass_filters(repo, q.get("filters")):
                continue
            items.append(_repo_item(repo, qid))
            kept += 1
            if kept >= max_per:
                break
        logger.info("GitHub Search [%s] 保留 %s 条（原始 %s）", qid, kept, len(repos))
    return items


def collect_trending(sources: dict[str, Any]) -> list[RadarItem]:
    gh = sources.get("github") or {}
    if not gh.get("enabled", True):
        return []
    defaults = get_defaults(sources)
    timeout = float(defaults["timeout_seconds"])
    retries = int(defaults["max_retries"])
    ua = str(defaults["user_agent"])
    max_per = int(defaults["max_items_per_source"])
    items: list[RadarItem] = []
    for page in gh.get("trending_pages") or []:
        if not page.get("enabled", True):
            continue
        pid = page.get("id") or "trending"
        url = page.get("url")
        if not url:
            continue
        try:
            html = request_text(
                "GET",
                url,
                headers={"User-Agent": ua, "Accept": "text/html"},
                timeout=timeout,
                max_retries=retries,
            )
        except Exception as e:  # noqa: BLE001
            logger.error("GitHub Trending 失败 %s: %s", pid, e)
            continue
        soup = BeautifulSoup(html, "lxml")
        kept = 0
        for article in soup.select("article.Box-row"):
            a = article.select_one("h2 a")
            if not a:
                continue
            href = (a.get("href") or "").strip()
            full = href.strip("/")
            if not full or "/" not in full:
                continue
            desc_el = article.select_one("p")
            desc = desc_el.get_text(" ", strip=True) if desc_el else ""
            blob = f"{full} {desc}"
            if not _AI_HINT.search(blob):
                continue
            star_el = article.select_one("span.d-inline-block.float-sm-right") or article.find(
                string=re.compile(r"stars?\s+today|stars?\s+this", re.I)
            )
            stars_delta = None
            if star_el is not None:
                text = star_el if isinstance(star_el, str) else star_el.get_text(" ", strip=True)
                m = re.search(r"([\d,]+)\s+stars?", text.replace(",", ""))
                if m:
                    try:
                        stars_delta = int(m.group(1).replace(",", ""))
                    except ValueError:
                        pass
            items.append(
                RadarItem(
                    id=f"github:{full}",
                    title=full,
                    url=f"https://github.com/{full}",
                    source=pid,
                    category="github_trending",
                    summary=desc,
                    stars_delta=stars_delta,
                    tags=["trending"],
                    free_or_oss="open-source",
                )
            )
            kept += 1
            if kept >= max_per:
                break
        logger.info("GitHub Trending [%s] AI 相关 %s 条", pid, kept)
    return items


def collect_github(sources: dict[str, Any]) -> list[RadarItem]:
    items = collect_search(sources) + collect_trending(sources)
    # 同 id 去重，保留星标更高者
    best: dict[str, RadarItem] = {}
    for it in items:
        prev = best.get(it.id)
        if prev is None or (it.stars or 0) > (prev.stars or 0):
            best[it.id] = it
    return list(best.values())
