"""共享数据模型。"""
from __future__ import annotations

from dataclasses import asdict, dataclass, field
from typing import Any


@dataclass
class RadarItem:
    """雷达采集条目（开源项目 / 资讯 / Release）。"""

    id: str  # 稳定去重键，如 github:owner/repo 或 url 哈希
    title: str
    url: str
    source: str  # 信源 id，如 new_ai_repos_30d / simonwillison
    category: str = "misc"  # github_repo / hf_model / hn / rss / release / ...
    summary: str = ""
    stars: int | None = None
    forks: int | None = None
    stars_delta: int | None = None  # 相对上次快照的星标增量
    tags: list[str] = field(default_factory=list)
    free_or_oss: str = "unknown"  # open-source / free / freemium / unknown
    chinese_one_liner: str = ""  # 一句话中文用途（摘要或降级填充）
    audience: str = ""  # 适用人群/场景
    score: int | None = None  # DeepSeek 1-5 价值分
    is_hidden_gem: bool = False  # 低星高分小众宝藏标记
    published_at: str = ""  # ISO 或可读日期
    raw: dict[str, Any] = field(default_factory=dict)

    def to_dict(self) -> dict[str, Any]:
        d = asdict(self)
        return d
