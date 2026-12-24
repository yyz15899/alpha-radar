# Alpha-Radar

免费、可长期自托管的 **AI 开源情报 + 金融宏观** 雷达。

- 每日采集 GitHub / Hugging Face / HN / RSS / Release，可选 DeepSeek 中文精炼
- 网页变更监控（定价页、Changelog 等）
- 金融宏观快照与阈值提醒（指数、美债、美元、黄金、人民币、财经日历）
- 周报只读汇总（不改 `state.sqlite3`）
- 零后端静态看板（GitHub Pages）+ Chrome/Edge 极简插件
- 五渠道推送：Email SMTP / 飞书 / 企业微信 / Server酱 / Telegram  
  **未配置密钥则自动跳过，从不把密钥写进代码**

> 本仓库面向个人自用。默认 `--dry-run` 只写 `data/dry_run/`，不污染正式数据、不真实推送。

---

## 架构速览

```
config/*.yaml          信源 / 监控 / 金融阈值
        │
        ▼
src/main.py            --mode radar | monitor | finance | weekly | build
        │
        ├─ collectors/     GitHub·HF·RSS·金融行情·日历
        ├─ monitors/       网页变更 · 阈值冷却
        ├─ summarizer/     DeepSeek（无 Key / 失败 / 超限优雅降级）
        ├─ notifiers/      五渠道（dry-run 仅预览）
        ├─ storage/        日报 / CSV / 周报 / SQLite 去重
        └─ web_builder/    生成 site/ 静态看板
        │
        ▼
data/                  正式产物（Actions 可提交）
data/dry_run/          本地试跑隔离
site/                  Pages 看板输出（gitignore）
extension/             Manifest V3 插件
.github/workflows/     daily_radar / web_monitor / weekly_digest
```

时区默认 **Asia/Shanghai**。GitHub Actions 定时：

| 工作流 | 节奏 | 作用 |
|---|---|---|
| `daily_radar.yml` | 每天 UTC 00:30（北京约 08:30） | radar → finance → 提交 data → 构建/发布 Pages |
| `web_monitor.yml` | 每 6 小时 | monitor → 提交 → 构建/发布 Pages |
| `weekly_digest.yml` | 周日 UTC 12:00（北京约 20:00） | **只**跑 `--mode weekly`，不跑 radar/monitor |

Pages 部署是独立 `deploy` job，带 `continue-on-error: true`；仓库未开 Pages 或 Private 免费仓部署失败时，**不会**让前面的数据提交步骤看起来失败。可用仓库变量 `ENABLE_PAGES_DEPLOY=false` 关掉部署。

---

## 快速开始

```bash
git clone <你的仓库> && cd alpha-radar
python -m venv .venv
# Windows PowerShell: .\.venv\Scripts\Activate.ps1
source .venv/bin/activate
pip install -r requirements.txt
cp .env.example .env   # 按需填写；可以先不填 DeepSeek
python -m src.main --mode radar --dry-run
python -m src.main --mode finance --dry-run
python -m src.main --mode weekly --dry-run
python -m src.main --mode build
```

完整上线步骤见 **[docs/SETUP_GUIDE.md](docs/SETUP_GUIDE.md)**。

离线回归：

```bash
python tests/run_offline_regression.py
```

---

## 常用改配置速查

| 想改什么 | 改哪里 |
|---|---|
| GitHub / HF / RSS 信源开关与上限 | `config/sources.yaml` |
| 网页监控 URL、选择器、关键词 | `config/monitors.yaml` |
| 金融标的、阈值 `below/above/daily_change_pct`、冷却小时 | `config/finance.yaml` |
| DeepSeek 每日摘要条数上限 | 环境变量 `DEEPSEEK_MAX_ITEMS_PER_DAY`（默认 40） |
| DeepSeek 地址/模型 | `DEEPSEEK_BASE_URL` / `DEEPSEEK_MODEL`（兼容有无尾部 `/v1`） |
| 推送渠道 | `.env` 或 GitHub Secrets（名称见 `.env.example`） |
| 监控变更是否调用 DeepSeek 摘要 | Actions 变量 `ALPHA_RADAR_SUMMARIZE_DIFF=1` |
| 关闭 Pages 部署 | Actions 变量 `ENABLE_PAGES_DEPLOY=false` |
| 插件写入的 bookmarks / 监控项 | 插件设置页填 `owner/repo` + Fine-grained PAT |

