#!/usr/bin/env python3
"""Phase 3 阈值突破 + 24h 冷却去重 + 静默 模拟测试。

- 不修改 config/finance.yaml（用户阈值仍全部为 null）
- 阈值只在内存中临时覆盖（rules_override）
- 行情使用 data/dry_run/finance_snapshot.json 中最近一次 dry-run 的真实行情
- 冷却状态写入 data/dry_run/threshold_sim/，不触碰正式数据
- 推送使用记录型假渠道，绝不真正发送
"""
from __future__ import annotations

import json
import shutil
import sys
from datetime import datetime, timedelta, timezone
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))

from src.collectors.finance_data import Quote  # noqa: E402
from src.config_loader import load_yaml  # noqa: E402
from src.monitors.threshold_watcher import (  # noqa: E402
    check_thresholds,
    load_rules,
    render_threshold_summary,
)
from src.notifiers.base import BaseNotifier  # noqa: E402

SH = timezone(timedelta(hours=8))
SIM_DIR = ROOT / "data" / "dry_run" / "threshold_sim"


class RecordingNotifier(BaseNotifier):
    """假推送渠道：只记录，不联网。"""

    sent: list[tuple[str, str, str]] = []

    def __init__(self, name: str) -> None:
        self.name = name

    def configured(self) -> bool:
        return True

    def format_message(self, title: str, body: str) -> str:
        return f"{title}\n{body}"

    def send(self, title: str, body: str) -> None:
        RecordingNotifier.sent.append((self.name, title, body))


def check(name: str, cond: bool, detail: str = "") -> None:
    print(f"[{'OK' if cond else 'FAIL'}] {name}" + (f" — {detail}" if detail else ""))
    if not cond:
        raise SystemExit(f"threshold simulation failed: {name}")


