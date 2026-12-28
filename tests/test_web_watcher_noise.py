#!/usr/bin/env python3
"""网页监控降噪回归：相对时间、导航/页脚/促销卡抖动不得误报，真实正文变化仍要检出。"""
from __future__ import annotations

import sys
import tempfile
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))

from src.monitors.web_watcher import (  # noqa: E402
    EXTRACT_VERSION,
    _DEFAULT_IGNORE,
    _compile_ignores,
    _extract_html,
    _extract_raw_embedded,
    content_hash,
    normalize_text,
    run_web_monitors,
)
from src.storage.state_db import StateDB  # noqa: E402


IGNORE = _compile_ignores(list(_DEFAULT_IGNORE))


def _norm_html(raw: str, selector: str = "") -> str:
    return normalize_text(_extract_html(raw, selector=selector), IGNORE, kind="html")


def _hash_html(raw: str, selector: str = "") -> str:
    return content_hash(_norm_html(raw, selector=selector))


OPENAI_NOTES_HOURS = """<!DOCTYPE html>
<html><body>
<header>OpenAI Support</header>
<article>
  <h1>Model Release Notes</h1>
  <p>Review OpenAI model releases, capability updates, retirements, and changes to the Model Spec.</p>
  <div>Updated: 15 hours ago</div>
  <h2>December 23, 2026</h2>
  <p>Retiring GPT-5.6 Sol and Terra in ChatGPT and Codex</p>
  <p>Like o3, o3-pro has access to tools, and waiting a few minutes is worth the tradeoff.</p>
  <p>Updated authority levels</p>
</article>
<footer>OpenAI Help Center</footer>
</body></html>
"""

OPENAI_NOTES_MINUTES = OPENAI_NOTES_HOURS.replace(
    "Updated: 15 hours ago", "Updated: 6 minutes ago"
)

OPENAI_NOTES_REAL_CHANGE = OPENAI_NOTES_MINUTES.replace(
    "Retiring GPT-5.6 Sol and Terra in ChatGPT and Codex",
    "Retiring GPT-5.6 Sol and Terra in ChatGPT and Codex, plus a new GPT-6.4 preview",
)


def _claude_page(*, variant: str, main_body: str, title: str) -> str:
    if variant == "promo":
        nav = """
        <a>More from Claude</a>
        <div>Product announcement</div>
        <div>Introducing Claude Duet</div>
        <div>Claude Duet is now available on Pro, Max, Ultra, and Team plans in supported countries, with no waitlist.</div>
        <div>Docs and reference</div>
        <div>Learn and community</div>
        <div>Featured story</div>
        <div>Stripe</div>
        <div>Stripe deploys Claude Code to 1,370 engineers with zero-configuration enterprise rollout</div>
        <div>Solutions</div>
        <div>Palo Alto Networks</div>
        """
    else:
        nav = """
        <a>Customers</a>
        <a>Connect</a>
        """
    return f"""<!DOCTYPE html>
<html><body>
<header>
  <nav>
    <a>Skip to main content</a>
    {nav}
  </nav>
</header>
<main id="main-content">
  <h1>{title}</h1>
  {main_body}
</main>
<footer>
  <div>© 2026 Anthropic PBC</div>
  <a>Privacy choices</a>
  <a>Changelog</a>
</footer>
</body></html>
"""


CHANGELOG_MAIN = """
  <p>New features and improvements across Claude.</p>
  <article>
    <time>Dec 22, 2026</time>
    <h2>Projects can now message each other</h2>
    <p>You can now let one project message your other projects, in beta on Pro, Max, and Ultra plans.</p>
  </article>
"""

CHANGELOG_MAIN_UPDATED = CHANGELOG_MAIN.replace(
    "Projects can now message each other",
    "Projects can now message each other and share files",
)

PRICING_MAIN = """
  <p>Individual</p>
  <h2>Pro</h2>
  <p>For everyday work</p>
  <p>$17</p>
  <p>Per month with annual subscription discount</p>
  <p>Limited usage every 5 hours and every week</p>
  <h2>Enterprise</h2>
  <p>For large businesses operating at scale</p>
  <p>Contact sales</p>
"""

PRICING_MAIN_AB = PRICING_MAIN.replace(
    "For large businesses operating at scale",
    "For teams of 20+ with security or compliance needs",
)

PRICING_MAIN_REAL = PRICING_MAIN.replace("<p>$17</p>", "<p>$18</p>")

PRICING_IGNORE = _compile_ignores(
    list(_DEFAULT_IGNORE)
    + [
        r"For teams of 20\+ with security or compliance needs",
        r"For large businesses operating at scale",
    ]
)


def test_relative_time_same_hash() -> None:
    a = _norm_html(OPENAI_NOTES_HOURS, "article")
    b = _norm_html(OPENAI_NOTES_MINUTES, "article")
    assert a == b, (a, b)
    assert content_hash(a) == content_hash(b)
    assert "hours ago" not in a
    assert "minutes ago" not in a
    assert "Updated authority levels" in a
    assert "waiting a few minutes is worth the tradeoff" in a
    print("PASS relative-time variants normalize to the same hash")


