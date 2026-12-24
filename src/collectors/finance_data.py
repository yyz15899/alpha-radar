"""finance_data.py —— 免费公开金融宏观数据采集（Phase 3）

读取 config/finance.yaml，采集：
  - 核心指数：标普 500、纳斯达克综合（usIXIC）、沪深 300、恒生科技
  - 宏观与避险锚：10 年期美债收益率、美元指数（FRED 广义）、纽约黄金、美元/人民币
  - 财经日历：ForexFactory 周历 JSON（超时/异常跳过）+ 美联储 FOMC 官方日程兜底

原则：
  - 每个源最多尝试 3 次（1 次 + 2 次重试），失败即记录原因并切换 fallback，不阻断主流程
  - FRED CSV 使用客户端默认 UA（浏览器 UA 会被 FRED 挂起超时）
  - Yahoo 仅在 GitHub Actions 环境（GITHUB_ACTIONS=true）下作为最后兜底尝试，本机不请求
  - 周涨跌幅来自各源的日线历史（腾讯 K 线 / FRED 序列 / 新浪日线 / 中证官网 / Frankfurter）
"""
from __future__ import annotations

import csv
import json
import logging
import os
import re
import time
from dataclasses import asdict, dataclass, field
from datetime import date, datetime, timedelta, timezone
from pathlib import Path
from typing import Any, Callable

import httpx

from src.config_loader import DATA_DIR

logger = logging.getLogger(__name__)

SH_TZ = timezone(timedelta(hours=8))

HISTORY_FIELDS = [
    "run_date",
    "collected_at",
    "group",
    "id",
    "name",
    "value",
    "prev_close",
    "change",
    "change_pct",
    "week_change_pct",
    "quote_date",
    "unit",
    "provider",
    "fallback_used",
    "status",
    "note",
]


@dataclass
class Quote:
    id: str
    name: str
    group: str
    value: float | None = None
    prev_close: float | None = None
    change: float | None = None
    change_pct: float | None = None
    week_change_pct: float | None = None
    quote_date: str = ""
    unit: str = ""
    provider: str = ""
    fallback_used: bool = False
    status: str = "ok"  # ok / failed
    note: str = ""
    errors: list[str] = field(default_factory=list)

    def to_row(self, run_date: str, collected_at: str) -> dict[str, Any]:
        d = asdict(self)
        d.pop("errors", None)
        d["run_date"] = run_date
        d["collected_at"] = collected_at
        return d


@dataclass
class CalendarEvent:
    when: str  # 北京时间 YYYY-MM-DD HH:MM
    country: str
    title: str
    impact: str
    forecast: str = ""
    previous: str = ""
    source: str = ""


@dataclass
class FinanceSnapshot:
    run_date: str
    collected_at: str
    quotes: list[Quote] = field(default_factory=list)
    events: list[CalendarEvent] = field(default_factory=list)
    calendar_source: str = ""
    calendar_note: str = ""
    fomc_upcoming: list[str] = field(default_factory=list)


# ---------------------------------------------------------------------------
# HTTP：有限重试（最多 3 次）
# ---------------------------------------------------------------------------


class Fetcher:
    def __init__(self, timeout: float = 20.0, max_retries: int = 2) -> None:
        self.timeout = timeout
        self.attempts = max(1, min(3, int(max_retries) + 1))

    def get(
        self,
        url: str,
        *,
        headers: dict[str, str] | None = None,
        encoding: str | None = None,
        label: str = "",
    ) -> str:
        last: Exception | None = None
        for i in range(self.attempts):
            try:
                # 不传 headers 时使用 httpx 默认 UA（FRED 需要）
                with httpx.Client(timeout=self.timeout, follow_redirects=True) as client:
                    resp = client.get(url, headers=headers)
                    resp.raise_for_status()
                    if encoding:
                        return resp.content.decode(encoding, errors="replace")
                    return resp.text
            except Exception as e:  # noqa: BLE001
                last = e
                logger.warning(
                    "金融源请求失败 (%s/%s) %s: %s: %s",
                    i + 1,
                    self.attempts,
                    label or url,
                    type(e).__name__,
                    str(e)[:160],
                )
                if i + 1 < self.attempts:
                    time.sleep(min(2 ** i, 4))
        raise RuntimeError(f"{type(last).__name__}: {str(last)[:160]}") from last


def _f(x: Any) -> float | None:
    try:
        if x is None:
            return None
        s = str(x).strip().replace(",", "")
        if not s or s in {"--", "-"}:
            return None
        return float(s)
    except (TypeError, ValueError):
        return None


def _pct(cur: float | None, base: float | None) -> float | None:
    if cur is None or base in (None, 0):
        return None
    return (cur - base) / base * 100.0  # type: ignore[operator]


def _norm_date(s: str) -> str:
    s = (s or "").strip()
    m = re.match(r"(\d{4})[-/]?(\d{2})[-/]?(\d{2})", s)
    if m:
        return f"{m.group(1)}-{m.group(2)}-{m.group(3)}"
    return s


