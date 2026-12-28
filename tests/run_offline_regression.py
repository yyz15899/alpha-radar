#!/usr/bin/env python3
"""Phase 5 一键离线回归：radar/monitor/finance/weekly/build + 无 Key 降级 + 密钥扫描。

用法（仓库根目录）:
  python tests/run_offline_regression.py

设计：
  - 默认不调用付费 DeepSeek（强制降级 / 清空 Key）
  - 不真实推送（dry-run / mock）
  - 实际执行 `--mode radar --dry-run`（需外网；失败且未加 --require-network 记 SKIP）
  - 实际执行 `--mode monitor --dry-run`，用 ALPHA_RADAR_MONITOR_FORCE/IDS=fixture_local_changelog 只跑本地夹具
  - 两者都比对正式 data/ 的 sha256，确认 dry-run 不污染正式目录
  - radar/finance 若外网不可用则记为 SKIP 而非失败（可用 --require-network 强制）
  - weekly / build / 文案 / slug / 密钥扫描必须通过
"""
from __future__ import annotations

import argparse
import csv
import json
import os
import re
import shutil
import sqlite3
import subprocess
import sys
import tempfile
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))

PASS = 0
FAIL = 0
SKIP = 0


def ok(msg: str) -> None:
    global PASS
    PASS += 1
    print(f"  PASS  {msg}")


def fail(msg: str) -> None:
    global FAIL
    FAIL += 1
    print(f"  FAIL  {msg}")


def skip(msg: str) -> None:
    global SKIP
    SKIP += 1
    print(f"  SKIP  {msg}")


def section(title: str) -> None:
    print(f"\n=== {title} ===")


def test_slug_ascii() -> None:
    section("extension slugId ASCII-only")
    popup = ROOT / "extension" / "popup.js"
    js = r'''
const fs = require('fs');
const vm = require('vm');
const src = fs.readFileSync(process.argv[1], 'utf8');
const start = src.indexOf('function slugId');
if (start < 0) { console.error('missing'); process.exit(2); }
let i = start;
let braces = 0;
let started = false;
for (; i < src.length; i++) {
  if (src[i] === '{') { braces++; started = true; }
  else if (src[i] === '}') { braces--; if (started && braces === 0) { i++; break; } }
}
const fn = src.slice(start, i);
const ctx = {};
vm.runInNewContext(fn + '; this.slugId = slugId;', ctx);
const samples = ['中文标题', 'Hello 世界', '!!!', '', 'OpenAI GPT', '测试Test123'];
for (const s of samples) {
  const id = ctx.slugId(s, 'https://example.com/x');
  if (!/^ext_[a-z0-9_]+_[a-z0-9]+$/.test(id)) {
    console.error('bad id', JSON.stringify(s), id);
    process.exit(1);
  }
  if (/[^\x00-\x7f]/.test(id)) {
    console.error('non-ascii', id);
    process.exit(1);
  }
}
const idEmpty = ctx.slugId('你好世界', '');
if (!idEmpty.startsWith('ext_page_')) {
  console.error('expected page fallback', idEmpty);
  process.exit(1);
}
console.log('slug_ok');
''';
    r = subprocess.run(
        ["node", "-e", js, str(popup)],
        capture_output=True,
        text=True,
        cwd=str(ROOT),
    )
    if r.returncode == 0 and "slug_ok" in r.stdout:
        ok("slugId ASCII-only + page fallback")
    else:
        fail(f"slugId: {(r.stderr or r.stdout)[:500]}")


def test_summary_status_notes() -> None:
    section("DeepSeek SummaryStatus notes")
    from src.summarizer.deepseek_client import SummaryStatus

    assert "未配置 Key" in SummaryStatus(mode="no_key", degraded=True).note()
    assert "降级" in SummaryStatus(mode="no_key", degraded=True).note()
    assert "API" in SummaryStatus(mode="api_failed", degraded=True, api_items=2, rule_items=5).note()
    note = SummaryStatus(mode="deepseek_partial", api_items=40, rule_items=60, cap=40).note()
    assert "40" in note and "规则归档" in note and "降级" not in note
    dry = SummaryStatus(mode="dry_run", degraded=True).note()
    assert "dry-run" in dry.lower() or "规则提取" in dry
    ok("SummaryStatus 文案区分 cap / missing / fail / dry-run")


