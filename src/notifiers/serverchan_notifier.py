"""微信 Server酱推送。"""
from __future__ import annotations

import logging
import os

import httpx

from src.notifiers.base import BaseNotifier

logger = logging.getLogger(__name__)


class ServerChanNotifier(BaseNotifier):
    name = "serverchan"

    def __init__(self) -> None:
        self.sendkey = (os.environ.get("SERVERCHAN_SENDKEY") or "").strip()

    def configured(self) -> bool:
        return bool(self.sendkey)

    def format_message(self, title: str, body: str) -> str:
        url = "https://sctapi.ftqq.com/(SENDKEY).send"
        return str({"url": url, "title": title[:100], "desp": body[:5000]})

    def send(self, title: str, body: str) -> None:
        url = f"https://sctapi.ftqq.com/{self.sendkey}.send"
        with httpx.Client(timeout=20) as client:
            resp = client.post(url, data={"title": title[:100], "desp": body[:5000]})
            resp.raise_for_status()
            data = resp.json()
            if isinstance(data, dict) and data.get("code") not in (None, 0):
                raise RuntimeError(f"Server酱返回错误: {data}")
