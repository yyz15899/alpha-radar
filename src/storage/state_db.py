"""去重状态库（SQLite）与星标/网页快照。"""
from __future__ import annotations

import json
import logging
import sqlite3
from pathlib import Path
from typing import Any, Iterable

from src.config_loader import DATA_DIR
from src.models import RadarItem

logger = logging.getLogger(__name__)

DEFAULT_DB = DATA_DIR / "state.sqlite3"


class StateDB:
    def __init__(self, path: Path | None = None) -> None:
        self.path = path or DEFAULT_DB
        self.path.parent.mkdir(parents=True, exist_ok=True)
        self._conn = sqlite3.connect(self.path)
        self._conn.row_factory = sqlite3.Row
        self._init_schema()

    def _init_schema(self) -> None:
        cur = self._conn.cursor()
        cur.executescript(
            """
            CREATE TABLE IF NOT EXISTS seen_items (
                item_id TEXT PRIMARY KEY,
                url TEXT,
                title TEXT,
                first_seen TEXT,
                last_seen TEXT,
                meta_json TEXT
            );
            CREATE TABLE IF NOT EXISTS star_snapshots (
                repo_id TEXT NOT NULL,
                day TEXT NOT NULL,
                stars INTEGER,
                PRIMARY KEY (repo_id, day)
            );
            CREATE TABLE IF NOT EXISTS page_snapshots (
                monitor_id TEXT PRIMARY KEY,
                content_hash TEXT,
                updated_at TEXT,
                excerpt TEXT,
                meta_json TEXT
            );
            """
        )
        # 兼容 Phase 1 已建表缺 meta_json 列
        cols = {
            r["name"]
            for r in cur.execute("PRAGMA table_info(page_snapshots)").fetchall()
        }
        if "meta_json" not in cols:
            cur.execute("ALTER TABLE page_snapshots ADD COLUMN meta_json TEXT")
        self._conn.commit()

    def close(self) -> None:
        self._conn.close()

    def __enter__(self) -> "StateDB":
        return self

    def __exit__(self, *args: object) -> None:
        self.close()

    def filter_new(
        self, items: Iterable[RadarItem], *, mark: bool = False, today: str = ""
    ) -> list[RadarItem]:
        """返回尚未推送/收录过的条目。mark=True 时写入 seen。"""
        cur = self._conn.cursor()
        fresh: list[RadarItem] = []
        for it in items:
            row = cur.execute(
                "SELECT item_id FROM seen_items WHERE item_id = ?", (it.id,)
            ).fetchone()
            if row:
                if mark and today:
                    cur.execute(
                        "UPDATE seen_items SET last_seen = ? WHERE item_id = ?",
                        (today, it.id),
                    )
                continue
            fresh.append(it)
            if mark and today:
                cur.execute(
                    """
                    INSERT INTO seen_items (item_id, url, title, first_seen, last_seen, meta_json)
                    VALUES (?, ?, ?, ?, ?, ?)
                    """,
                    (
                        it.id,
                        it.url,
                        it.title,
                        today,
                        today,
                        json.dumps({"source": it.source}, ensure_ascii=False),
                    ),
                )
        if mark:
            self._conn.commit()
        logger.info("去重后新条目 %s", len(fresh))
        return fresh

    def mark_seen(self, items: Iterable[RadarItem], today: str) -> None:
        self.filter_new(items, mark=True, today=today)

    def save_star_snapshot(self, item: RadarItem, day: str) -> None:
        if item.stars is None:
            return
        self._conn.execute(
            """
            INSERT INTO star_snapshots (repo_id, day, stars) VALUES (?, ?, ?)
            ON CONFLICT(repo_id, day) DO UPDATE SET stars = excluded.stars
            """,
            (item.id, day, int(item.stars)),
        )
        self._conn.commit()

    def previous_stars(self, item_id: str, before_day: str) -> int | None:
        row = self._conn.execute(
            """
            SELECT stars FROM star_snapshots
            WHERE repo_id = ? AND day < ?
            ORDER BY day DESC LIMIT 1
            """,
            (item_id, before_day),
        ).fetchone()
        return int(row["stars"]) if row else None

    def attach_star_deltas(self, items: list[RadarItem], today: str) -> list[RadarItem]:
        for it in items:
            if it.category.startswith("github") and it.stars is not None:
                prev = self.previous_stars(it.id, today)
                if prev is not None:
                    it.stars_delta = it.stars - prev
                self.save_star_snapshot(it, today)
        return items

    # ---------- 网页监控快照 ----------
    def get_page_snapshot(self, monitor_id: str) -> dict[str, Any] | None:
        row = self._conn.execute(
            "SELECT monitor_id, content_hash, updated_at, excerpt, meta_json "
            "FROM page_snapshots WHERE monitor_id = ?",
            (monitor_id,),
        ).fetchone()
        if not row:
            return None
        meta: dict[str, Any] = {}
        if row["meta_json"]:
            try:
                meta = json.loads(row["meta_json"])
            except json.JSONDecodeError:
                meta = {}
        return {
            "monitor_id": row["monitor_id"],
            "content_hash": row["content_hash"] or "",
            "updated_at": row["updated_at"] or "",
            "excerpt": row["excerpt"] or "",
            "meta": meta,
        }

    def save_page_snapshot(
        self,
        monitor_id: str,
        *,
        content_hash: str,
        updated_at: str,
        excerpt: str = "",
        meta: dict[str, Any] | None = None,
    ) -> None:
        self._conn.execute(
            """
            INSERT INTO page_snapshots (monitor_id, content_hash, updated_at, excerpt, meta_json)
            VALUES (?, ?, ?, ?, ?)
            ON CONFLICT(monitor_id) DO UPDATE SET
              content_hash = excluded.content_hash,
              updated_at = excluded.updated_at,
              excerpt = excluded.excerpt,
              meta_json = excluded.meta_json
            """,
            (
                monitor_id,
                content_hash,
                updated_at,
                excerpt[:2000],
                json.dumps(meta or {}, ensure_ascii=False),
            ),
        )
        self._conn.commit()