def test_finance_block_preserve() -> None:
    section("export_daily_markdown preserves finance block")
    from src.models import RadarItem
    from src.storage.exporter import FINANCE_END, FINANCE_START, export_daily_markdown, extract_finance_block

    with tempfile.TemporaryDirectory() as td:
        out = Path(td)
        day = "2026-12-24"
        (out / f"{day}.md").write_text(
            f"# old\n\n{FINANCE_START}\n## 金融宏观快照\n\nok\n{FINANCE_END}\n",
            encoding="utf-8",
        )
        items = [
            RadarItem(
                id="t1", title="demo", url="https://example.com/x",
                source="test", category="rss", summary="s", chinese_one_liner="中文",
            )
        ]
        export_daily_markdown(items, day, out_dir=out, summary_note="（测试）")
        text = (out / f"{day}.md").read_text(encoding="utf-8")
        assert "demo" in text and extract_finance_block(text) is not None
        ok("finance block preserved on radar overwrite")


def test_weekly_no_state_touch(sample_dir: Path) -> None:
    section("weekly dry-run：不碰 state.sqlite3")
    from src.storage.weekly import write_weekly

    # Use temp dry_run under ROOT/data/dry_run by patching — call write_weekly with dry_run
    # Ensure formal state path mtime unchanged if exists; create sentinel
    formal_db = ROOT / "data" / "state.sqlite3"
    sentinel = ROOT / "data" / "dry_run" / "_phase5_state_sentinel.sqlite3"
    sentinel.parent.mkdir(parents=True, exist_ok=True)

    formal_mtime = formal_db.stat().st_mtime if formal_db.is_file() else None
    # Create a fake formal-like input by pointing resolve via copying into dry_run if needed
    # write_weekly reads formal first; if empty uses dry_run. We'll seed dry_run from sample.
    dry = ROOT / "data" / "dry_run"
    for name in ("ai_projects.csv", "finance_history.csv"):
        src = sample_dir / name
        if src.is_file():
            shutil.copy2(src, dry / name)
    daily_src = sample_dir / "daily"
    daily_dst = dry / "daily"
    daily_dst.mkdir(exist_ok=True)
    if daily_src.is_dir():
        for p in daily_src.glob("*.md"):
            shutil.copy2(p, daily_dst / p.name)
    ch_src = sample_dir / "monitor_changes"
    ch_dst = dry / "monitor_changes"
    ch_dst.mkdir(exist_ok=True)
    if ch_src.is_dir():
        for p in ch_src.iterdir():
            if p.is_file():
                shutil.copy2(p, ch_dst / p.name)

    # Touch a sqlite in dry_run and ensure weekly doesn't open it
    dry_db = dry / "state.sqlite3"
    conn = sqlite3.connect(dry_db)
    conn.execute("create table if not exists t(x int)")
    conn.commit()
    conn.close()
    mtime_before = dry_db.stat().st_mtime

    # Force input to dry_run by ensuring formal has no usable daily/csv — formal may be empty already
    out = write_weekly(dry_run=True, day="2026-12-24", notify=False)
    assert out.is_file(), "weekly md missing"
    text = out.read_text(encoding="utf-8")
    assert "本周最值得试的 AI 开源 Top 5" in text
    assert "网页变更汇总" in text
    assert "金融周度复盘" in text
    assert out.parent.name == "weekly"
    assert "dry_run" in str(out.resolve())

    mtime_after = dry_db.stat().st_mtime
    if mtime_after != mtime_before:
        fail(f"dry_run state.sqlite3 mtime changed {mtime_before} → {mtime_after}")
    else:
        ok("dry_run state.sqlite3 untouched")

    if formal_mtime is not None:
        if formal_db.stat().st_mtime != formal_mtime:
            fail("formal state.sqlite3 mtime changed")
        else:
            ok("formal state.sqlite3 untouched")
    else:
        ok("formal state.sqlite3 absent (untouched)")

    if "Top 5" in text or "开源" in text:
        ok(f"weekly written → {out.relative_to(ROOT)}")
    else:
        fail("weekly content missing headings")


