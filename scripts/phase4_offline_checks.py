#!/usr/bin/env python3
"""Phase 4 offline: finance block preservation + build smoke."""
from __future__ import annotations

import sys
import tempfile
from pathlib import Path

ROOT = Path("/workspace/alpha-radar")
sys.path.insert(0, str(ROOT))

from src.models import RadarItem
from src.storage.exporter import FINANCE_END, FINANCE_START, export_daily_markdown, extract_finance_block


def test_preserve_finance_block() -> None:
    with tempfile.TemporaryDirectory() as td:
        out = Path(td)
        day = "2026-12-24"
        path = out / f"{day}.md"
        path.write_text(
            "# Alpha-Radar 日报 2026-12-24\n\n> old\n\n"
            f"{FINANCE_START}\n## 金融宏观快照\n\n| 标普 | 1 |\n{FINANCE_END}\n",
            encoding="utf-8",
        )
        items = [
            RadarItem(
                id="t1",
                title="demo",
                url="https://example.com/x",
                source="test",
                category="rss",
                summary="s",
                chinese_one_liner="中文一句话",
            )
        ]
        export_daily_markdown(items, day, out_dir=out, summary_note="（测试）")
        text = path.read_text(encoding="utf-8")
        assert "demo" in text
        assert "中文一句话" in text
        assert "old" not in text  # radar body replaced
        block = extract_finance_block(text)
        assert block is not None, "finance block missing"
        assert "## 金融宏观快照" in block
        assert block.strip().startswith(FINANCE_START)
        assert block.strip().endswith(FINANCE_END)
        assert text.index("demo") < text.index(FINANCE_START)
        print("OK preserve finance block")


def test_no_block_ok() -> None:
    with tempfile.TemporaryDirectory() as td:
        out = Path(td)
        day = "2026-12-25"
        items = [
            RadarItem(
                id="t2",
                title="n",
                url="https://example.com/n",
                source="test",
                category="hn",
                summary="s",
            )
        ]
        export_daily_markdown(items, day, out_dir=out)
        text = (out / f"{day}.md").read_text(encoding="utf-8")
        assert FINANCE_START not in text
        print("OK no block")


if __name__ == "__main__":
    test_preserve_finance_block()
    test_no_block_ok()
    print("all exporter tests passed")