def test_relative_time_plus_real_change_detected() -> None:
    old = _hash_html(OPENAI_NOTES_HOURS, "article")
    new = _hash_html(OPENAI_NOTES_REAL_CHANGE, "article")
    assert old != new
    text = _norm_html(OPENAI_NOTES_REAL_CHANGE, "article")
    assert "GPT-6.4 preview" in text
    print("PASS real changelog edit still detected alongside relative-time change")


def test_claude_chrome_oscillation_ignored() -> None:
    promo = _claude_page(variant="promo", main_body=CHANGELOG_MAIN, title="Changelog")
    compact = _claude_page(variant="compact", main_body=CHANGELOG_MAIN, title="Changelog")
    # 无 selector 时也应去掉 header/footer 外壳
    assert _hash_html(promo) == _hash_html(compact)
    # 配置中的 main selector 同样稳定
    assert _hash_html(promo, "main") == _hash_html(compact, "main")
    text = _norm_html(promo, "main")
    assert "Projects can now message each other" in text
    assert "More from Claude" not in text
    assert "Introducing Claude Duet" not in text
    assert "Customers" not in text
    print("PASS Claude nav/header/footer/promo oscillation does not change hash")


def test_claude_real_changelog_edit_detected() -> None:
    old = _claude_page(variant="promo", main_body=CHANGELOG_MAIN, title="Changelog")
    new = _claude_page(variant="compact", main_body=CHANGELOG_MAIN_UPDATED, title="Changelog")
    assert _hash_html(old, "main") != _hash_html(new, "main")
    assert "share files" in _norm_html(new, "main")
    print("PASS real Claude changelog edit still detected")


def test_claude_pricing_chrome_and_ab_copy() -> None:
    promo = _claude_page(variant="promo", main_body=PRICING_MAIN, title="Pricing")
    compact = _claude_page(variant="compact", main_body=PRICING_MAIN_AB, title="Pricing")
    a = normalize_text(_extract_html(promo, selector="main"), PRICING_IGNORE, kind="html")
    b = normalize_text(_extract_html(compact, selector="main"), PRICING_IGNORE, kind="html")
    assert content_hash(a) == content_hash(b)
    assert "$17" in a and "every 5 hours and every week" in a
    real = _claude_page(variant="promo", main_body=PRICING_MAIN_REAL, title="Pricing")
    c = normalize_text(_extract_html(real, selector="main"), PRICING_IGNORE, kind="html")
    assert content_hash(a) != content_hash(c)
    assert "$18" in c
    print("PASS Claude pricing chrome/A-B copy ignored, real price edit detected")


def _openai_pricing_page(*, seat_block: str, cookie_label: str, api_rate: str) -> str:
    return f"""<!DOCTYPE html>
<html><body>
<main>
  <h1>Business Pricing</h1>
  <div>{seat_block}</div>
  <p>$20 per paid Standard seat and $100 per paid Premium seat per month, pooled up to $500 per workspace.</p>
  <p>{api_rate}</p>
  <p>$0.15 / 1M tokens for cached inputs</p>
  <p>GPT-6.3 Astra</p>
</main>
<footer>
  <button>{cookie_label}</button>
</footer>
<script>
self.__next_f.push([1, "{{\\"title\\":\\"GPT-6.3 Astra\\",\\"description\\":\\"{api_rate}\\"}}"])
</script>
</body></html>
"""


USD_SEATS = """
  <div>$20</div>
  <div>$20/month if billed annually. $25/month if billed monthly.</div>
  <div>$100</div>
  <div>$100/month if billed annually. $125/month if billed monthly.</div>
"""
CAD_SEATS = """
  <div>CA$27</div>
  <div>CA$27/month if billed annually. CA$34/month if billed monthly.</div>
  <div>CA$135</div>
  <div>CA$135/month if billed annually. CA$170/month if billed monthly.</div>
"""
JPY_SEATS = """
  <div>¥3,050</div>
  <div>¥3,050/month if billed annually. ¥3,850/month if billed monthly.</div>
  <div>¥15,250</div>
  <div>¥15,250/month if billed annually. ¥19,250/month if billed monthly.</div>
"""


def _norm_openai_pricing(raw: str) -> str:
    extracted = _extract_raw_embedded(raw)
    return normalize_text(
        extracted,
        IGNORE,
        kind="raw",
        drop_seat_prices=True,
    )