阈值未触发时**不单独报警**，只汇总到日报底部；触发后默认 24h 冷却。

---

## CLI 模式

```bash
python -m src.main --mode radar [--dry-run]
python -m src.main --mode monitor [--dry-run]
python -m src.main --mode finance [--dry-run]
python -m src.main --mode weekly [--dry-run]   # 只读汇总 → data/weekly/YYYY-MM-DD.md
python -m src.main --mode build [--data-dir PATH]
```

`--dry-run`：写入 `data/dry_run/`；强制不调用 DeepSeek；推送仅预览；radar 不标记正式已读。

周报标题结构：

1. 本周最值得试的 AI 开源 Top 5  
2. 网页变更汇总  
3. 金融周度复盘  

---

## DeepSeek 行为摘要

| 情况 | 日报标注 |
|---|---|
| 未配置 Key | （DeepSeek 摘要已降级为规则提取：未配置 Key） |
| API 失败 | （DeepSeek 摘要已降级为规则提取：API 调用失败…） |
| 成功但超出每日上限 | （前 N 条 DeepSeek 中文精炼，其余规则归档）——**不算降级** |
| dry-run | （dry-run：未调用 DeepSeek，摘要为规则提取） |

官方 API：`https://api.deepseek.com`，默认模型 `deepseek-chat`。

---

## 目录

```
alpha-radar/
  config/           sources.yaml / monitors.yaml / finance.yaml
  src/              collectors / monitors / notifiers / storage / summarizer / web_builder
  data/             正式产物；dry_run/ 隔离；weekly/ 周报
  site/             看板输出（本地构建，gitignore）
  extension/        Chrome/Edge MV3 插件
  docs/             调研、已知问题、上线手册、参考图谱
  tests/            离线回归 + fixtures
  .github/workflows daily_radar / web_monitor / weekly_digest
```

---

## 文档

| 文档 | 内容 |
|---|---|
| [docs/SETUP_GUIDE.md](docs/SETUP_GUIDE.md) | 5 步上线（GitHub → Secrets → Pages → 插件 → Windows） |
| [docs/SOURCE_RESEARCH.md](docs/SOURCE_RESEARCH.md) | Phase 0 信源实测 |
| [docs/KNOWN_ISSUES.md](docs/KNOWN_ISSUES.md) | 出口 IP / 地区限制与对策 |
| [docs/AI_OPENSOURCE_MAP_2026.md](docs/AI_OPENSOURCE_MAP_2026.md) | AI Agent / 本地大模型 / 效率工具长期跟踪图谱 |
| [docs/PERSONAL_FINANCE_DATA_GUIDE.md](docs/PERSONAL_FINANCE_DATA_GUIDE.md) | 个人投资者免费数据源与风控清单 |
| [extension/README.md](extension/README.md) | 插件加载与 PAT 权限 |

---

## 安全约定

- 密钥只放 `.env` / GitHub Secrets / 浏览器 `chrome.storage.local`，永不提交
- `.env` 已在 `.gitignore`；仓库内仅保留 `.env.example` 占位名
- 插件 Token 最小权限：目标仓库 Contents 读+写
- 不登录用户主账号；不发送真实通知做验收（用 dry-run）

---

## 许可证与声明

开源自用模板。行情与网页内容版权归原站点；本项目不对投资收益作任何承诺，阈值与看板仅供个人信息整理。