def test_build_includes_weekly(sample_dir: Path) -> None:
    section("build 归档含周报")
    from src.web_builder.build_site import build_site

    with tempfile.TemporaryDirectory() as td:
        td_path = Path(td)
        # prepare data dir with weekly
        data = td_path / "data"
        shutil.copytree(sample_dir, data, dirs_exist_ok=True)
        weekly_dir = data / "weekly"
        weekly_dir.mkdir(exist_ok=True)
        (weekly_dir / "2026-12-24.md").write_text(
            "# Alpha-Radar 周报 2026-12-24\n\n## 本周最值得试的 AI 开源 Top 5\n",
            encoding="utf-8",
        )
        out = td_path / "site"
        build_site(data_dir=data, out_dir=out)
        idx = json.loads((out / "data" / "weekly_index.json").read_text(encoding="utf-8"))
        assert idx and idx[0]["date"] == "2026-12-24"
        assert (out / "data" / "weekly" / "2026-12-24.md").is_file()
        html = (out / "index.html").read_text(encoding="utf-8")
        assert 'rel="icon"' in html
        assert "archiveKind" in html
        ok("build weekly_index + favicon + archiveKind")


def _snapshot_formal_data() -> dict[str, tuple[int, str]]:
    """记录正式 data/（排除 data/dry_run/）每个文件的大小与 sha256，用于隔离校验。"""
    import hashlib

    base = ROOT / "data"
    snap: dict[str, tuple[int, str]] = {}
    if not base.is_dir():
        return snap
    for p in sorted(base.rglob("*")):
        if not p.is_file():
            continue
        rel = p.relative_to(base)
        if rel.parts and rel.parts[0] == "dry_run":
            continue
        snap[str(rel)] = (p.stat().st_size, hashlib.sha256(p.read_bytes()).hexdigest())
    return snap


def _formal_diff(before: dict, after: dict) -> list[str]:
    changed = []
    for k in sorted(set(before) | set(after)):
        if before.get(k) != after.get(k):
            changed.append(k)
    return changed


def _python() -> str:
    py = str(ROOT / ".venv" / "bin" / "python")
    return py if Path(py).is_file() else sys.executable


def _clean_env(**extra: str) -> dict[str, str]:
    env = os.environ.copy()
    env.pop("DEEPSEEK_API_KEY", None)
    env["TZ"] = "Asia/Shanghai"
    env.update(extra)
    return env


def test_monitor_fixture() -> None:
    section("monitor fixtures offline")
    from src.monitors.web_watcher import _extract_html, content_hash, normalize_text

    f1 = ROOT / "tests" / "fixtures" / "sample_changelog_v1.html"
    f2 = ROOT / "tests" / "fixtures" / "sample_changelog_v2.html"
    if not f1.is_file() or not f2.is_file():
        skip("fixtures missing")
        return
    t1 = normalize_text(_extract_html(f1.read_text(encoding="utf-8"), ""), [])
    t2 = normalize_text(_extract_html(f2.read_text(encoding="utf-8"), ""), [])
    assert content_hash(t1) != content_hash(t2)
    ok("fixture changelog v1≠v2")


