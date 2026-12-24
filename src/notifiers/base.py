"""推送基类与统一调度器。"""
from __future__ import annotations

import logging
from abc import ABC, abstractmethod
from dataclasses import dataclass
from typing import Iterable

logger = logging.getLogger(__name__)


@dataclass
class NotifyResult:
    channel: str
    ok: bool
    skipped: bool = False
    message: str = ""
    preview: str = ""


class BaseNotifier(ABC):
    name: str = "base"

    @abstractmethod
    def configured(self) -> bool:
        ...

    @abstractmethod
    def format_message(self, title: str, body: str) -> str:
        """返回该渠道最终会发送的文本预览（不含密钥）。"""

    @abstractmethod
    def send(self, title: str, body: str) -> None:
        ...

    def notify(self, title: str, body: str, *, dry_run: bool = False) -> NotifyResult:
        preview = self.format_message(title, body)
        if not self.configured():
            logger.info("[%s] 未配置，跳过", self.name)
            return NotifyResult(
                self.name, ok=True, skipped=True,
                message="未配置密钥/Webhook，已跳过", preview=preview,
            )
        if dry_run:
            logger.info("[%s] dry-run：不实际发送，仅展示格式", self.name)
            return NotifyResult(
                self.name, ok=True, skipped=False,
                message="dry-run 仅预览", preview=preview,
            )
        try:
            self.send(title, body)
            return NotifyResult(self.name, ok=True, message="已发送", preview=preview)
        except Exception as e:
            logger.exception("[%s] 发送失败（已隔离）: %s", self.name, e)
            return NotifyResult(self.name, ok=False, message=str(e), preview=preview)


def build_notifiers() -> list[BaseNotifier]:
    from src.notifiers.email_notifier import EmailNotifier
    from src.notifiers.feishu_notifier import FeishuNotifier
    from src.notifiers.serverchan_notifier import ServerChanNotifier
    from src.notifiers.telegram_notifier import TelegramNotifier
    from src.notifiers.wecom_notifier import WecomNotifier

    return [
        EmailNotifier(),
        FeishuNotifier(),
        WecomNotifier(),
        ServerChanNotifier(),
        TelegramNotifier(),
    ]


def dispatch(
    title: str,
    body: str,
    *,
    dry_run: bool = False,
    notifiers: Iterable[BaseNotifier] | None = None,
    mock_all_formats: bool = False,
) -> list[NotifyResult]:
    """分发推送；单渠道失败不影响其他渠道。"""
    results: list[NotifyResult] = []
    for n in list(notifiers) if notifiers is not None else build_notifiers():
        if mock_all_formats and not n.configured():
            preview = n.format_message(title, body)
            results.append(
                NotifyResult(
                    n.name, ok=True, skipped=True,
                    message="未配置；以下为格式预览", preview=preview,
                )
            )
            flat = preview.replace("\n", " | ")[:500]
            logger.info("[%s] 格式预览: %s", n.name, flat)
            continue
        results.append(n.notify(title, body, dry_run=dry_run))
    return results