# ---------------------------------------------------------------------------
# 行情解析
# ---------------------------------------------------------------------------


def _sina_fields(text: str, symbol: str) -> list[str]:
    m = re.search(r'hq_str_' + re.escape(symbol) + r'="([^"]*)"', text)
    if not m or not m.group(1).strip():
        raise ValueError(f"新浪返回中没有 {symbol} 的数据")
    return m.group(1).split(",")


def parse_sina(text: str, symbol: str) -> dict[str, Any]:
    f = _sina_fields(text, symbol)
    if symbol.startswith("gb_"):
        # 名称,最新,涨跌幅%,时间,涨跌额,今开,最高,最低,...
        val, pct, chg = _f(f[1]), _f(f[2]), _f(f[4])
        prev = val - chg if val is not None and chg is not None else None
        return dict(value=val, prev_close=prev, change=chg, change_pct=pct, quote_date=_norm_date(f[3]))
    if symbol.startswith("rt_hk") or symbol.startswith("hk"):
        # 代码,名称,今开,昨收,最高,最低,最新,涨跌额,涨跌幅,_,_,_,_,_,_,_,日期,时间
        val, prev = _f(f[6]), _f(f[3])
        return dict(
            value=val, prev_close=prev, change=_f(f[7]), change_pct=_f(f[8]),
            quote_date=_norm_date(f[17]) if len(f) > 17 else "",
        )
    if symbol.startswith("hf_"):
        # 最新,,买,卖,最高,最低,时间,昨结算,今开,...,日期,名称
        val, prev = _f(f[0]), _f(f[7])
        chg = val - prev if val is not None and prev else None
        return dict(
            value=val, prev_close=prev, change=chg, change_pct=_pct(val, prev),
            quote_date=_norm_date(f[12]) if len(f) > 12 else "",
        )
    if symbol.startswith("fx_"):
        # 时间,买,卖,昨收,...,最新(8),名称,涨跌幅%(10),涨跌额(11),...,日期
        val = _f(f[8]) or _f(f[1])
        prev = _f(f[3])
        return dict(
            value=val, prev_close=prev, change=_f(f[11]), change_pct=_f(f[10]),
            quote_date=_norm_date(f[-1]),
        )
    if symbol.startswith("globalbd_"):
        # 名称,最新,?,?,最高,最低,?,涨跌幅%,涨跌,?,?,?,日期,时间
        val = _f(f[1])
        chg, pct = _f(f[8]), _f(f[7])
        prev = val - chg if val is not None and chg is not None else None
        return dict(value=val, prev_close=prev, change=chg, change_pct=pct, quote_date=_norm_date(f[12]))
    # A 股指数：名称,今开,昨收,最新,最高,最低,...,日期,时间
    val, prev = _f(f[3]), _f(f[2])
    chg = val - prev if val is not None and prev is not None else None
    return dict(
        value=val, prev_close=prev, change=chg, change_pct=_pct(val, prev),
        quote_date=_norm_date(f[30]) if len(f) > 30 else "",
    )


def parse_tencent(text: str, symbol: str) -> dict[str, Any]:
    m = re.search(r'v_' + re.escape(symbol) + r'="([^"]*)"', text)
    if not m or not m.group(1).strip():
        raise ValueError(f"腾讯返回中没有 {symbol} 的数据")
    f = m.group(1).split("~")
    val, prev = _f(f[3]), _f(f[4])
    chg, pct = _f(f[31]), _f(f[32])
    if chg is None and val is not None and prev is not None:
        chg = val - prev
    if pct is None:
        pct = _pct(val, prev)
    if val is None:
        raise ValueError(f"腾讯 {symbol} 价格为空")
    return dict(value=val, prev_close=prev, change=chg, change_pct=pct, quote_date=_norm_date(f[30]))


def parse_fred(text: str, series_id: str) -> list[tuple[str, float]]:
    rows: list[tuple[str, float]] = []
    reader = csv.reader(text.splitlines())
    header = next(reader, None)
    if not header or len(header) < 2:
        raise ValueError("FRED CSV 格式异常")
    for r in reader:
        if len(r) < 2:
            continue
        v = _f(r[1])
        if v is None:
            continue  # 假日空值 "."
        rows.append((_norm_date(r[0]), v))
    if not rows:
        raise ValueError(f"FRED {series_id} 无有效观测")
    return rows


def _series_quote(series: list[tuple[str, float]]) -> dict[str, Any]:
    d, v = series[-1]
    prev = series[-2][1] if len(series) >= 2 else None
    chg = v - prev if prev is not None else None
    return dict(value=v, prev_close=prev, change=chg, change_pct=_pct(v, prev), quote_date=d)