def test_web_watcher_noise() -> None:
    section("web monitor 降噪：相对时间 / 导航外壳 / 真实变更")
    from tests.test_web_watcher_noise import (
        test_claude_chrome_oscillation_ignored,
        test_claude_pricing_chrome_and_ab_copy,
        test_claude_real_changelog_edit_detected,
        test_extract_version_rebaseline_no_alert,
        test_openai_pricing_currency_and_cookie_jitter_same_hash,
        test_openai_pricing_real_api_rate_change_detected,
        test_relative_time_plus_real_change_detected,
        test_relative_time_same_hash,
    )

    cases = [
        ("相对时间变化哈希不变", test_relative_time_same_hash),
        ("相对时间+真实正文变化仍检出", test_relative_time_plus_real_change_detected),
        ("Claude 导航/页脚/促销卡抖动不误报", test_claude_chrome_oscillation_ignored),
        ("Claude changelog 真实更新仍检出", test_claude_real_changelog_edit_detected),
        ("Claude pricing 外壳与 A/B 文案不误报、改价仍检出", test_claude_pricing_chrome_and_ab_copy),
        ("OpenAI pricing 地区货币与 Cookie 标签抖动不误报", test_openai_pricing_currency_and_cookie_jitter_same_hash),
        ("OpenAI API 真实单价变化仍检出", test_openai_pricing_real_api_rate_change_detected),
        ("提取规则升级只重建基线不告警", test_extract_version_rebaseline_no_alert),
    ]
    for label, fn in cases:
        try:
            fn()
            ok(label)
        except Exception as exc:  # noqa: BLE001
            fail(f"{label}: {exc}")


def test_degrade_without_key() -> None:
    section("无 DEEPSEEK_API_KEY 优雅降级")
    os.environ.pop("DEEPSEEK_API_KEY", None)
    from src.models import RadarItem
    from src.summarizer.deepseek_client import summarize_items

    items = [
        RadarItem(
            id=f"d{i}", title=f"T{i}", url=f"https://example.com/{i}",
            source="test", category="rss", summary="hello world AI tool",
        )
        for i in range(3)
    ]
    status: dict = {}
    out, degraded = summarize_items(items, force_degrade=False, status_out=status)
    assert degraded is True
    assert all((it.chinese_one_liner or "") for it in out)
    st = status.get("status")
    assert st is not None
    assert "未配置 Key" in st.note() or "降级" in st.note()
    ok("summarize without key → degraded rule extract")


def test_secret_scan() -> None:
    section("全仓敏感信息扫描（只报路径/类型）")
    tracked = subprocess.check_output(["git", "ls-files"], cwd=str(ROOT), text=True).splitlines()
    bad_names = []
    for rel in tracked:
        low = rel.lower()
        if low == ".env" or low.endswith("/.env"):
            bad_names.append(rel)
        if low.endswith(".pem") or low.endswith(".key"):
            bad_names.append(rel)
        if "dry_run" in low.replace("\\", "/"):
            bad_names.append(rel)
    if bad_names:
        fail(f"tracked junk/secret paths: {bad_names}")
    else:
        ok(".env / pem / dry_run 未进入 git ls-files")

    # Pattern scan on tracked text files — report type only
    patterns = [
        ("aws_access_key", re.compile(r"AKIA[0-9A-Z]{16}")),
        ("generic_private_key_header", re.compile(r"-----BEGIN (RSA |OPENSSH |EC )?PRIVATE KEY-----")),
        ("slack_token", re.compile(r"xox[baprs]-[0-9A-Za-z-]{10,}")),
        ("github_pat", re.compile(r"ghp_[A-Za-z0-9]{20,}")),
        ("github_fine_grained", re.compile(r"github_pat_[A-Za-z0-9_]{20,}")),
    ]
    findings: list[tuple[str, str]] = []
    text_ext = {".py", ".md", ".yml", ".yaml", ".json", ".txt", ".js", ".html", ".css", ".csv", ".example", ".toml"}
    for rel in tracked:
        p = ROOT / rel
        if p.suffix.lower() not in text_ext and p.name not in {".env.example", "Dockerfile"}:
            if p.suffix:
                continue
        try:
            data = p.read_text(encoding="utf-8", errors="ignore")
        except Exception:
            continue
        for kind, rx in patterns:
            if rx.search(data):
                findings.append((rel, kind))
    # .env.example may contain placeholder names only — filter obvious placeholders
    findings = [(f, k) for f, k in findings if "EXAMPLE" not in Path(f).name.upper()]
    if findings:
        for f, k in findings:
            print(f"    FINDING type={k} path={f}")
        fail(f"{len(findings)} secret-like patterns")
    else:
        ok("无真实密钥形态命中")


