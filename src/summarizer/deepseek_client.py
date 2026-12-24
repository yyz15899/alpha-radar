"""DeepSeek 官方 API 批量中文摘要 + 无 Key / 失败优雅降级。"""
from __future__ import annotations

import json
import logging
import re
from collections import defaultdict
from dataclasses import dataclass
from typing import Any

import httpx

from src.config_loader import deepseek_settings
from src.models import RadarItem

logger = logging.getLogger(__name__)

SYSTEM_PROMPT = (
    "你是 AI 开源情报主编。对每条输入输出严格 JSON 数组，元素字段："
    "id, one_liner (一句话中文核心价值，≤40字), audience (适用人群/场景，≤20字), "
    "tags (字符串数组，1-3个简短中文或英文标签), "
    "score (整数1-5：5=必看硬核神器或惊艳宝藏，4=高质量值得关注，3=常规更新或偏小众，1-2=水文/套壳/营销)。"
    "若明显是广告且无实质工具价值，score 给 1 且 one_liner 以「低价值营销」开头。"
    "只输出 JSON 数组，不要 Markdown 围栏。"
)

_CATEGORY_BUCKETS: dict[str, tuple[str, ...]] = {
    "github": ("github_repo", "github_trending"),
    "hf": ("hf_model", "hf_space", "hf_dataset", "hf_paper"),
    "hn": ("hn",),
    "rss": ("rss",),
    "release": ("release",),
}

_MARKETING_HINTS = re.compile(
    r"(?i)(限时优惠|立即购买|buy now|sponsor|广告|软文|优惠码|promo code|sponsored)"
)


def normalize_chat_completions_url(base_url: str) -> str:
    """兼容 DEEPSEEK_BASE_URL 末尾带或不带 /v1，避免 /v1/v1/chat/completions。"""
    base = (base_url or "https://api.deepseek.com").rstrip("/")
    if base.endswith("/v1"):
        return f"{base}/chat/completions"
    return f"{base}/v1/chat/completions"


def _bucket_for(category: str) -> str:
    for name, cats in _CATEGORY_BUCKETS.items():
        if category in cats or category.startswith(name):
            return name
    return "other"


def is_low_value_marketing(item: RadarItem) -> bool:
    one = item.chinese_one_liner or ""
    if one.startswith("低价值营销"):
        return True
    blob = f"{item.title} {item.summary} {one}"
    return bool(_MARKETING_HINTS.search(blob))


def select_for_summarization(
    items: list[RadarItem],
    max_items: int = 40,
) -> tuple[list[RadarItem], list[RadarItem]]:
    """按类别均衡抽样；营销软广后置，不占优先配额。"""
    if max_items <= 0 or not items:
        return [], list(items)

    primary: list[RadarItem] = []
    marketing: list[RadarItem] = []
    for it in items:
        if is_low_value_marketing(it):
            marketing.append(it)
        else:
            primary.append(it)

    buckets: dict[str, list[RadarItem]] = defaultdict(list)
    for it in primary:
        buckets[_bucket_for(it.category)].append(it)

    order = ["github", "hf", "hn", "rss", "release", "other"]
    selected: list[RadarItem] = []
    indices = {k: 0 for k in order}
    while len(selected) < max_items:
        progressed = False
        for key in order:
            lst = buckets.get(key) or []
            i = indices[key]
            if i < len(lst):
                selected.append(lst[i])
                indices[key] = i + 1
                progressed = True
                if len(selected) >= max_items:
                    break
        if not progressed:
            break

    selected_ids = {it.id for it in selected}
    rest = [it for it in primary if it.id not in selected_ids] + marketing
    logger.info(
        "摘要抽样：送 API %s 条（桶分布 %s），规则/折叠 %s 条（含营销 %s）",
        len(selected),
        {k: indices[k] for k in order if indices[k]},
        len(rest),
        len(marketing),
    )
    return selected, rest


def _clean_truncate(text: str, limit: int = 80) -> str:
    """按完整词边界截断，不把英文单词劈成两半。"""
    s = (text or "").strip()
    if len(s) <= limit:
        return s
    cut = s[:limit].rstrip()
    # 如果末尾落在 ASCII 单词中间且前面有空格，退回到上一个空格
    if s[limit : limit + 1].isascii() and s[limit : limit + 1].isalnum():
        sp = cut.rfind(" ")
        if sp >= int(limit * 0.5):
            cut = cut[:sp].rstrip(" ,;:-")
    return cut + "…"