def test_openai_pricing_currency_and_cookie_jitter_same_hash() -> None:
    usd = _openai_pricing_page(
        seat_block=USD_SEATS,
        cookie_label="Your privacy choices",
        api_rate="$2.50 / 1M tokens",
    )
    cad = _openai_pricing_page(
        seat_block=CAD_SEATS,
        cookie_label="Manage Cookies",
        api_rate="$2.50 / 1M tokens",
    )
    jpy = _openai_pricing_page(
        seat_block=JPY_SEATS,
        cookie_label="Manage Cookies",
        api_rate="$2.50 / 1M tokens",
    )
    n_usd = _norm_openai_pricing(usd)
    n_cad = _norm_openai_pricing(cad)
    n_jpy = _norm_openai_pricing(jpy)
    assert content_hash(n_usd) == content_hash(n_cad) == content_hash(n_jpy)
    for text in (n_usd, n_cad, n_jpy):
        assert "$2.50 / 1M tokens" in text
        assert "$0.15 / 1M tokens for cached inputs" in text
        assert "CA$" not in text
        assert "¥" not in text
        assert "Your privacy choices" not in text
        assert "Manage Cookies" not in text
        assert "$20/month if billed annually" not in text
    print("PASS OpenAI pricing USD/CAD/JPY seat prices and cookie labels normalize to the same hash")


def test_openai_pricing_real_api_rate_change_detected() -> None:
    old = _openai_pricing_page(
        seat_block=USD_SEATS,
        cookie_label="Your privacy choices",
        api_rate="$2.50 / 1M tokens",
    )
    new = _openai_pricing_page(
        seat_block=CAD_SEATS,
        cookie_label="Manage Cookies",
        api_rate="$2.75 / 1M tokens",
    )
    n_old = _norm_openai_pricing(old)
    n_new = _norm_openai_pricing(new)
    assert content_hash(n_old) != content_hash(n_new)
    assert "$2.75 / 1M tokens" in n_new
    # 未打开 drop_seat_prices 时，Claude 这类订阅价监控仍应看到席位价
    claude_like = normalize_text("$20\n$17\nPro", IGNORE, kind="html")
    assert "$20" in claude_like and "$17" in claude_like
    print("PASS real OpenAI API token price change still detected")


def test_extract_version_rebaseline_no_alert() -> None:
    html = OPENAI_NOTES_HOURS
    with tempfile.TemporaryDirectory() as td:
        td_path = Path(td)
        page = td_path / "notes.html"
        page.write_text(html, encoding="utf-8")
        change_dir = td_path / "monitor_changes"
        db_path = td_path / "state.sqlite3"
        paths = {
            "base": td_path,
            "daily": td_path / "daily",
            "weekly": td_path / "weekly",
            "csv": td_path / "ai_projects.csv",
            "db": db_path,
            "monitor_log": change_dir,
        }
        mon_cfg = {
            "defaults": {"timeout_seconds": 5, "max_retries": 0, "ignore_patterns": []},
            "monitors": [
                {
                    "id": "fixture_notes",
                    "name": "fixture notes",
                    "url": str(page),
                    "enabled": True,
                    "extract": "html_text",
                    "selector": "article",
                }
            ],
        }

        import src.monitors.web_watcher as ww

        orig = ww.load_yaml
        ww.load_yaml = lambda name: mon_cfg  # type: ignore[assignment]
        try:
            rc = run_web_monitors(dry_run=True, paths=paths)
            assert rc == 0
            db = StateDB(path=db_path)
            snap = db.get_page_snapshot("fixture_notes")
            assert snap is not None
            assert snap["meta"].get("extract_version") == EXTRACT_VERSION
            # 模拟升级前旧快照：无 extract_version，且哈希故意不同
            db.save_page_snapshot(
                "fixture_notes",
                content_hash="old-hash",
                updated_at=snap["updated_at"],
                excerpt=snap["excerpt"],
                meta={"url": str(page), "kind": "html"},
            )
            db.close()
            rc = run_web_monitors(dry_run=True, paths=paths)
            assert rc == 0
            db = StateDB(path=db_path)
            snap2 = db.get_page_snapshot("fixture_notes")
            db.close()
            assert snap2 is not None
            assert snap2["content_hash"] != "old-hash"
            assert snap2["meta"].get("extract_version") == EXTRACT_VERSION
            assert snap2["meta"].get("rebaseline") is True
            leftovers = list(change_dir.glob("*_fixture_notes.md"))
            assert leftovers == [], leftovers
        finally:
            ww.load_yaml = orig
    print("PASS extract-version upgrade rebaselines without change alert")


def main() -> int:
    tests = [
        test_relative_time_same_hash,
        test_relative_time_plus_real_change_detected,
        test_claude_chrome_oscillation_ignored,
        test_claude_real_changelog_edit_detected,
        test_claude_pricing_chrome_and_ab_copy,
        test_openai_pricing_currency_and_cookie_jitter_same_hash,
        test_openai_pricing_real_api_rate_change_detected,
        test_extract_version_rebaseline_no_alert,
    ]
    failed = 0
    for fn in tests:
        try:
            fn()
        except Exception as exc:  # noqa: BLE001
            failed += 1
            print(f"FAIL {fn.__name__}: {exc}")
    print(f"web_watcher_noise: {len(tests) - failed}/{len(tests)} passed")
    return 0 if failed == 0 else 1


if __name__ == "__main__":
    raise SystemExit(main())
