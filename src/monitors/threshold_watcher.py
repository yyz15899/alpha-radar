"""threshold_watcher.py —— 金融阈值报警引擎（Phase 3）

支持三类规则（在 config/finance.yaml 每个标的的 thresholds 中配置）：
  - below: 最新值 < below 时触发
  - above: 最新值 > above 时触发
  - daily_change_pct: 单日涨跌幅绝对值 >= 该值（%）时触发，即“超过 ±X%”
  - null 表示该规则未启用

静默原则：未触发不单独报警，只把检查结果汇总到日报底部；
触发时通过既有 5 个推送渠道发送强提醒，同一标的的同一规则在冷却期
（默认 24 小时）内不重复推送。dry-run 只做预览，不真正发送。
"""
from __future__ import annotations

import json
import logging
from dataclasses import dataclass, field
from datetime import datetime, timedelta, timezone
from pathlib import Path
from typing import Any, Iterable

from src.collectors.finance_data import Quote
from src.notifiers.base import BaseNotifier, NotifyResult, dispatch

logger = logging.getLogger(__name__)

SH_TZ = timezone(timedelta(hours=8))
RULES = ("below", "above", "daily_change_pct")
RULE_LABEL = {"below": "跌破下限", "above": "突破上限", "daily_change_pct": "单日涨跌幅超限"}


@dataclass
class ThresholdHit:
    instrument_id: str
    name: str
    rule: str
    threshold: float
    value: float | None
    change_pct: float | None
    quote_date: str
    key: str = ""
    suppressed: bool = False
    last_alert_at: str = ""

    def describe(self) -> str:
        if self.rule == "below":
            return f"{self.name} 最新 {self.value} 跌破下限 {self.threshold}"
        if self.rule == "above":
            return f"{self.name} 最新 {self.value} 突破上限 {self.threshold}"
        pct = "—" if self.change_pct is None else f"{self.change_pct:+.2f}%"
        return f"{self.name} 单日涨跌幅 {pct}，超过 ±{self.threshold}%"


@dataclass
class ThresholdReport:
    hits: list[ThresholdHit] = field(default_factory=list)  # 本次需要推送
    suppressed: list[ThresholdHit] = field(default_factory=list)  # 触发但处于冷却期
    checked: list[str] = field(default_factory=list)  # 已启用规则的检查描述
    disabled_count: int = 0  # 未启用（null）的规则数
    enabled_count: int = 0
    notify_results: list[NotifyResult] = field(default_factory=list)


def _num(x: Any) -> float | None:
    if x is None or x == "":
        return None
    try:
        return float(x)
    except (TypeError, ValueError):
        return None


def load_rules(cfg: dict[str, Any]) -> dict[str, dict[str, float | None]]:
    rules: dict[str, dict[str, float | None]] = {}
    for group in ("indices", "macro"):
        for item in cfg.get(group) or []:
            if not item.get("enabled", True):
                continue
            th = item.get("thresholds") or {}
            rules[str(item.get("id"))] = {r: _num(th.get(r)) for r in RULES}
    return rules


def evaluate(quotes: Iterable[Quote], rules: dict[str, dict[str, float | None]]) -> tuple[list[ThresholdHit], list[str], int, int]:
    hits: list[ThresholdHit] = []
    checked: list[str] = []
    disabled = 0
    enabled = 0
    for q in quotes:
        r = rules.get(q.id)
        if not r:
            continue
        for rule in RULES:
            th = r.get(rule)
            if th is None:
                disabled += 1
                continue
            enabled += 1
            if q.status != "ok" or q.value is None:
                checked.append(f"- {q.name} · {RULE_LABEL[rule]} {th}：行情缺失，跳过")
                continue
            triggered = False
            if rule == "below":
                triggered = q.value < th
            elif rule == "above":
                triggered = q.value > th
            elif rule == "daily_change_pct":
                triggered = q.change_pct is not None and abs(q.change_pct) >= abs(th)
            state = "触发" if triggered else "未触发"
            if rule == "daily_change_pct":
                cur = "—" if q.change_pct is None else f"{q.change_pct:+.2f}%"
                checked.append(f"- {q.name} · 单日涨跌幅 ±{abs(th)}%：当前 {cur} → {state}")
            else:
                checked.append(f"- {q.name} · {RULE_LABEL[rule]} {th}：当前 {q.value} → {state}")
            if triggered:
                hits.append(
                    ThresholdHit(
                        instrument_id=q.id,
                        name=q.name,
                        rule=rule,
                        threshold=th,
                        value=q.value,
                        change_pct=q.change_pct,
                        quote_date=q.quote_date,
                        key=f"{q.id}:{rule}",
                    )
                )
    return hits, checked, disabled, enabled


