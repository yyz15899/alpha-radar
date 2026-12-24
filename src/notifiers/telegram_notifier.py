"""Telegram Bot 推送。"""
from __future__ import annotations

import html
import logging
import os

import httpx

from src.notifiers.base import BaseNotifier

logger = logging.getLogger(__name__)


def _html_message(title: str, body: str) -> str:
    """用 HTML parse_mode，转义标题/正文中的 <>& 以及仓库名/URL 里的特殊字符。"""
    safe_title = html.escape(title, quote=False)
    safe_body = html.escape(body, quote=False)
    # Telegram sendMessage 建议 ≤ 4096 字符；按字符截断即可
    text = f"<b>{safe_title}</b>\n\n{safe_body}"
    return text[:4000]


class TelegramNotifier(BaseNotifier):
    name = "telegram"

    def __init__(self) -> None:
        self.token = (os.environ.get("TELEGRAM_BOT_TOKEN") or "").strip()
        self.chat_id = (os.environ.get("TELEGRAM_CHAT_ID") or "").strip()

    def configured(self) -> bool:
        return bool(self.token and self.chat_id)

    def format_message(self, title: str, body: str) -> str:
        text = _html_message(title, body)
        return str(
            {
                "url": "https://api.telegram.org/bot(TOKEN)/sendMessage",
                "chat_id": self.chat_id or "(CHAT_ID)",
                "text": text,
                "parse_mode": "HTML",
            }
        )

    def send(self, title: str, body: str) -> None:
        text = _html_message(title, body)
        url = f"https://api.telegram.org/bot{self.token}/sendMessage"
        with httpx.Client(timeout=20) as client:
            resp = client.post(
                url,
                json={
                    "chat_id": self.chat_id,
                    "text": text,
                    "parse_mode": "HTML",
                    "disable_web_page_preview": True,
                },
            )
            resp.raise_for_status()
            data = resp.json()
            if isinstance(data, dict) and not data.get("ok", True):
                raise RuntimeError(f"Telegram 返回错误: {data}")
