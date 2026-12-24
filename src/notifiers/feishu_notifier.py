"""飞书群机器人 Webhook（可选签名）。"""
from __future__ import annotations

import base64
import hashlib
import hmac
import logging
import os
import time

import httpx

from src.notifiers.base import BaseNotifier

logger = logging.getLogger(__name__)


class FeishuNotifier(BaseNotifier):
    name = "feishu"

    def __init__(self) -> None:
        self.webhook = (os.environ.get("FEISHU_WEBHOOK_URL") or "").strip()
        self.secret = (os.environ.get("FEISHU_WEBHOOK_SECRET") or "").strip()

    def configured(self) -> bool:
        return bool(self.webhook)

    def format_message(self, title: str, body: str) -> str:
        text = f"{title}\n{body}"
        payload = {"msg_type": "text", "content": {"text": text[:4000]}}
        if self.secret:
            payload["hint"] = "会附加 timestamp + sign（密钥不展示）"
        return str(payload)

    def _sign(self, timestamp: str) -> str:
        string_to_sign = f"{timestamp}\n{self.secret}"
        digest = hmac.new(string_to_sign.encode("utf-8"), digestmod=hashlib.sha256).digest()
        return base64.b64encode(digest).decode("utf-8")

    def send(self, title: str, body: str) -> None:
        text = f"{title}\n{body}"[:4000]
        payload: dict = {"msg_type": "text", "content": {"text": text}}
        if self.secret:
            ts = str(int(time.time()))
            payload["timestamp"] = ts
            payload["sign"] = self._sign(ts)
        with httpx.Client(timeout=20) as client:
            resp = client.post(self.webhook, json=payload)
            resp.raise_for_status()
            data = resp.json()
            if isinstance(data, dict) and data.get("code") not in (None, 0):
                raise RuntimeError(f"飞书返回错误: {data}")
