"""Email SMTP 推送。"""
from __future__ import annotations

import logging
import os
import smtplib
import ssl
from email.mime.multipart import MIMEMultipart
from email.mime.text import MIMEText

from src.notifiers.base import BaseNotifier

logger = logging.getLogger(__name__)


class EmailNotifier(BaseNotifier):
    name = "email"

    def __init__(self) -> None:
        self.host = (os.environ.get("SMTP_HOST") or "").strip()
        self.port = int((os.environ.get("SMTP_PORT") or "465").strip() or "465")
        self.use_ssl = (os.environ.get("SMTP_USE_SSL") or "true").strip().lower() in {"1", "true", "yes", "on"}
        self.user = (os.environ.get("SMTP_USER") or "").strip()
        self.password = (os.environ.get("SMTP_PASSWORD") or "").strip()
        self.mail_from = (os.environ.get("EMAIL_FROM") or self.user).strip()
        self.mail_to = [x.strip() for x in (os.environ.get("EMAIL_TO") or "").split(",") if x.strip()]

    def configured(self) -> bool:
        return bool(self.host and self.user and self.password and self.mail_to)

    def format_message(self, title: str, body: str) -> str:
        to = ",".join(self.mail_to) if self.mail_to else "(EMAIL_TO)"
        return (
            f"From: {self.mail_from or '(EMAIL_FROM)'}\n"
            f"To: {to}\n"
            f"Subject: {title}\n\n"
            f"{body}"
        )

    def send(self, title: str, body: str) -> None:
        msg = MIMEMultipart("alternative")
        msg["Subject"] = title
        msg["From"] = self.mail_from
        msg["To"] = ", ".join(self.mail_to)
        msg.attach(MIMEText(body, "plain", "utf-8"))
        if self.use_ssl:
            context = ssl.create_default_context()
            with smtplib.SMTP_SSL(self.host, self.port, context=context, timeout=30) as server:
                server.login(self.user, self.password)
                server.sendmail(self.mail_from, self.mail_to, msg.as_string())
        else:
            with smtplib.SMTP(self.host, self.port, timeout=30) as server:
                server.starttls(context=ssl.create_default_context())
                server.login(self.user, self.password)
                server.sendmail(self.mail_from, self.mail_to, msg.as_string())
