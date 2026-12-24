#!/usr/bin/env python3
"""Phase 1 五项修复快速回归（不访问外网、不花 API）。"""
from __future__ import annotations

import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))

from src.collectors.ai_feeds import _hf_link, _is_prerelease, _MAX_RELEASES_PER_REPO
from src.notifiers.telegram_notifier import _html_message
from src.notifiers.wecom_notifier import truncate_utf8, WECOM_TEXT_MAX_BYTES
from src.summarizer.deepseek_client import (
    normalize_chat_completions_url,
    select_for_summarization,
    is_low_value_marketing,
)
from src.models import RadarItem
from src.config_loader import data_paths


def check(name: str, cond: bool, detail: str = "") -> None:
    status = "OK" if cond else "FAIL"
    print(f"[{status}] {name}" + (f" — {detail}" if detail else ""))
    if not cond:
        raise SystemExit(f"regression failed: {name}")


def main() -> None:
    msg = _html_message("repo owner_name/cool_tool", "see https://x.com/a_b")
    check("telegram has b tag", "<b>" in msg and "</b>" in msg)
    check("telegram keeps underscore chars", "owner_name/cool_tool" in msg)
    msg2 = _html_message("t <script>", "a & b")
    check("telegram escapes brackets", "&lt;script&gt;" in msg2 and "&amp;" in msg2)

    long = "测" * 2000 + "😀" * 50
    cut = truncate_utf8(long, WECOM_TEXT_MAX_BYTES)
    raw = cut.encode("utf-8")
    check("wecom bytes <= max+ellipsis", len(raw) <= WECOM_TEXT_MAX_BYTES + len("…".encode()))
    cut.encode("utf-8").decode("utf-8")
    check("wecom valid utf8", True)

    check("hf space url", _hf_link("space", "user/app") == "https://huggingface.co/spaces/user/app")
    check("hf dataset url", _hf_link("dataset", "user/ds") == "https://huggingface.co/datasets/user/ds")
    check("hf model url", _hf_link("model", "user/model") == "https://huggingface.co/user/model")
    check("hf space strip prefix", _hf_link("space", "spaces/user/app") == "https://huggingface.co/spaces/user/app")

    check("skip alpha", _is_prerelease("v1.2.0-alpha.1"))
    check("skip beta", _is_prerelease("1.0.0-beta"))
    check("skip rc", _is_prerelease("b2822-rc2"))
    check("keep stable", not _is_prerelease("b2822"))
    check("max releases per repo is 2", _MAX_RELEASES_PER_REPO == 2)

    check(
        "base without v1",
        normalize_chat_completions_url("https://api.deepseek.com")
        == "https://api.deepseek.com/v1/chat/completions",
    )
    check(
        "base with v1",
        normalize_chat_completions_url("https://api.deepseek.com/v1")
        == "https://api.deepseek.com/v1/chat/completions",
    )
    check(
        "no double v1",
        "/v1/v1/" not in normalize_chat_completions_url("https://api.deepseek.com/v1"),
    )

    items = []
    for cat, n in [("github_repo", 30), ("hf_model", 10), ("hn", 5), ("rss", 10), ("release", 10)]:
        for i in range(n):
            items.append(
                RadarItem(
                    id=f"{cat}:{i}",
                    title=f"{cat}-{i}",
                    url=f"https://example.com/{cat}/{i}",
                    source="t",
                    category=cat,
                )
            )
    items.append(
        RadarItem(
            id="mkt:1",
            title="限时优惠 buy now sponsor",
            url="https://example.com/ad",
            source="t",
            category="rss",
            summary="promo code sponsored",
        )
    )
    selected, rest = select_for_summarization(items, max_items=40)
    check("select <= 40", len(selected) <= 40, str(len(selected)))
    cats = {it.category for it in selected}
    check("covers multiple cats", len(cats) >= 4, str(sorted(cats)))
    check("marketing in rest", any(is_low_value_marketing(it) for it in rest))

    p = data_paths(dry_run=True)
    check("dry_run db under dry_run", "dry_run" in str(p["db"]))
    check("dry_run daily under dry_run", "dry_run" in str(p["daily"]))
    p2 = data_paths(dry_run=False)
    check("formal db not dry_run", "dry_run" not in str(p2["db"]))

    src = (ROOT / "src/collectors/ai_feeds.py").read_text(encoding="utf-8")
    check("no feedparser.parse(url) first", "feedparser.parse(url" not in src)
    check("uses request_text then parse text", "request_text(" in src and "feedparser.parse(text)" in src)

    # telegram notifier uses HTML parse_mode
    tn = (ROOT / "src/notifiers/telegram_notifier.py").read_text(encoding="utf-8")
    check("telegram HTML mode in source", 'parse_mode": "HTML"' in tn or "parse_mode\": \"HTML\"" in tn or 'parse_mode="HTML"' in tn or '"parse_mode": "HTML"' in tn)

    print("ALL PHASE1 REGRESSION CHECKS PASSED")


if __name__ == "__main__":
    main()
