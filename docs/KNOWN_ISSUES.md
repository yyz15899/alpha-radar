# 已知问题与出口差异（Alpha-Radar）

> 便于后续针对性改措施。详情与实测日志见 [SOURCE_RESEARCH.md](SOURCE_RESEARCH.md) 第 0、5 节。

## 1. 云端出口 IP 不固定

同一台开发机访问不同探测服务，可能看到不同出口与地区标注，例如：

| 探测服务 | 曾见出口 | 归属/标注 |
|---|---|---|
| ipinfo.io | 180.102.157.x | 江苏南京 · 中国电信 |
| ipify / ifconfig.me | 94.192.72.x | Fastly · 美国华盛顿 |
| ip-api.com | AWS 弗吉尼亚 | 美国 |
| Cloudflare | Fastly IPv6 | 访客地区标注 CN |

因此不能假设“出口一定在美国”或“一定在中国”；要以**目标站点实际返回**为准。

## 2. 已确认的地区限制

| 站点 | 现象 | 处理 |
|---|---|---|
| Yahoo / yfinance | 403，页面写明 mainland China 不可用 | 腾讯 / 新浪 / FRED 替代；Actions 美国节点再复核 |
| Anthropic 开发者文档 | 跳转 `app-unavailable-in-region` | `claude.com/changelog` + RSS / 定价页替代；Actions 再复核 |

## 3. 不一定是地区原因的失败

| 站点 | 现象 | 处理 |
|---|---|---|
| OpenAI 文档站（platform/developers） | Cloudflare「Sorry, you have been blocked」 | help.openai.com 发布说明、官网定价页、news RSS |
| 东方财富 | 502 | 新浪 / 腾讯 |
| Stooq | SSL 失败 | 新浪外盘 / FRED |
| FRED CSV + 浏览器 UA | 超时 | 改用默认 UA |
| X RSS 桥接（RSSHub / XCancel / Nitter） | 404 / 451 / 410 | 官方博客 / Changelog / Releases；不追踪个人 X |

## 4. 计划中的复核

- 第一次在 **GitHub Actions（美国 runner）** 跑通后，复核 Yahoo、Anthropic 开发者文档、OpenAI 文档站是否恢复可用。
- 若 Actions 上可用，可把对应源从「替代」升回「主源」，并在本文件与 `SOURCE_RESEARCH.md` 更新结论。

## 5. 用户已确认策略（Phase 0 验收）

见 `SOURCE_RESEARCH.md` 第 6 节：综合指数先行、替代源先行、ForexFactory + FOMC 兜底、不自动追踪个人 X。
