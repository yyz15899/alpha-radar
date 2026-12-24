#!/usr/bin/env python3
"""Phase 3 离线检查：DeepSeek 摘要状态文案 + 金融源 fallback / 日历兜底（不联网、不调用付费 API）。"""
from __future__ import annotations

import os
import sys
import tempfile
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))

import src.summarizer.deepseek_client as ds  # noqa: E402
from src.models import RadarItem  # noqa: E402
from src.storage.exporter import export_daily_markdown  # noqa: E402
import src.collectors.finance_data as fd  # noqa: E402
from src.config_loader import load_yaml  # noqa: E402


def check(name: str, cond: bool, detail: str = "") -> None:
    print(f"[{'OK' if cond else 'FAIL'}] {name}" + (f" — {detail}" if detail else ""))
    if not cond:
        raise SystemExit(f"offline check failed: {name}")


def mk_items(n: int) -> list[RadarItem]:
    cats = ["github_repo", "hf_model", "hn", "rss", "release"]
    return [
        RadarItem(id=f"it:{i}", title=f"Tool {i}", url=f"https://example.com/{i}", source="t",
                  category=cats[i % len(cats)], summary=f"summary {i}")
        for i in range(n)
    ]


def header_of(items, degraded, note) -> str:
    with tempfile.TemporaryDirectory() as d:
        p = export_daily_markdown(items, "2026-12-24", out_dir=Path(d), degraded=degraded, summary_note=note)
        return p.read_text(encoding="utf-8").splitlines()[2]


def fake_settings(key: str, cap: int):
    return lambda: {"api_key": key, "base_url": "https://api.deepseek.com", "model": "deepseek-chat",
                    "timeout": 5, "max_items": cap}


def wording_checks() -> None:
    print("===== 摘要状态文案 =====")
    orig_settings = ds.deepseek_settings
    orig_client = ds.httpx.Client
    try:
        # 1) 未配置 Key
        ds.deepseek_settings = fake_settings("", 40)
        st: dict = {}
        items, degraded = ds.summarize_items(mk_items(50), status_out=st)
        s = st["status"]
        h = header_of(items, degraded, s.note())
        print("  无 Key  →", h, "| 日志:", s.log_text())
        check("无 Key 标记降级", degraded and s.mode == "no_key" and "已降级为规则提取" in h)

        # 2) dry-run 强制降级（即使有 Key）
        ds.deepseek_settings = fake_settings("dummy-not-a-real-key", 40)
        st = {}
        items, degraded = ds.summarize_items(mk_items(50), force_degrade=True, status_out=st)
        s = st["status"]
        h = header_of(items, degraded, s.note())
        print("  dry-run →", h, "| 日志:", s.log_text())
        check("dry-run 保留降级并注明 dry-run", degraded and s.mode == "dry_run" and "dry-run" in h)

        # 3) 有 Key，模拟 API 成功；50 条 > 上限 40
        class FakeResp:
            def __init__(self, payload):
                self._p = payload
            def raise_for_status(self):
                return None
            def json(self):
                import json
                ids = [r["id"] for r in json.loads(self._p["messages"][1]["content"])]
                arr = [{"id": i, "one_liner": "模拟中文精炼", "audience": "开发者", "tags": ["AI"]} for i in ids]
                return {"choices": [{"message": {"content": json.dumps(arr, ensure_ascii=False)}}]}

        class FakeClient:
            fail = False
            calls = 0
            def __init__(self, *a, **k):
                pass
            def __enter__(self):
                return self
            def __exit__(self, *a):
                return False
            def post(self, url, headers=None, json=None):
                FakeClient.calls += 1
                if FakeClient.fail:
                    raise RuntimeError("simulated API failure")
                return FakeResp(json)

        ds.httpx.Client = FakeClient
        for cap in (40, 25):
            ds.deepseek_settings = fake_settings("dummy-not-a-real-key", cap)
            FakeClient.fail = False
            st = {}
            items, degraded = ds.summarize_items(mk_items(50), status_out=st)
            s = st["status"]
            h = header_of(items, degraded, s.note())
            print(f"  上限 {cap}，API 成功 →", h, "| 日志:", s.log_text())
            check(f"上限 {cap} 溢出不算降级", (not degraded) and s.mode == "deepseek_partial")
            check(f"上限 {cap} 文案使用实际上限", f"前 {cap} 条 DeepSeek 中文精炼，其余规则归档" in h)
            check(f"上限 {cap} 不出现“已降级”", "已降级" not in h)

        # 4) 上限内全部成功
        ds.deepseek_settings = fake_settings("dummy-not-a-real-key", 40)
        st = {}
        items, degraded = ds.summarize_items(mk_items(10), status_out=st)
        s = st["status"]
        h = header_of(items, degraded, s.note())
        print("  10 条全部成功 →", repr(h), "| 日志:", s.log_text())
        check("全部成功无附加说明", (not degraded) and s.note() == "")

        # 5) API 失败
        FakeClient.fail = True
        st = {}
        items, degraded = ds.summarize_items(mk_items(50), status_out=st)
        s = st["status"]
        h = header_of(items, degraded, s.note())
        print("  API 失败 →", h, "| 日志:", s.log_text())
        check("API 失败标记降级", degraded and s.mode == "api_failed" and "API 调用失败" in h)

        # 兼容：不传 status_out 仍返回二元组
        FakeClient.fail = False
        res = ds.summarize_items(mk_items(3))
        check("返回值仍为 (items, degraded)", isinstance(res, tuple) and len(res) == 2)
    finally:
        ds.deepseek_settings = orig_settings
        ds.httpx.Client = orig_client