def week_change_from_series(
    series: list[tuple[str, float]],
    latest_value: float | None,
    latest_date: str,
) -> float | None:
    """周涨跌幅：最新值 相对 「最新日期往前 7 个自然日内最后一个交易日」的收盘。"""
    if latest_value is None or not series:
        return None
    try:
        ld = datetime.strptime(_norm_date(latest_date) or series[-1][0], "%Y-%m-%d").date()
    except ValueError:
        ld = datetime.strptime(series[-1][0], "%Y-%m-%d").date()
    target = ld - timedelta(days=7)
    base = None
    for d, v in series:
        try:
            dd = datetime.strptime(d, "%Y-%m-%d").date()
        except ValueError:
            continue
        if dd <= target:
            base = v
    return _pct(latest_value, base)


# ---------------------------------------------------------------------------
# 各 provider 的抓取
# ---------------------------------------------------------------------------

SINA_HEADERS = {"Referer": "https://finance.sina.com.cn"}


class FinanceCollector:
    def __init__(self, cfg: dict[str, Any]) -> None:
        self.cfg = cfg
        d = cfg.get("defaults") or {}
        self.fetcher = Fetcher(
            timeout=float(d.get("timeout_seconds", 20)),
            max_retries=int(d.get("max_retries", 2)),
        )
        self.providers = cfg.get("providers") or {}
        self._cache: dict[str, Any] = {}

    def provider_enabled(self, name: str) -> bool:
        p = self.providers.get(name)
        if p is None:
            return False
        return bool(p.get("enabled", True))

    # ---- 行情 ----
    def tencent_quote(self, symbol: str) -> dict[str, Any]:
        key = "tencent:" + symbol
        if key not in self._cache:
            url = f"https://qt.gtimg.cn/q={symbol}"
            self._cache[key] = self.fetcher.get(url, encoding="gbk", label=f"tencent {symbol}")
        return parse_tencent(self._cache[key], symbol)

    def sina_quote(self, symbol: str) -> dict[str, Any]:
        key = "sina:" + symbol
        if key not in self._cache:
            url = f"https://hq.sinajs.cn/list={symbol}"
            self._cache[key] = self.fetcher.get(
                url, headers=SINA_HEADERS, encoding="gbk", label=f"sina {symbol}"
            )
        return parse_sina(self._cache[key], symbol)

    def fred_series(self, series_id: str) -> list[tuple[str, float]]:
        key = "fred:" + series_id
        if key not in self._cache:
            start = (datetime.now(SH_TZ).date() - timedelta(days=60)).isoformat()
            url = f"https://fred.stlouisfed.org/graph/fredgraph.csv?id={series_id}&cosd={start}"
            # 关键：不带任何自定义 UA，使用 httpx 默认 UA
            text = self.fetcher.get(url, label=f"fred {series_id}")
            self._cache[key] = parse_fred(text, series_id)
        return self._cache[key]

    def fred_csv(self, series_id: str) -> dict[str, Any]:
        return _series_quote(self.fred_series(series_id))

    def frankfurter(self, base: str = "USD", symbol: str = "CNY") -> dict[str, Any]:
        series = self.frankfurter_series(base, symbol)
        return _series_quote(series)

    def frankfurter_series(self, base: str = "USD", symbol: str = "CNY") -> list[tuple[str, float]]:
        key = f"frank:{base}:{symbol}"
        if key not in self._cache:
            start = (datetime.now(SH_TZ).date() - timedelta(days=20)).isoformat()
            url = f"https://api.frankfurter.dev/v1/{start}..?base={base}&symbols={symbol}"
            data = json.loads(self.fetcher.get(url, label="frankfurter"))
            rows = []
            for d, rates in sorted((data.get("rates") or {}).items()):
                v = _f((rates or {}).get(symbol))
                if v is not None:
                    rows.append((d, v))
            if not rows:
                raise ValueError("Frankfurter 无数据")
            self._cache[key] = rows
        return self._cache[key]

    def csindex_series(self, index_code: str = "000300") -> list[tuple[str, float]]:
        key = "csindex:" + index_code
        if key not in self._cache:
            end = datetime.now(SH_TZ).date()
            start = end - timedelta(days=30)
            url = (
                "https://www.csindex.com.cn/csindex-home/perf/index-perf"
                f"?indexCode={index_code}&startDate={start:%Y%m%d}&endDate={end:%Y%m%d}"
            )
            data = json.loads(self.fetcher.get(url, label="csindex"))
            rows = []
            for r in data.get("data") or []:
                v = _f(r.get("close"))
                if v is not None:
                    rows.append((_norm_date(str(r.get("tradeDate"))), v))
            rows.sort()
            if not rows:
                raise ValueError("中证官网无数据")
            self._cache[key] = rows
        return self._cache[key]

    def csindex(self, index_code: str = "000300") -> dict[str, Any]:
        return _series_quote(self.csindex_series(index_code))

    def yahoo_chart(self, symbol: str) -> dict[str, Any]:
        url = f"https://query1.finance.yahoo.com/v8/finance/chart/{symbol}?range=1mo&interval=1d"
        data = json.loads(
            self.fetcher.get(
                url,
                headers={"User-Agent": "Mozilla/5.0 (Windows NT 10.0; Win64; x64)"},
                label=f"yahoo {symbol}",
            )
        )
        res = data["chart"]["result"][0]
        closes = res["indicators"]["quote"][0]["close"]
        ts = res["timestamp"]
        series = [
            (datetime.fromtimestamp(t, SH_TZ).date().isoformat(), float(c))
            for t, c in zip(ts, closes)
            if c is not None
        ]
        self._cache["yahoo:" + symbol] = series
        return _series_quote(series)

    # ---- 日线历史（用于周涨跌幅，失败不影响主行情） ----
    def tencent_kline(self, symbol: str) -> list[tuple[str, float]]:
        url = f"https://web.ifzq.gtimg.cn/appstock/app/kline/kline?param={symbol},day,,,15"
        data = json.loads(self.fetcher.get(url, label=f"tencent kline {symbol}"))
        node = (data.get("data") or {})
        block = node.get(symbol) or next(iter(node.values()), {})
        days = block.get("day") or block.get("qfqday") or []
        rows = [(_norm_date(r[0]), float(r[2])) for r in days if len(r) >= 3 and _f(r[2]) is not None]
        if not rows:
            raise ValueError("腾讯 K 线为空")
        return rows

    def sina_us_daily(self, symbol: str) -> list[tuple[str, float]]:
        url = f"https://stock.finance.sina.com.cn/usstock/api/jsonp.php/var/US_MinKService.getDailyK?symbol={symbol}"
        text = self.fetcher.get(url, headers=SINA_HEADERS, label=f"sina us daily {symbol}")
        m = re.search(r"\((\[.*\])\)", text, re.S)
        if not m:
            raise ValueError("新浪美股日线格式异常")
        arr = json.loads(m.group(1))
        return [(r["d"], float(r["c"])) for r in arr[-30:]]

    def sina_gold_daily(self) -> list[tuple[str, float]]:
        url = "https://stock2.finance.sina.com.cn/futures/api/jsonp.php/var/GlobalFuturesService.getGlobalFuturesDailyKLine?symbol=GC"
        text = self.fetcher.get(url, headers=SINA_HEADERS, label="sina gold daily")
        m = re.search(r"\((\[.*\])\)", text, re.S)
        if not m:
            raise ValueError("新浪黄金日线格式异常")
        arr = json.loads(m.group(1))
        return [(r["date"], float(r["close"])) for r in arr[-30:]]

    def sina_fx_daily(self, symbol: str = "fx_susdcny") -> list[tuple[str, float]]:
        url = f"https://vip.stock.finance.sina.com.cn/forex/api/jsonp.php/var/NewForexService.getDayKLine?symbol={symbol}"
        text = self.fetcher.get(url, headers=SINA_HEADERS, label="sina fx daily")
        m = re.search(r'var\("([^"]*)"\)', text)
        if not m:
            raise ValueError("新浪外汇日线格式异常")
        rows = []
        for part in m.group(1).split("|"):
            f = part.split(",")
            if len(f) >= 5 and _f(f[4]) is not None:
                rows.append((_norm_date(f[0]), float(f[4])))
        return rows[-30:]