def _rule_fill(item: RadarItem) -> RadarItem:
    text = (item.summary or item.title or "").strip()
    text = re.sub(r"[ \t\n\r]+", " ", text)
    if not item.chinese_one_liner:
        item.chinese_one_liner = _clean_truncate(text or item.title, 80)
    if not item.audience:
        if item.category.startswith("github"):
            item.audience = "开发者 / 开源爱好者"
        elif item.category.startswith("hf"):
            item.audience = "模型研究者 / 应用开发者"
        elif item.category == "hn":
            item.audience = "技术社区读者"
        elif item.category == "release":
            item.audience = "依赖该库的开发者"
        else:
            item.audience = "AI 从业者"
    if not item.tags:
        tags: list[str] = []
        blob = f"{item.title} {item.summary}".lower()
        for kw, tag in [
            ("agent", "Agent"),
            ("rag", "RAG"),
            ("llm", "LLM"),
            ("gpt", "GPT"),
            ("claude", "Claude"),
            ("gemini", "Gemini"),
            ("deepseek", "DeepSeek"),
            ("ocr", "OCR"),
            ("voice", "语音"),
            ("image", "多模态"),
        ]:
            if kw in blob:
                tags.append(tag)
        if item.category:
            tags.append(item.category)
        item.tags = tags[:4] or ["AI"]
    return item


def degrade_summarize(items: list[RadarItem]) -> tuple[list[RadarItem], bool]:
    return [_rule_fill(it) for it in items], True


def _build_user_payload(items: list[RadarItem]) -> str:
    payload = []
    for it in items:
        payload.append(
            {
                "id": it.id,
                "title": it.title[:120],
                "url": it.url,
                "summary": (it.summary or "")[:200],
                "category": it.category,
                "stars": it.stars,
            }
        )
    return json.dumps(payload, ensure_ascii=False)


def _apply_api_result(items: list[RadarItem], data: list[dict[str, Any]]) -> None:
    by_id = {it.id: it for it in items}
    for row in data:
        if not isinstance(row, dict):
            continue
        it = by_id.get(str(row.get("id") or ""))
        if not it:
            continue
        one = str(row.get("one_liner") or "").strip()
        aud = str(row.get("audience") or "").strip()
        tags = row.get("tags") or []
        raw_score = row.get("score")
        if one:
            it.chinese_one_liner = one[:80]
        if aud:
            it.audience = aud[:40]
        if isinstance(tags, list) and tags:
            it.tags = [str(t)[:20] for t in tags[:4]]
        if raw_score is not None:
            try:
                sc = max(1, min(5, int(round(float(raw_score)))))
                it.score = sc
                if sc >= 4 and it.stars is not None and 50 <= it.stars <= 2500:
                    it.is_hidden_gem = True
                elif sc == 5 and it.category in {"github_repo", "github_trending", "hf_space"} and (it.stars or 0) <= 2500:
                    it.is_hidden_gem = True
            except (TypeError, ValueError):
                pass


def _strip_fences(content: str) -> str:
    content = content.strip()
    fence = chr(96) * 3
    if content.startswith(fence):
        lines = content.splitlines()
        if lines and lines[0].startswith(fence):
            lines = lines[1:]
        if lines and lines[-1].strip() == fence:
            lines = lines[:-1]
        content = "\n".join(lines).strip()
    return content


@dataclass
class SummaryStatus:
    """摘要状态说明，用于日报标题与日志的准确文案。

    mode:
      - deepseek: 全部条目由 DeepSeek 精炼
      - deepseek_partial: DeepSeek 成功，超出每日上限/营销折叠的余下条目规则归档（不算降级）
      - no_key: 未配置 DEEPSEEK_API_KEY，全部规则提取（降级）
      - api_failed: DeepSeek 调用失败，相关批次规则提取（降级）
      - dry_run: dry-run 强制不调用 API（降级）
      - empty: 无条目
    """

    mode: str = "deepseek"
    degraded: bool = False
    api_items: int = 0
    rule_items: int = 0
    cap: int = 40
    failed_batches: int = 0
    detail: str = ""

    def note(self) -> str:
        """日报标题括号里的说明；全部由 DeepSeek 完成时为空。"""
        if self.mode == "dry_run":
            return "（dry-run：未调用 DeepSeek，摘要为规则提取）"
        if self.mode == "no_key":
            return "（DeepSeek 摘要已降级为规则提取：未配置 Key）"
        if self.mode == "api_failed":
            extra = ""
            if self.rule_items and self.api_items:
                extra = f"，成功 {self.api_items} 条"
            return f"（DeepSeek 摘要已降级为规则提取：API 调用失败{extra}）"
        if self.mode == "deepseek_partial":
            return f"（前 {self.api_items} 条 DeepSeek 中文精炼，其余规则归档）"
        return ""

    def log_text(self) -> str:
        if self.mode == "dry_run":
            return "dry-run 强制降级(规则提取，未调用 API)"
        if self.mode == "no_key":
            return "降级(规则提取)：未配置 DEEPSEEK_API_KEY"
        if self.mode == "api_failed":
            return f"降级(规则提取)：API 调用失败 {self.failed_batches} 批"
        if self.mode == "deepseek_partial":
            return (
                f"已调用 API：前 {self.api_items} 条 DeepSeek 中文精炼，"
                f"其余 {self.rule_items} 条规则归档（每日上限 {self.cap} / 营销折叠，非降级）"
            )
        if self.mode == "empty":
            return "无条目"
        return f"已调用 API：{self.api_items} 条 DeepSeek 中文精炼"


