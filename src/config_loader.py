"""读取 YAML 配置与环境变量。"""
from __future__ import annotations

import logging
import os
import re
from datetime import datetime, timedelta, timezone
from pathlib import Path
from typing import Any

import yaml
from dotenv import load_dotenv

logger = logging.getLogger(__name__)

ROOT = Path(__file__).resolve().parents[1]
CONFIG_DIR = ROOT / "config"
DATA_DIR = ROOT / "data"

_DAYS_AGO_RE = re.compile(r"\{days_ago_(\d+)\}")


def project_root() -> Path:
    return ROOT


def load_env(dotenv_path: Path | None = None) -> None:
    """加载 .env（若存在）。GitHub Actions 用 Secrets 注入时无需 .env。"""
    path = dotenv_path or (ROOT / ".env")
    if path.is_file():
        load_dotenv(path, override=False)
        logger.info("已加载环境变量文件: %s", path)
    else:
        logger.debug("未找到 .env，仅使用进程环境变量")


def load_yaml(name: str) -> dict[str, Any]:
    path = CONFIG_DIR / name
    if not path.is_file():
        raise FileNotFoundError(f"配置文件不存在: {path}")
    with path.open("r", encoding="utf-8") as f:
        data = yaml.safe_load(f) or {}
    if not isinstance(data, dict):
        raise ValueError(f"配置文件根节点必须是 mapping: {path}")
    return data


def expand_days_ago(text: str, *, now: datetime | None = None) -> str:
    """把 {days_ago_N} 替换为 N 天前的 YYYY-MM-DD（UTC 日期）。

    不会对 URL 做二次编码；调用方应对含字面量 '>' 的查询使用 httpx params。
    """
    if not text or "{days_ago_" not in text:
        return text
    base = now or datetime.now(timezone.utc)

    def _sub(m: re.Match[str]) -> str:
        days = int(m.group(1))
        return (base - timedelta(days=days)).strftime("%Y-%m-%d")

    return _DAYS_AGO_RE.sub(_sub, text)


def get_defaults(sources: dict[str, Any] | None = None) -> dict[str, Any]:
    src = sources if sources is not None else load_yaml("sources.yaml")
    defaults = dict(src.get("defaults") or {})
    defaults.setdefault("timeout_seconds", 20)
    defaults.setdefault("max_retries", 2)
    defaults.setdefault(
        "user_agent",
        "Mozilla/5.0 (compatible; alpha-radar/0.1; +https://github.com/)",
    )
    defaults.setdefault("max_age_days", 3)
    defaults.setdefault("max_items_per_source", 15)
    return defaults


def env(name: str, default: str = "") -> str:
    return (os.environ.get(name) or default).strip()


def env_bool(name: str, default: bool = False) -> bool:
    raw = env(name)
    if not raw:
        return default
    return raw.lower() in {"1", "true", "yes", "on"}


def env_int(name: str, default: int) -> int:
    raw = env(name)
    if not raw:
        return default
    try:
        return int(raw)
    except ValueError:
        return default


def deepseek_settings() -> dict[str, Any]:
    return {
        "api_key": env("DEEPSEEK_API_KEY"),
        "base_url": env("DEEPSEEK_BASE_URL", "https://api.deepseek.com").rstrip("/"),
        "model": env("DEEPSEEK_MODEL", "deepseek-chat"),
        "timeout": env_int("DEEPSEEK_TIMEOUT", 60),
        "max_items": env_int("DEEPSEEK_MAX_ITEMS_PER_DAY", 200),
    }


def today_str(tz_name: str | None = None) -> str:
    """按配置时区返回 YYYY-MM-DD（默认 Asia/Shanghai）。"""
    name = tz_name or env("TZ", "Asia/Shanghai")
    try:
        from zoneinfo import ZoneInfo

        now = datetime.now(ZoneInfo(name))
    except Exception:
        # Windows 偶发缺 tzdata 时回退 UTC+8
        now = datetime.now(timezone(timedelta(hours=8)))
    return now.strftime("%Y-%m-%d")

def data_paths(*, dry_run: bool = False) -> dict[str, Path]:
    """正式路径 vs dry-run 隔离路径。"""
    if dry_run:
        base = DATA_DIR / "dry_run"
        return {
            "base": base,
            "daily": base / "daily",
            "weekly": base / "weekly",
            "csv": base / "ai_projects.csv",
            "db": base / "state.sqlite3",
            "monitor_log": base / "monitor_changes",
        }
    return {
        "base": DATA_DIR,
        "daily": DATA_DIR / "daily",
        "weekly": DATA_DIR / "weekly",
        "csv": DATA_DIR / "ai_projects.csv",
        "db": DATA_DIR / "state.sqlite3",
        "monitor_log": DATA_DIR / "monitor_changes",
    }