# 每个标的的历史日线候选（按顺序尝试）
_HISTORY_PLAN: dict[str, list[tuple[str, str]]] = {
    "sp500": [("tencent_kline", "usINX"), ("sina_us_daily", ".INX")],
    "nasdaq_composite": [("tencent_kline", "usIXIC"), ("sina_us_daily", ".IXIC")],
    "csi300": [("tencent_kline", "sh000300"), ("csindex", "000300")],
    "hstech": [("tencent_kline", "hkHSTECH")],
    "chinext": [("tencent_kline", "sz399006")],
    "us10y": [("fred", "DGS10")],
    "usd_index_broad": [("fred", "DTWEXBGS")],
    "gold": [("sina_gold_daily", "GC")],
    "usdcny_onshore": [("sina_fx_daily", "fx_susdcny"), ("frankfurter", "CNY")],
    "usdcny_fred": [("fred", "DEXCHUS")],
}

# 配置里没写 fallback 时的补充兜底（仅在主源失败后使用）
_EXTRA_FALLBACKS: dict[str, list[tuple[str, str]]] = {
    "nasdaq_composite": [("sina_quote", "gb_$ixic")],
    "csi300": [("csindex", "000300")],
    "usdcny_onshore": [("fred_csv", "DEXCHUS")],
}

_YAHOO_SYMBOLS = {
    "sp500": "%5EGSPC",
    "nasdaq_composite": "%5EIXIC",
    "csi300": "000300.SS",
    "hstech": "HSTECH.HK",
    "gold": "GC%3DF",
    "usdcny_onshore": "CNY%3DX",
    "us10y": "%5ETNX",
}