def summarize_items(
    items: list[RadarItem],
    *,
    force_degrade: bool = False,
    batch_size: int = 12,
    status_out: dict[str, Any] | None = None,
) -> tuple[list[RadarItem], bool]:
    """返回 (items, degraded)。force_degrade=True 时不调用 API。

    degraded 仅在 dry-run 强制降级、未配置 Key、或 API 调用失败时为 True。
    超出每日上限或营销折叠导致余下条目规则归档时不算降级。
    status_out 若传入 dict，会写入 SummaryStatus（键 "status"）。
    """
    status = SummaryStatus()

    def _done(result: tuple[list[RadarItem], bool]) -> tuple[list[RadarItem], bool]:
        if status_out is not None:
            status_out["status"] = status
        return result

    if not items:
        status.mode = "empty"
        return _done((items, False))
    settings = deepseek_settings()
    api_key = settings["api_key"]
    max_items = int(settings["max_items"])
    status.cap = max_items
    if force_degrade or not api_key:
        if force_degrade:
            status.mode = "dry_run"
            reason = "dry-run/强制降级"
        else:
            status.mode = "no_key"
            reason = "未配置 DEEPSEEK_API_KEY"
        status.degraded = True
        status.rule_items = len(items)
        logger.warning("DeepSeek 摘要降级：%s", reason)
        return _done(degrade_summarize(items))

    to_api, rest = select_for_summarization(items, max_items=max_items)
    url = normalize_chat_completions_url(str(settings["base_url"]))
    model = settings["model"]
    timeout = float(settings["timeout"])
    failed_ids: set[str] = set()
    ok_count = 0

    for i in range(0, len(to_api), batch_size):
        batch = to_api[i : i + batch_size]
        body = {
            "model": model,
            "temperature": 0.2,
            "max_tokens": 1800,
            "messages": [
                {"role": "system", "content": SYSTEM_PROMPT},
                {"role": "user", "content": _build_user_payload(batch)},
            ],
        }
        try:
            with httpx.Client(timeout=timeout) as client:
                resp = client.post(
                    url,
                    headers={
                        "Authorization": f"Bearer {api_key}",
                        "Content-Type": "application/json",
                    },
                    json=body,
                )
                resp.raise_for_status()
                content = resp.json()["choices"][0]["message"]["content"]
            content = _strip_fences(content)
            parsed = json.loads(content)
            if isinstance(parsed, dict) and "items" in parsed:
                parsed = parsed["items"]
            if not isinstance(parsed, list):
                raise ValueError("API 返回非 JSON 数组")
            _apply_api_result(batch, parsed)
            for it in batch:
                _rule_fill(it)
            ok_count += len(batch)
            logger.info("DeepSeek 摘要成功：batch %s-%s", i, i + len(batch))
        except Exception as e:  # noqa: BLE001
            logger.error("DeepSeek 调用失败，本批降级: %s", e)
            degrade_summarize(batch)
            status.failed_batches += 1
            failed_ids.update(it.id for it in batch)

    if rest:
        degrade_summarize(rest)
        for it in rest:
            if is_low_value_marketing(it) and not (it.chinese_one_liner or "").startswith(
                "低价值营销"
            ):
                it.chinese_one_liner = f"低价值营销 · {(it.chinese_one_liner or it.title)[:60]}"
        logger.info(
            "超出每日上限(%s)或营销折叠，余下 %s 条规则归档（不算降级）", max_items, len(rest)
        )

    status.api_items = ok_count
    status.rule_items = len(rest) + len(failed_ids)
    if status.failed_batches:
        status.mode = "api_failed"
        status.degraded = True
    elif rest:
        status.mode = "deepseek_partial"
        status.degraded = False
    else:
        status.mode = "deepseek"
        status.degraded = False
    return _done((items, status.degraded))
