# 个人投资者免费公开数据源与风控观察清单

> 与 Alpha-Radar `config/finance.yaml` / `src/collectors/finance_data.py` 对齐。  
> **不构成投资建议。** 不编造实时价格；下列「实测」结论来自本仓库 Phase 0/3 文档与代码注释。

---

## 1. 本项目已落地的免费源

| Provider | 用途 | 关键注意（项目内已知） |
|---|---|---|
| 腾讯行情 `qt.gtimg.cn` | A/H/美股指数等 | 主源；编码 GBK |
| 新浪行情 `hq.sinajs.cn` | 指数、纽约黄金、在岸人民币、美债收益率等 | 需 `Referer: https://finance.sina.com.cn` |
| FRED CSV `fred.stlouisfed.org/graph/fredgraph.csv` | `DGS10` 十年期美债、`DTWEXBGS` 贸易加权美元等 | **不要用浏览器 UA**（会超时）；CSV 下载无需 API Key。官方 [FRED API](https://fred.stlouisfed.org/docs/api/fred/) 另需 Key，本项目不用 |
| Frankfurter `api.frankfurter.dev` | 欧元体系参考汇率，日频 fallback | Phase 0 实测 200 |
| 中证指数官网 perf API | 沪深 300 等历史 fallback | Phase 0 实测 200 |
| Yahoo Chart API | 最后手段 fallback | 中国大陆出口常 403；GitHub Actions 美国节点再复核 |
| ForexFactory 日历 JSON | 高影响财经事件 | 需超时与异常跳过；时间转北京时间 |
| FOMC 官网 | 会议日期兜底 | ForexFactory 失败时仍给下次议息窗口 |
| 东方财富 | 曾连续 502 | 配置里默认 `enabled: false` |

单源失败自动 fallback，**不阻断**主流程；全部失败时 finance 模式仍尽量写快照并返回可观测状态码。

---

## 2. 核心观察指标（与默认雷达一致）

| 主题 | 指标示例 | 为什么看 |
|---|---|---|
| 权益锚 | 标普 500、纳斯达克综合、沪深 300、恒生科技 | 风险偏好与地区映射（纳指 100 可按需在 Actions 复核后加） |
| 利率锚 | 美国 10Y（FRED `DGS10`） | 估值与美元流动性敏感 |
| 美元锚 | `DTWEXBGS` 等贸易加权美元 | 新兴市场与商品定价背景 |
| 避险/商品 | 纽约黄金 | 避险与实际利率叙事（勿单指标决策） |
| 人民币 | 美元/人民币（新浪等） | 跨境资产换算；另有 Frankfurter 类兜底 |
| 事件 | 非农、CPI、FOMC | 日历 + 官方会议日期双轨 |

阈值字段（`finance.yaml`）：

- `below` / `above`：绝对水平
- `daily_change_pct`：**单日涨跌幅绝对值**达到阈值即触发
- 默认全 `null`（不启用）；触发后 `alert_cooldown_hours`（默认 24）内去重
- 未触发不单独推送，只进日报底部汇总

---

## 3. 个人风控清单（流程向）

1. **数据新鲜度**：看 `quote_date` / `run_date`，节假日与时区（美股收盘 vs 北京时间早报）不要混用。  
2. **来源标记**：是否 fallback？FRED 是否因 UA 失败被跳过？  
3. **阈值冷静期**：避免同一突破 24h 内刷屏；冷却状态在 `finance_alert_state.json`。  
4. **多源交叉**：重大决策不要只信单一爬虫字段；对照券商/交易所官方。  
5. **密钥与推送**：SMTP/Webhook 泄露等于被人冒发「紧急行情」——只用 Secrets，渠道最小化。  
6. **法律与合规**：部分站点 ToS 限制自动化；本项目面向个人低频，请自行评估。  
7. **Yahoo/地区限制**：见 `KNOWN_ISSUES.md`；不要假设云端出口固定在美国。

---

## 4. 推荐的「最小仪表盘」字段

日报/看板底部至少要能一眼看到：

- 八个核心报价（或你启用的子集）的最新价、日涨跌、周涨跌  
- 日历：今日/近日高影响事件（北京时间）  
- 下次 FOMC 窗口  
- 若有阈值触发：标的、规则、冷却到期时间  

周报（`--mode weekly`）在此基础上做 **周度复盘表**，仍不修改 `state.sqlite3`。

---

## 5. 延伸阅读（项目内）

- `docs/SOURCE_RESEARCH.md` — 信源表与实测状态码  
- `docs/KNOWN_ISSUES.md` — 出口 IP、Yahoo/Anthropic/OpenAI 文档站等问题  
- `config/finance.yaml` — 可复制的阈值与 provider 开关  

外部权威入口（请以页面为准）：

- FRED：`https://fred.stlouisfed.org/` 与 API 文档  
- 美联储 FOMC 日历页（官方）  
- 欧洲央行参考汇率相关公开 API（Frankfurter 所基于的公开数据传统）

---

## 6. 免责声明

行情有延迟与错漏可能。Alpha-Radar 是个人信息整理工具，**不是**投顾、不是交易系统。使用阈值报警前请先空跑观察，确认不会在开盘噪声下过度触发。