def _call_quote(col: FinanceCollector, provider: str, sym: str) -> dict[str, Any]:
    if provider == "tencent_quote":
        return col.tencent_quote(sym)
    if provider == "sina_quote":
        return col.sina_quote(sym)
    if provider == "fred_csv":
        return col.fred_csv(sym)
    if provider == "frankfurter":
        return col.frankfurter("USD", "CNY")
    if provider == "csindex":
        return col.csindex(sym or "000300")
    if provider == "yahoo_chart":
        return col.yahoo_chart(sym)
    raise ValueError(f"未知 provider: {provider}")


def _symbol_for(item: dict[str, Any], provider: str, fallback: bool) -> str:
    if fallback and item.get("fallback_provider") == provider and item.get("fallback_symbol"):
        return str(item["fallback_symbol"])
    if provider == "fred_csv":
        return str(item.get("series_id") or "")
    if provider == "csindex":
        return str(item.get("index_code") or "000300")
    return str(item.get("symbol") or item.get("series_id") or "")


def _history(col: FinanceCollector, iid: str) -> tuple[list[tuple[str, float]], str]:
    for kind, arg in _HISTORY_PLAN.get(iid, []):
        try:
            if kind == "tencent_kline":
                return col.tencent_kline(arg), f"tencent_kline {arg}"
            if kind == "sina_us_daily":
                return col.sina_us_daily(arg), f"sina_us_daily {arg}"
            if kind == "csindex":
                return col.csindex_series(arg), f"csindex {arg}"
            if kind == "fred":
                return col.fred_series(arg), f"fred {arg}"
            if kind == "sina_gold_daily":
                return col.sina_gold_daily(), "sina_gold_daily"
            if kind == "sina_fx_daily":
                return col.sina_fx_daily(arg), f"sina_fx_daily {arg}"
            if kind == "frankfurter":
                return col.frankfurter_series("USD", arg), "frankfurter"
        except Exception as e:  # noqa: BLE001
            logger.info("周涨跌幅历史源 %s(%s) 不可用: %s", kind, arg, e)
    return [], ""


def collect_quotes(cfg: dict[str, Any]) -> list[Quote]:
    col = FinanceCollector(cfg)
    on_actions = os.environ.get("GITHUB_ACTIONS", "").lower() == "true"
    out: list[Quote] = []
    for group in ("indices", "macro"):
        for item in cfg.get(group) or []:
            iid = str(item.get("id"))
            name = str(item.get("name") or iid)
            if not item.get("enabled", True):
                logger.info("跳过已禁用标的: %s (%s)", iid, name)
                continue
            q = Quote(id=iid, name=name, group=group, unit=str(item.get("unit") or ""))
            chain: list[tuple[str, str]] = []
            primary = str(item.get("provider") or "")
            chain.append((primary, _symbol_for(item, primary, False)))
            fb = item.get("fallback_provider")
            if fb:
                chain.append((str(fb), _symbol_for(item, str(fb), True)))
            for extra in _EXTRA_FALLBACKS.get(iid, []):
                if extra[0] not in {c[0] for c in chain}:
                    chain.append(extra)
            if on_actions and iid in _YAHOO_SYMBOLS and "yahoo_chart" not in {c[0] for c in chain}:
                chain.append(("yahoo_chart", _YAHOO_SYMBOLS[iid]))

            for idx, (prov, sym) in enumerate(chain):
                if not col.provider_enabled(prov):
                    q.errors.append(f"{prov}: 未启用")
                    continue
                try:
                    data = _call_quote(col, prov, sym)
                    if data.get("value") is None:
                        raise ValueError("价格为空")
                    q.value = data.get("value")
                    q.prev_close = data.get("prev_close")
                    q.change = data.get("change")
                    q.change_pct = data.get("change_pct")
                    q.quote_date = data.get("quote_date") or ""
                    q.provider = f"{prov}:{sym}" if sym else prov
                    q.fallback_used = idx > 0
                    q.status = "ok"
                    break
                except Exception as e:  # noqa: BLE001
                    msg = f"{prov}:{sym} 失败 — {e}"
                    q.errors.append(msg)
                    logger.warning("[%s] %s%s", iid, msg, "，尝试 fallback" if idx + 1 < len(chain) else "")
            else:
                q.status = "failed"
                q.note = "; ".join(q.errors)[:300]
                logger.error("[%s] 所有源均失败: %s", iid, q.note)
                out.append(q)
                continue

            if q.errors:
                q.note = "fallback 原因: " + "; ".join(q.errors)[:250]
            series, hsrc = _history(col, iid)
            if series:
                q.week_change_pct = week_change_from_series(series, q.value, q.quote_date)
            if q.week_change_pct is None:
                q.note = (q.note + "; " if q.note else "") + "周涨跌幅不可用"
            logger.info(
                "[%s] %s = %s | 日涨跌 %s (%s%%) | 周涨跌 %s%% | 日期 %s | 源 %s%s",
                iid,
                name,
                _fmt(q.value),
                _fmt(q.change, signed=True),
                _fmt(q.change_pct, signed=True),
                _fmt(q.week_change_pct, signed=True),
                q.quote_date,
                q.provider,
                "（fallback）" if q.fallback_used else "",
            )
            out.append(q)
    return out