def fallback_checks() -> None:
    print("\n===== 金融源 fallback / 日历兜底（模拟失败，不联网） =====")
    cfg = load_yaml("finance.yaml")
    orig_get = fd.Fetcher.get
    calls: dict[str, int] = {}

    def patched_get(self, url, *, headers=None, encoding=None, label=""):
        calls[label] = calls.get(label, 0) + 1
        # 模拟：腾讯标普、FRED DGS10 主源失败
        if label in ("tencent usINX", "fred DGS10"):
            raise RuntimeError("simulated failure after 3 attempts")
        return orig_get(self, url, headers=headers, encoding=encoding, label=label)

    fd.Fetcher.get = patched_get
    try:
        quotes = fd.collect_quotes(cfg)
    finally:
        fd.Fetcher.get = orig_get
    by = {q.id: q for q in quotes}
    for q in quotes:
        print(f"  {q.id}: status={q.status} value={q.value} provider={q.provider} fallback={q.fallback_used} note={q.note}")
    check("标普主源失败后走新浪 fallback", by["sp500"].status == "ok" and by["sp500"].fallback_used
          and by["sp500"].provider.startswith("sina_quote"))
    check("美债主源失败后走新浪 fallback", by["us10y"].status == "ok" and by["us10y"].fallback_used
          and by["us10y"].provider.startswith("sina_quote"))
    check("其他标的不受影响", all(by[k].status == "ok" for k in ("nasdaq_composite", "csi300", "hstech", "gold")))
    check("禁用标的未采集", "chinext" not in by and "usdcny_fred" not in by)

    # 全部源失败：记录失败但不抛异常
    def all_fail(self, url, *, headers=None, encoding=None, label=""):
        raise RuntimeError("simulated network down")

    fd.Fetcher.get = all_fail
    try:
        snap = fd.collect_finance(cfg, "2026-12-24")
    finally:
        fd.Fetcher.get = orig_get
    check("全部源失败也不抛异常", len(snap.quotes) == 8 and all(q.status == "failed" for q in snap.quotes))
    check("日历全部失败时标记 none", snap.calendar_source == "none", snap.calendar_note[:120])
    md = fd.render_finance_markdown(snap)
    check("失败时仍能渲染日报区块", "获取失败" in md)

    # ForexFactory 失败 → FOMC 官方页兜底（FOMC 真实请求一次）
    def ff_fail(self, url, *, headers=None, encoding=None, label=""):
        if label == "forexfactory":
            raise RuntimeError("simulated ForexFactory timeout")
        return orig_get(self, url, headers=headers, encoding=encoding, label=label)

    fd.Fetcher.get = ff_fail
    try:
        from datetime import datetime
        events, src, note, labels = fd.collect_calendar(cfg, datetime.now(fd.SH_TZ).date())
    finally:
        fd.Fetcher.get = orig_get
    print(f"  ForexFactory 模拟失败 → 日历来源 {src}；note={note}")
    for e in events:
        print(f"    - {e.when} {e.title}")
    check("ForexFactory 失败时使用 FOMC 官方页兜底", src.startswith("fomc_official") and len(events) > 0)
    check("FOMC 兜底给出的是未来会议", all(e.when >= "2026-12-24" for e in events), str([e.when for e in events]))


if __name__ == "__main__":
    wording_checks()
    fallback_checks()
    print("\nALL PHASE3 OFFLINE CHECKS PASSED")