def main() -> None:
    cfg = load_yaml("finance.yaml")
    real_rules = load_rules(cfg)
    print("config/finance.yaml 中的阈值（应全部为 None）:")
    for k, v in real_rules.items():
        print(f"  {k}: {v}")
    check("用户配置阈值保持 null", all(x is None for v in real_rules.values() for x in v.values()))

    snap_path = ROOT / "data" / "dry_run" / "finance_snapshot.json"
    snap = json.loads(snap_path.read_text(encoding="utf-8"))
    quotes = [Quote(**q) for q in snap["quotes"]]
    by_id = {q.id: q for q in quotes}
    print(f"\n使用 dry-run 真实行情快照 {snap_path.relative_to(ROOT)}（采集于 {snap['collected_at']}）:")
    for q in quotes:
        print(f"  {q.id}: value={q.value} change_pct={q.change_pct} date={q.quote_date} provider={q.provider}")

    if SIM_DIR.exists():
        shutil.rmtree(SIM_DIR)
    SIM_DIR.mkdir(parents=True)
    channels = [RecordingNotifier(n) for n in ("email", "feishu", "wecom", "serverchan", "telegram")]
    t0 = datetime(2026, 12, 24, 20, 40, tzinfo=SH)

    sp = by_id["sp500"].value
    gold_pct = by_id["gold"].change_pct
    cny = by_id["usdcny_onshore"].value

    # ---------- 场景 A：静默（配置了阈值但都没触发） ----------
    print("\n===== 场景 A：已配置阈值但未触发 → 应静默 =====")
    rules_a = {
        "sp500": {"below": None, "above": round(sp * 1.10, 2), "daily_change_pct": None},
        "gold": {"below": None, "above": None, "daily_change_pct": round(abs(gold_pct) + 5, 2)},
        "usdcny_onshore": {"below": round(cny - 0.5, 4), "above": None, "daily_change_pct": None},
    }
    print(f"模拟阈值: {rules_a}")
    RecordingNotifier.sent.clear()
    ra = check_thresholds(
        quotes, cfg, state_path=SIM_DIR / "state_a.json", dry_run=False,
        now=t0, rules_override=rules_a, notifiers=channels,
    )
    for line in render_threshold_summary(ra):
        print("  汇总:", line)
    check("A 未触发：推送 0 条", len(ra.hits) == 0)
    check("A 未触发：没有任何渠道被调用", len(RecordingNotifier.sent) == 0, f"sent={len(RecordingNotifier.sent)}")

    # ---------- 场景 B：第一次突破 ----------
    print("\n===== 场景 B：模拟阈值突破（第一次）→ 应推送强提醒 =====")
    rules_b = {
        # 把下限设在当前标普点位之上 → 当前值“跌破下限”
        "sp500": {"below": round(sp + 100, 2), "above": None, "daily_change_pct": None},
        # 黄金单日涨跌幅阈值设为当前绝对值的一半 → 触发 ±X%
        "gold": {"below": None, "above": None, "daily_change_pct": round(abs(gold_pct) / 2, 2)},
        # 不触发的对照
        "hstech": {"below": None, "above": round(by_id["hstech"].value * 1.2, 2), "daily_change_pct": None},
    }
    print(f"模拟阈值: {rules_b}")
    RecordingNotifier.sent.clear()
    rb = check_thresholds(
        quotes, cfg, state_path=SIM_DIR / "state_b.json", dry_run=False,
        now=t0, rules_override=rules_b, notifiers=channels,
    )
    for h in rb.hits:
        print("  触发:", h.describe())
    check("B 第一次突破：推送 2 条", len(rb.hits) == 2, str([h.key for h in rb.hits]))
    names = sorted({s[0] for s in RecordingNotifier.sent})
    check("B 第一次突破：5 个渠道都收到强提醒", len(RecordingNotifier.sent) == 5 and len(names) == 5, str(names))
    check("B 冷却状态已写入 dry_run 模拟目录", (SIM_DIR / "state_b.json").is_file())
    print("  冷却状态:", (SIM_DIR / "state_b.json").read_text(encoding="utf-8").replace("\n", " "))

    # ---------- 场景 C：立刻重复 → 冷却抑制 ----------
    print("\n===== 场景 C：5 分钟后同样突破再次检查 → 应被 24h 冷却抑制 =====")
    RecordingNotifier.sent.clear()
    rc = check_thresholds(
        quotes, cfg, state_path=SIM_DIR / "state_b.json", dry_run=False,
        now=t0 + timedelta(minutes=5), rules_override=rules_b, notifiers=channels,
    )
    for h in rc.suppressed:
        print("  冷却抑制:", h.describe(), "| 上次提醒", h.last_alert_at)
    check("C 重复突破：新推送 0 条", len(rc.hits) == 0)
    check("C 重复突破：冷却抑制 2 条", len(rc.suppressed) == 2)
    check("C 重复突破：没有任何渠道被调用", len(RecordingNotifier.sent) == 0)

    # ---------- 场景 D：23h 后仍在冷却；25h 后冷却结束可再次提醒 ----------
    print("\n===== 场景 D：23h 后仍抑制；25h 后冷却结束，允许再次提醒 =====")
    RecordingNotifier.sent.clear()
    rd1 = check_thresholds(
        quotes, cfg, state_path=SIM_DIR / "state_b.json", dry_run=False,
        now=t0 + timedelta(hours=23), rules_override=rules_b, notifiers=channels,
    )
    check("D 23h 后仍被抑制", len(rd1.hits) == 0 and len(rd1.suppressed) == 2 and not RecordingNotifier.sent)
    RecordingNotifier.sent.clear()
    rd2 = check_thresholds(
        quotes, cfg, state_path=SIM_DIR / "state_b.json", dry_run=False,
        now=t0 + timedelta(hours=25), rules_override=rules_b, notifiers=channels,
    )
    check("D 25h 后冷却结束，再次推送 2 条", len(rd2.hits) == 2 and len(RecordingNotifier.sent) == 5)

    # ---------- 场景 E：dry-run 下突破 → 只预览，不真正发送 ----------
    print("\n===== 场景 E：dry-run 模式模拟突破 → 仅预览，不真正发送 =====")
    RecordingNotifier.sent.clear()
    re_ = check_thresholds(
        quotes, cfg, state_path=SIM_DIR / "state_e.json", dry_run=True,
        now=t0, rules_override=rules_b, notifiers=channels,
    )
    check("E dry-run 识别到 2 条触发", len(re_.hits) == 2)
    check("E dry-run 未真正调用 send", len(RecordingNotifier.sent) == 0, f"sent={len(RecordingNotifier.sent)}")
    check("E dry-run 生成了 5 渠道预览", len(re_.notify_results) == 5)
    for r in re_.notify_results:
        print(f"  预览[{r.channel}] {r.message}: {r.preview.replace(chr(10), ' | ')[:220]}")

    # ---------- 场景 F：真实配置（全 null）→ 静默 ----------
    print("\n===== 场景 F：使用 config/finance.yaml 真实阈值（全部 null）→ 静默 =====")
    RecordingNotifier.sent.clear()
    rf = check_thresholds(
        quotes, cfg, state_path=SIM_DIR / "state_f.json", dry_run=True,
        now=t0, notifiers=channels,
    )
    for line in render_threshold_summary(rf):
        print("  汇总:", line)
    check("F 真实配置无启用规则且静默", rf.enabled_count == 0 and not rf.hits and not RecordingNotifier.sent)

    print("\nALL PHASE3 THRESHOLD SIMULATION CHECKS PASSED")


if __name__ == "__main__":
    main()
