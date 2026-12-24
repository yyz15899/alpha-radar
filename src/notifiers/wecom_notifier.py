"""企业微信群机器人 Webhook。"""
from __future__ import annotations

import logging
import os

import httpx

from src.notifiers.base import BaseNotifier

logger = logging.getLogger(__name__)

# 企微 text 上限 2048 UTF-8 字节；留余量到 2000
WECOM_TEXT_MAX_BYTES = 2000


def truncate_utf8(text: str, max_bytes: int = WECOM_TEXT_MAX_BYTES) -> str:
    """按 UTF-8 字节安全截断，不劈开多字节字符。"""
    raw = text.encode("utf-8")
    if len(raw) <= max_bytes:
        return text
    cut = raw[:max_bytes]
    while cut:
        try:
            return cut.decode("utf-8") + "…"
        except UnicodeDecodeError:
            cut = cut[:-1]
    return "…"


class WecomNotifier(BaseNotifier):
    name = "wecom"

    def __init__(self) -> None:
        self.webhook = (os.environ.get("WECOM_WEBHOOK_URL") or "").strip()

    def configured(self) -> bool:
        return bool(self.webhook)

    def format_message(self, title: str, body: str) -> str:
        content = truncate_utf8(f"{title}\n{body}")
        return str({"msgtype": "text", "text": {"content": content}})

    def send(self, title: str, body: str) -> None:
        content = truncate_utf8(f"{title}\n{body}")
        payload = {"msgtype": "text", "text": {"content": content}}
        with httpx.Client(timeout=20) as client:
            resp = client.post(self.webhook, json=payload)
            resp.raise_for_status()
            data = resp.json()
            if isinstance(data, dict) and data.get("errcode") not in (None, 0):
                raise RuntimeError(f"企业微信返回错误: {data}")