def _fmt(v: float | None, *, signed: bool = False, digits: int = 2) -> str:
    if v is None:
        return "—"
    if signed:
        return f"{v:+.{digits}f}"
    return f"{v:.{digits}f}"


# ---------------------------------------------------------------------------
# 财经日历
# ---------------------------------------------------------------------------

_IMPACT_RANK = {"Low": 1, "Medium": 2, "High": 3}
_MONTHS = {
    m: i
    for i, m in enumerate(
        ["january", "february", "march", "april", "may", "june", "july",
         "august", "september", "october", "november", "december"],
        1,
    )
}


def _to_shanghai(iso: str) -> str:
    try:
        dt = datetime.fromisoformat(iso)
        if dt.tzinfo is None:
            return dt.strftime("%Y-%m-%d %H:%M")
        return dt.astimezone(SH_TZ).strftime("%Y-%m-%d %H:%M")
    except Exception:  # noqa: BLE001
        return iso


def fetch_forexfactory(col: FinanceCollector, cal: dict[str, Any]) -> list[CalendarEvent]:
    url = str(cal.get("url"))
    # 超时 + 有限重试；失败由调用方捕获并跳过
    text = col.fetcher.get(url, label="forexfactory")
    data = json.loads(text)
    if not isinstance(data, list):
        raise ValueError("ForexFactory JSON 不是数组")
    countries = set(cal.get("filter_countries") or [])
    min_rank = _IMPACT_RANK.get(str(cal.get("min_impact") or "High"), 3)
    events: list[CalendarEvent] = []
    for row in data:
        if not isinstance(row, dict):
            continue
        c = str(row.get("country") or "")
        imp = str(row.get("impact") or "")
        if countries and c not in countries:
            continue
        if _IMPACT_RANK.get(imp, 0) < min_rank:
            continue
        events.append(
            CalendarEvent(
                when=_to_shanghai(str(row.get("date") or "")),
                country=c,
                title=str(row.get("title") or ""),
                impact=imp,
                forecast=str(row.get("forecast") or ""),
                previous=str(row.get("previous") or ""),
                source="forexfactory",
            )
        )
    events.sort(key=lambda e: e.when)
    logger.info("ForexFactory 周历：共 %s 条，筛选后高影响 %s 条", len(data), len(events))
    return events


def parse_fomc_meetings(html: str) -> list[tuple[date, date, str]]:
    """解析 federalreserve.gov FOMC 日程页，返回 [(开始日, 结束日, 标签)]。

    优先按页面结构解析（每个年份一个 panel，每次会议有 fomc-meeting__month / __date），
    可避免把“纪要发布日期”“Last Update”等误当成会议；结构变化时退回文本正则。
    """
    out: list[tuple[date, date, str]] = []
    heads = [
        (m.start(), int(m.group(1)))
        for m in re.finditer(r">\s*(20\d{2}) FOMC Meetings\s*<", html)
    ]
    for i, (pos, year) in enumerate(heads):
        end = heads[i + 1][0] if i + 1 < len(heads) else len(html)
        seg = html[pos:end]
        months = [
            (m.start(), m.group(1))
            for m in re.finditer(r'fomc-meeting__month[^>]*>\s*<strong>\s*([^<]+?)\s*</strong>', seg)
        ]
        for j, (mpos, mon_txt) in enumerate(months):
            mend = months[j + 1][0] if j + 1 < len(months) else len(seg)
            dm = re.search(r'fomc-meeting__date[^>]*>\s*([^<]+?)\s*<', seg[mpos:mend])
            if not dm:
                continue
            mon_parts = [x.strip().lower() for x in mon_txt.split("/")]
            mon = _MONTHS.get(mon_parts[0])
            if not mon:
                continue
            nums = re.findall(r"\d{1,2}", dm.group(1))
            if not nums:
                continue
            d1 = int(nums[0])
            d2 = int(nums[-1])
            end_mon = _MONTHS.get(mon_parts[-1], mon) if len(mon_parts) > 1 else mon
            if len(mon_parts) == 1 and d2 < d1:
                end_mon = mon + 1 if mon < 12 else 1
            try:
                start = date(year, mon, d1)
                finish = date(year + 1 if end_mon < mon else year, end_mon, d2)
            except ValueError:
                continue
            out.append((start, finish, f"{start.isoformat()} ~ {finish.isoformat()}"))
    if out:
        return sorted(set(out))
    return _parse_fomc_text(html)