def test_workflows_deploy_guard() -> None:
    section("workflow deploy 保护")
    import yaml

    for name in ("daily_radar.yml", "web_monitor.yml"):
        d = yaml.safe_load((ROOT / ".github" / "workflows" / name).read_text(encoding="utf-8"))
        dep = d["jobs"]["deploy"]
        assert dep.get("continue-on-error") is True
        assert "ENABLE_PAGES_DEPLOY" in str(dep.get("if", ""))
        # commit step must be in data job, not deploy
        data_job = d["jobs"]["radar" if "radar" in d["jobs"] else "monitor"]
        steps = [s.get("name", "") for s in data_job.get("steps", [])]
        assert any("Commit" in s for s in steps)
        ok(f"{name}: deploy continue-on-error + variable gate")

    w = yaml.safe_load((ROOT / ".github" / "workflows" / "weekly_digest.yml").read_text(encoding="utf-8"))
    run_steps = "\n".join(
        s.get("run", "") for s in w["jobs"]["weekly"]["steps"] if isinstance(s, dict)
    )
    assert "--mode weekly" in run_steps
    assert "--mode radar" not in run_steps
    assert "--mode monitor" not in run_steps
    ok("weekly_digest.yml 使用 --mode weekly，不跑 radar/monitor")


def test_radar_dry_run(require_network: bool) -> None:
    section("radar 全链路：python -m src.main --mode radar --dry-run")
    before = _snapshot_formal_data()
    dry = ROOT / "data" / "dry_run"
    cmd = [_python(), "-m", "src.main", "--mode", "radar", "--dry-run"]
    print("  RUN   " + " ".join(cmd) + "  (DEEPSEEK_API_KEY 已清空，不付费)")
    try:
        r = subprocess.run(cmd, cwd=str(ROOT), env=_clean_env(), capture_output=True, text=True, timeout=600)
        rc = r.returncode
        out = (r.stdout or "") + (r.stderr or "")
    except Exception as exc:
        rc = -1
        out = f"exception: {exc}"
    for ln in out.strip().splitlines():
        if any(k in ln for k in ("采集", "合并去重", "新条目", "日报", "dry_run", "降级", "ERROR", "Traceback")):
            print("    | " + ln[:220])
    print(f"  radar --dry-run exit_code={rc}")
    after = _snapshot_formal_data()
    diff = _formal_diff(before, after)
    if rc == 0:
        ok("radar --dry-run 实际执行，exit 0")
        daily = dry / "daily"
        if daily.is_dir() and any(p.suffix == ".md" for p in daily.iterdir()):
            ok("radar dry-run 日报写入 data/dry_run/daily/")
        else:
            fail("radar dry-run 未在 data/dry_run/daily/ 生成日报")
    elif require_network:
        fail(f"radar --dry-run exit {rc}（--require-network）")
    else:
        skip(f"radar --dry-run 已执行但 exit {rc}（外网可选）")
    if diff:
        fail(f"radar dry-run 改动了正式 data/: {diff}")
    else:
        ok(f"radar dry-run 未改动正式 data/（{len(after)} 个文件，含 sha256 比对）")


