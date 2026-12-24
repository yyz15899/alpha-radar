"""共享 HTTP 客户端（带超时与有限重试）。"""
from __future__ import annotations

import logging
import time
from typing import Any

import httpx

logger = logging.getLogger(__name__)


def request_json(
    method: str,
    url: str,
    *,
    headers: dict[str, str] | None = None,
    params: dict[str, Any] | None = None,
    timeout: float = 20.0,
    max_retries: int = 2,
) -> Any:
    last_err: Exception | None = None
    attempts = max(1, max_retries + 1)
    for i in range(attempts):
        try:
            with httpx.Client(timeout=timeout, follow_redirects=True) as client:
                resp = client.request(method, url, headers=headers, params=params)
                resp.raise_for_status()
                return resp.json()
        except Exception as e:  # noqa: BLE001 — 采集侧需吞掉并重试
            last_err = e
            logger.warning("HTTP JSON 失败 (%s/%s) %s %s: %s", i + 1, attempts, method, url, e)
            if i + 1 < attempts:
                time.sleep(min(2 ** i, 4))
    raise RuntimeError(f"HTTP JSON 最终失败: {url}") from last_err


def request_text(
    method: str,
    url: str,
    *,
    headers: dict[str, str] | None = None,
    params: dict[str, Any] | None = None,
    timeout: float = 20.0,
    max_retries: int = 2,
) -> str:
    last_err: Exception | None = None
    attempts = max(1, max_retries + 1)
    for i in range(attempts):
        try:
            with httpx.Client(timeout=timeout, follow_redirects=True) as client:
                resp = client.request(method, url, headers=headers, params=params)
                resp.raise_for_status()
                return resp.text
        except Exception as e:  # noqa: BLE001
            last_err = e
            logger.warning("HTTP TEXT 失败 (%s/%s) %s %s: %s", i + 1, attempts, method, url, e)
            if i + 1 < attempts:
                time.sleep(min(2 ** i, 4))
    raise RuntimeError(f"HTTP TEXT 最终失败: {url}") from last_err