def _parse_fomc_text(html: str) -> list[tuple[date, date, str]]:
    """文本兜底：只取每年区块中 “月份 日-日” 形式，并剔除纪要发布/更新时间。"""
    text = re.sub(r"<[^>]+>", " ", html)
    text = re.sub(r"\s+", " ", text)
    out: list[tuple[date, date, str]] = []
    year_marks = [(m.start(), int(m.group(1))) for m in re.finditer(r"(20\d{2}) FOMC Meetings", text)]
    for i, (pos, year) in enumerate(year_marks):
        end = year_marks[i + 1][0] if i + 1 < len(year_marks) else len(text)
        seg = text[pos:end]
        for cut in ("Note:", "Last Update:"):
            if cut in seg:
                seg = seg[: seg.index(cut)]
        seg = re.sub(r"\(Released[^)]*\)", " ", seg)
        pat = (
            r"\b(January|February|March|April|May|June|July|August|September|October|"
            r"November|December)(?:/(January|February|March|April|May|June|July|August|"
            r"September|October|November|December))?\s+(\d{1,2})-(\d{1,2})"
        )
        for m in re.finditer(pat, seg):
            mon = _MONTHS.get(m.group(1).lower())
            end_mon = _MONTHS.get((m.group(2) or m.group(1)).lower(), mon)
            try:
                start = date(year, mon, int(m.group(3)))
                finish = date(year + 1 if end_mon < mon else year, end_mon, int(m.group(4)))
            except (ValueError, TypeError):
                continue
            out.append((start, finish, f"{start.isoformat()} ~ {finish.isoformat()}"))
    return sorted(set(out))


def fetch_fomc(col: FinanceCollector, cal: dict[str, Any], today: date) -> tuple[list[CalendarEvent], list[str]]:
    html = col.fetcher.get(str(cal.get("url")), label="fomc")
    meetings = parse_fomc_meetings(html)
    if not meetings:
        raise ValueError("FOMC 页面未解析到会议日期")
    upcoming = [m for m in meetings if m[1] >= today]
    upcoming.sort()
    labels = [m[2] for m in upcoming[:3]]
    events = [
        CalendarEvent(
            when=m[1].isoformat(),
            country="USD",
            title=f"FOMC 议息会议 {m[2]}（决议于会议末日公布）",
            impact="High",
            source="fomc_official",
        )
        for m in upcoming[:3]
    ]
    logger.info("FOMC 官方日程：解析到 %s 次会议，未来 %s 次；最近：%s", len(meetings), len(upcoming), labels[:1])
    return events, labels


def collect_calendar(cfg: dict[str, Any], today: date) -> tuple[list[CalendarEvent], str, str, list[str]]:
    col = FinanceCollector(cfg)
    cals = {str(c.get("id")): c for c in (cfg.get("calendar") or []) if c.get("enabled", True)}
    ff = cals.get("forexfactory_week")
    fomc = cals.get("fomc_calendar")
    note = ""
    fomc_labels: list[str] = []
    if ff:
        try:
            events = fetch_forexfactory(col, ff)
            # FOMC 作为补充信息（失败不影响）
            if fomc:
                try:
                    _, fomc_labels = fetch_fomc(col, fomc, today)
                except Exception as e:  # noqa: BLE001
                    logger.info("FOMC 补充信息获取失败（忽略）: %s", e)
            return events, "forexfactory", note, fomc_labels
        except Exception as e:  # noqa: BLE001
            note = f"ForexFactory 失败已跳过: {e}"
            logger.warning("%s；切换 FOMC 官方页兜底", note)
    if fomc:
        try:
            events, fomc_labels = fetch_fomc(col, fomc, today)
            return events, "fomc_official(fallback)", note, fomc_labels
        except Exception as e:  # noqa: BLE001
            note = (note + "; " if note else "") + f"FOMC 兜底也失败: {e}"
            logger.warning("FOMC 兜底失败: %s", e)
    return [], "none", note or "未配置日历源", fomc_labels


def collect_finance(cfg: dict[str, Any], run_date: str) -> FinanceSnapshot:
    now = datetime.now(SH_TZ)
    snap = FinanceSnapshot(run_date=run_date, collected_at=now.strftime("%Y-%m-%d %H:%M:%S"))
    try:
        snap.quotes = collect_quotes(cfg)
    except Exception as e:  # noqa: BLE001
        logger.exception("金融行情采集异常（已隔离，不阻断）: %s", e)
    try:
        events, src, note, labels = collect_calendar(cfg, now.date())
        snap.events, snap.calendar_source, snap.calendar_note, snap.fomc_upcoming = events, src, note, labels
    except Exception as e:  # noqa: BLE001
        logger.exception("财经日历采集异常（已隔离）: %s", e)
        snap.calendar_source, snap.calendar_note = "none", str(e)
    return snap


# ---------------------------------------------------------------------------
# 落盘与渲染
# ---------------------------------------------------------------------------


def finance_paths(*, dry_run: bool) -> dict[str, Path]:
    base = DATA_DIR / "dry_run" if dry_run else DATA_DIR
    return {
        "base": base,
        "history": base / "finance_history.csv",
        "alert_state": base / "finance_alert_state.json",
        "snapshot": base / "finance_snapshot.json",
        "daily": base / "daily",
    }