def test_monitor_cli_fixture() -> None:
    section("monitor 全链路：--mode monitor --dry-run（本地夹具，离线）")
    before = _snapshot_formal_data()
    env = _clean_env(
        ALPHA_RADAR_MONITOR_FORCE="fixture_local_changelog",
        ALPHA_RADAR_MONITOR_IDS="fixture_local_changelog",
    )
    cmd = [_python(), "-m", "src.main", "--mode", "monitor", "--dry-run"]
    print("  RUN   ALPHA_RADAR_MONITOR_FORCE=fixture_local_changelog ALPHA_RADAR_MONITOR_IDS=fixture_local_changelog " + " ".join(cmd))
    r = subprocess.run(cmd, cwd=str(ROOT), env=env, capture_output=True, text=True, timeout=180)
    out = (r.stdout or "") + (r.stderr or "")
    for ln in out.strip().splitlines():
        if "fixture" in ln or "monitor" in ln.lower() or "ERROR" in ln or "Traceback" in ln:
            print("    | " + ln[:220])
    print(f"  monitor --dry-run exit_code={r.returncode}")
    if r.returncode == 0 and "fixture_local_changelog" in out:
        ok("monitor --dry-run 实际执行本地夹具，exit 0")
    else:
        fail(f"monitor --dry-run rc={r.returncode} 或输出未包含 fixture_local_changelog")
    # 其它已启用的线上监控必须被 MONITOR_IDS 过滤掉，保证离线
    m = re.search(r"监控汇总: baseline=(\d+) changed=(\d+) unchanged=(\d+) error=(\d+) skipped=(\d+)", out)
    processed = sum(int(x) for x in m.groups()[:4]) if m else -1
    fetched_others = [] if m and processed == 1 and "[fixture_local_changelog]" in out else [m.group(0) if m else "未找到监控汇总行"]
    if fetched_others:
        fail(f"monitor 夹具模式下仍处理了其它监控: {fetched_others[:3]}")
    else:
        ok(f"仅夹具监控被处理（{m.group(0)}），其它线上监控已跳过，无需外网")
    after = _snapshot_formal_data()
    diff = _formal_diff(before, after)
    formal_mc = sorted(p.name for p in (ROOT / "data" / "monitor_changes").glob("*"))
    if diff:
        fail(f"monitor dry-run 改动了正式 data/: {diff}")
    else:
        ok(f"monitor dry-run 未改动正式 data/monitor_changes（正式目录内容: {formal_mc}）")


def test_weekly_window() -> None:
    section("weekly Top 5 仅取过去 7 天")
    from src.storage.weekly import _top5_projects

    rows = [
        {"date": "2026-12-01", "name": "old-giant", "link": "https://github.com/x/old", "stars": "999999", "category": "github_repo"},
        {"date": "2026-12-17", "name": "edge-old", "link": "https://github.com/x/edge", "stars": "500000", "category": "github_repo"},
        {"date": "2026-12-18", "name": "in-a", "link": "https://github.com/x/a", "stars": "100", "category": "github_repo"},
        {"date": "2026-12-24", "name": "in-b", "link": "https://github.com/x/b", "stars": "200", "category": "github_repo"},
        {"date": "2026-12-25", "name": "future", "link": "https://github.com/x/f", "stars": "800000", "category": "github_repo"},
        {"date": "", "name": "undated", "link": "https://github.com/x/u", "stars": "700000", "category": "github_repo"},
    ]
    names = [r["name"] for r in _top5_projects(rows, "2026-12-18", "2026-12-24")]
    if names == ["in-b", "in-a"]:
        ok(f"窗口外旧行/未来行/无日期行被排除 → {names}")
    else:
        fail(f"Top 5 窗口过滤错误 → {names}")
    names2 = [r["name"] for r in _top5_projects([rows[0], rows[5]], "2026-12-18", "2026-12-24")]
    if names2 == ["undated"]:
        ok("窗口内无带日期行时，无日期行作为兜底纳入")
    else:
        fail(f"无日期兜底错误 → {names2}")