class CooldownState:
    def __init__(self, path: Path) -> None:
        self.path = path
        self.data: dict[str, str] = {}
        if path.is_file():
            try:
                raw = json.loads(path.read_text(encoding="utf-8"))
                if isinstance(raw, dict):
                    self.data = {str(k): str(v) for k, v in raw.items()}
            except Exception as e:  # noqa: BLE001
                logger.warning("阈值冷却状态读取失败，按空状态处理: %s", e)

    def in_cooldown(self, key: str, now: datetime, hours: float) -> tuple[bool, str]:
        last = self.data.get(key)
        if not last:
            return False, ""
        try:
            t = datetime.fromisoformat(last)
        except ValueError:
            return False, ""
        if t.tzinfo is None:
            t = t.replace(tzinfo=SH_TZ)
        return (now - t) < timedelta(hours=hours), last

    def mark(self, key: str, now: datetime) -> None:
        self.data[key] = now.isoformat(timespec="seconds")

    def save(self) -> None:
        self.path.parent.mkdir(parents=True, exist_ok=True)
        self.path.write_text(json.dumps(self.data, ensure_ascii=False, indent=2), encoding="utf-8")


def build_alert_text(hits: list[ThresholdHit], now: datetime) -> tuple[str, str]:
    title = f"⚠️ Alpha-Radar 金融阈值强提醒（{len(hits)} 条）"
    lines = [f"检查时间：{now.strftime('%Y-%m-%d %H:%M')}（北京时间）", ""]
    for h in hits:
        lines.append(f"- {h.describe()}（数据日期 {h.quote_date or '—'}）")
    lines.append("")
    lines.append("同一阈值 24 小时冷却期内不会重复提醒。仅供参考，不构成投资建议。")
    return title, "\n".join(lines)


def check_thresholds(
    quotes: list[Quote],
    cfg: dict[str, Any],
    *,
    state_path: Path,
    dry_run: bool = False,
    now: datetime | None = None,
    rules_override: dict[str, dict[str, float | None]] | None = None,
    notifiers: Iterable[BaseNotifier] | None = None,
    persist: bool = True,
) -> ThresholdReport:
    now = now or datetime.now(SH_TZ)
    cooldown_h = float((cfg.get("defaults") or {}).get("alert_cooldown_hours", 24))
    rules = rules_override if rules_override is not None else load_rules(cfg)
    hits, checked, disabled, enabled = evaluate(quotes, rules)
    report = ThresholdReport(checked=checked, disabled_count=disabled, enabled_count=enabled)

    state = CooldownState(state_path)
    for h in hits:
        cooling, last = state.in_cooldown(h.key, now, cooldown_h)
        if cooling:
            h.suppressed = True
            h.last_alert_at = last
            report.suppressed.append(h)
            logger.info("阈值触发但处于 %sh 冷却期，不重复推送: %s（上次 %s）", cooldown_h, h.describe(), last)
        else:
            report.hits.append(h)

    if report.hits:
        title, body = build_alert_text(report.hits, now)
        logger.warning("阈值强提醒 %s 条: %s", len(report.hits), "；".join(h.describe() for h in report.hits))
        # 非 dry-run 才真正发送；dry-run 强制预览
        results = dispatch(
            title,
            body,
            dry_run=True if dry_run else False,
            notifiers=notifiers,
            mock_all_formats=dry_run,
        )
        report.notify_results = results
        for r in results:
            flag = "SKIP" if r.skipped else ("OK" if r.ok else "FAIL")
            logger.info("阈值推送[%s] %s — %s", r.channel, flag, r.message)
            if dry_run and r.preview:
                logger.info("阈值推送[%s] 预览: %s", r.channel, r.preview.replace("\n", " | ")[:400])
        for h in report.hits:
            state.mark(h.key, now)
        if persist:
            state.save()
    else:
        logger.info(
            "阈值检查：启用规则 %s 条，未启用(null) %s 条，需推送 0 条，冷却抑制 %s 条 → 静默，仅汇总到日报底部",
            enabled,
            disabled,
            len(report.suppressed),
        )
    return report


def render_threshold_summary(report: ThresholdReport, cooldown_h: float = 24) -> list[str]:
    lines: list[str] = []
    if report.enabled_count == 0:
        lines.append(f"- 未配置任何阈值（{report.disabled_count} 条规则为 null，均未启用），本次无报警。")
        return lines
    lines.append(
        f"- 已启用规则 {report.enabled_count} 条；本次触发并推送 {len(report.hits)} 条；"
        f"触发但处于 {cooldown_h:g}h 冷却期 {len(report.suppressed)} 条。"
    )
    lines.extend(report.checked)
    for h in report.hits:
        lines.append(f"- 🔔 已推送强提醒：{h.describe()}")
    for h in report.suppressed:
        lines.append(f"- 🔕 冷却期内未重复推送：{h.describe()}（上次提醒 {h.last_alert_at}）")
    return lines