def write_finance_history(snap: FinanceSnapshot, path: Path) -> Path:
    """同一 run_date 重复运行时覆盖当天记录，其余日期保留。"""
    path.parent.mkdir(parents=True, exist_ok=True)
    rows: list[dict[str, Any]] = []
    if path.is_file():
        with path.open("r", encoding="utf-8", newline="") as f:
            rows = [r for r in csv.DictReader(f) if r.get("run_date") != snap.run_date]
    for q in snap.quotes:
        row = q.to_row(snap.run_date, snap.collected_at)
        for k in ("value", "prev_close", "change", "change_pct", "week_change_pct"):
            if isinstance(row.get(k), float):
                row[k] = round(row[k], 4)
        rows.append({k: ("" if row.get(k) is None else row.get(k)) for k in HISTORY_FIELDS})
    with path.open("w", encoding="utf-8", newline="") as f:
        w = csv.DictWriter(f, fieldnames=HISTORY_FIELDS)
        w.writeheader()
        for r in rows:
            w.writerow({k: r.get(k, "") for k in HISTORY_FIELDS})
    logger.info("已写金融历史 %s 行（run_date=%s）→ %s", len(snap.quotes), snap.run_date, path)
    return path


def save_snapshot_json(snap: FinanceSnapshot, path: Path) -> Path:
    path.parent.mkdir(parents=True, exist_ok=True)
    payload = {
        "run_date": snap.run_date,
        "collected_at": snap.collected_at,
        "quotes": [asdict(q) for q in snap.quotes],
        "events": [asdict(e) for e in snap.events],
        "calendar_source": snap.calendar_source,
        "calendar_note": snap.calendar_note,
        "fomc_upcoming": snap.fomc_upcoming,
    }
    path.write_text(json.dumps(payload, ensure_ascii=False, indent=2), encoding="utf-8")
    return path


def render_finance_markdown(snap: FinanceSnapshot, threshold_lines: list[str] | None = None) -> str:
    lines = ["## 金融宏观快照", ""]
    lines.append(f"> 采集时间 {snap.collected_at}（北京时间）。数据来自免费公开源，仅供参考，不构成投资建议。")
    lines.append("")
    for group, title in (("indices", "### 核心指数"), ("macro", "### 宏观与避险锚")):
        qs = [q for q in snap.quotes if q.group == group]
        if not qs:
            continue
        lines.append(title)
        lines.append("")
        lines.append("| 指标 | 最新 | 日涨跌 | 日涨跌幅 | 周涨跌幅 | 数据日期 | 来源 |")
        lines.append("|---|---:|---:|---:|---:|---|---|")
        for q in qs:
            if q.status != "ok":
                lines.append(f"| {q.name} | 获取失败 | — | — | — | — | {q.note or '所有源失败'} |")
                continue
            unit = f" {q.unit}" if q.unit else ""
            digits = 4 if q.id.startswith("usdcny") else 2
            src = q.provider + ("（fallback）" if q.fallback_used else "")
            wk = "—" if q.week_change_pct is None else f"{q.week_change_pct:+.2f}%"
            pct = "—" if q.change_pct is None else f"{q.change_pct:+.2f}%"
            lines.append(
                f"| {q.name} | {_fmt(q.value, digits=digits)}{unit} | {_fmt(q.change, signed=True, digits=digits)} "
                f"| {pct} | {wk} | {q.quote_date or '—'} | {src} |"
            )
        lines.append("")
    lines.append("### 本周重要财经事件")
    lines.append("")
    if snap.calendar_source.startswith("forexfactory"):
        if snap.events:
            for e in snap.events:
                extra = []
                if e.forecast:
                    extra.append(f"预期 {e.forecast}")
                if e.previous:
                    extra.append(f"前值 {e.previous}")
                tail = f"（{'，'.join(extra)}）" if extra else ""
                lines.append(f"- {e.when} · {e.country} · {e.title} · {e.impact}{tail}")
        else:
            lines.append("- 本周无符合筛选条件（高影响）的事件")
        lines.append("")
        lines.append("<sub>来源：ForexFactory 周历公开 JSON（第三方镜像），时间为北京时间</sub>")
    elif snap.calendar_source.startswith("fomc"):
        lines.append(f"- {snap.calendar_note}")
        for e in snap.events:
            lines.append(f"- {e.title}")
    else:
        lines.append(f"- 日历暂不可用：{snap.calendar_note or '未知原因'}")
    if snap.fomc_upcoming:
        lines.append("")
        lines.append(f"- 下次 FOMC 会议：{snap.fomc_upcoming[0]}（美联储官网）")
    lines.append("")
    if threshold_lines:
        lines.append("### 阈值监控（静默汇总）")
        lines.append("")
        lines.extend(threshold_lines)
        lines.append("")
    return "\n".join(lines)