def maybe_live_dry_runs(require_network: bool) -> None:
    section("可选 live dry-run（radar/finance）")
    env = os.environ.copy()
    env.pop("DEEPSEEK_API_KEY", None)
    env["TZ"] = "Asia/Shanghai"
    py = str(ROOT / ".venv" / "bin" / "python")
    if not Path(py).is_file():
        py = sys.executable

    def run_mode(mode: str) -> int:
        return subprocess.run(
            [py, "-m", "src.main", "--mode", mode, "--dry-run"],
            cwd=str(ROOT),
            env=env,
            capture_output=True,
            text=True,
            timeout=180,
        )

    for mode in ("finance",):
        try:
            r = run_mode(mode)
        except Exception as exc:
            if require_network:
                fail(f"{mode} dry-run exception: {exc}")
            else:
                skip(f"{mode} dry-run exception: {exc}")
            continue
        if r.returncode == 0:
            ok(f"{mode} dry-run exit 0")
        elif require_network:
            fail(f"{mode} dry-run rc={r.returncode}")
        else:
            skip(f"{mode} dry-run rc={r.returncode} (network optional)")


def find_sample_dir() -> Path:
    candidates = [
        Path("/workspace/phase5-sample-data"),
        Path("/workspace/phase4-sample-data"),
        ROOT / "data" / "dry_run",
    ]
    for c in candidates:
        if (c / "ai_projects.csv").is_file() or (c / "daily").is_dir():
            return c
    # minimal synthetic
    syn = Path("/tmp/alpha-radar-synth-data")
    syn.mkdir(exist_ok=True)
    (syn / "daily").mkdir(exist_ok=True)
    (syn / "daily" / "2026-12-24.md").write_text("# 日报\n\n- demo\n", encoding="utf-8")
    with (syn / "ai_projects.csv").open("w", encoding="utf-8", newline="") as f:
        w = csv.DictWriter(
            f,
            fieldnames=[
                "date", "name", "link", "stars", "stars_delta", "one_liner_zh",
                "audience", "tags", "free_or_oss", "source", "category",
            ],
        )
        w.writeheader()
        w.writerow(
            {
                "date": "2026-12-24",
                "name": "demo-agent",
                "link": "https://github.com/example/demo-agent",
                "stars": "1000",
                "stars_delta": "50",
                "one_liner_zh": "示例开源 Agent",
                "audience": "dev",
                "tags": "agent|oss",
                "free_or_oss": "开源",
                "source": "github",
                "category": "github_repo",
            }
        )
    (syn / "finance_history.csv").write_text(
        "run_date,id,name,value,unit,prev_close,change,change_pct,week_change_pct,"
        "quote_date,provider,status,fallback_used,note,collected_at\n"
        "2026-12-24,spx,标普 500,7000,,6900,100,1.4,2.0,2026-12-23,test,ok,False,,2026-12-24T12:00:00+08:00\n",
        encoding="utf-8",
    )
    (syn / "monitor_changes").mkdir(exist_ok=True)
    (syn / "monitor_changes" / "2026-12-24_demo.md").write_text(
        "# 变更 demo\n\n- at: 2026-12-24 12:00:00 +08\n\n## 摘要\n\n价格页更新\n",
        encoding="utf-8",
    )
    return syn


def main() -> int:
    ap = argparse.ArgumentParser()
    ap.add_argument("--require-network", action="store_true")
    args = ap.parse_args()
    print(f"ROOT={ROOT}")
    sample = find_sample_dir()
    print(f"sample_dir={sample}")

    test_slug_ascii()
    test_summary_status_notes()
    test_finance_block_preserve()
    test_monitor_fixture()
    test_web_watcher_noise()
    test_monitor_cli_fixture()
    test_radar_dry_run(args.require_network)
    test_degrade_without_key()
    test_weekly_window()
    test_weekly_no_state_touch(sample)
    test_build_includes_weekly(sample)
    test_workflows_deploy_guard()
    test_secret_scan()
    maybe_live_dry_runs(args.require_network)

    section("汇总")
    print(f"PASS={PASS} FAIL={FAIL} SKIP={SKIP}")
    return 0 if FAIL == 0 else 1


if __name__ == "__main__":
    raise SystemExit(main())
