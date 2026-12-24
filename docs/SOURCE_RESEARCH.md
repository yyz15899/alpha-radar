# Alpha-Radar Phase 0 信源调研报告（SOURCE_RESEARCH）

- 实测时间：2026-12-24 18:00–18:30（北京时间）
- 实测方式：在云端 Linux 机器上用 Python httpx（默认带浏览器 User-Agent：Chrome 131 / Windows）逐个发起真实 HTTP GET，跟随跳转，记录状态码、响应大小和真实内容样本；部分页面另外用 Playwright + Chromium 无头浏览器渲染对比。
- 重试规则：单个源连续失败 3 次即停止重试、记录原因并寻找替代源。下文“尝试次数”均不超过 3 次。
- 本文列出的每个 URL 都实际请求过；没有实测的 URL 不写入。

## 0. 测试出口与 GitHub Actions 的差异（重要前提）

本机出口经过平台出口代理，不同探测服务看到的出口 IP 不一致：

| 探测方式 | 看到的出口 IP | 归属判断 |
|---|---|---|
| ipinfo.io | 180.102.157.15 | 中国 江苏南京，AS4134 中国电信 |
| api.ipify.org | 94.192.72.196 | Fastly；ipinfo 判为上海，ip-api 判为美国华盛顿 |
| Cloudflare trace（IPv4） | 44.208.28.141 | 美国 Ashburn，AWS us-east-1 |
| IPv6 出口 | 2a04:4e41:… / 2a09:bac5:…（Fastly） | 多个库判为中国 |

结论：**本机出口会被一部分网站当作“中国大陆 / 受限地区”**。直接证据：

- Yahoo Finance 返回 403，页面原文：“As of November 1st, 2021 Yahoo's suite of services will no longer be accessible from mainland China.”
- Anthropic 开发者文档（docs.anthropic.com / docs.claude.com / platform.claude.com）被 302 到 `https://claude.com/app-unavailable-in-region`，页面写“Claude is only available in certain regions”。
- chatgpt.com/pricing 返回 403 “Unable to load site … If you are using a VPN…”。

**GitHub Actions 托管 runner 位于美国**，所以本报告的可达性只能作为参考：
- 在本机成功的源，在 GitHub Actions 上大概率也成功（少数中国站点可能对海外 IP 限流，需上线后观察）。
- 在本机因“地区”失败的源（Yahoo、Anthropic 开发者文档、ChatGPT 定价页），在美国 runner 上**可能**可用，但 Phase 0 无法从美国节点验证，需要在 Phase 2/3 首次跑 GitHub Actions 时复核。
- OpenAI 文档站的 403 是 Cloudflare “Sorry, you have been blocked”，不一定只与地区有关，也可能针对数据中心 IP，GitHub Actions 上同样可能被拦。

---

## 1. AI 工具与开源赛道

| 信源 | URL | 用途 | 访问方式 / 鉴权 | 实测结果 | 稳定性说明 | 结论 |
|---|---|---|---|---|---|---|
| GitHub API 限额查询 | https://api.github.com/rate_limit | 查看限额 | REST，无需鉴权 | 200；未认证 core 60 次/小时，search 10 次/分钟 | 稳定 | 推荐（诊断用） |
| GitHub Search：新建 LLM 仓库 | https://api.github.com/search/repositories?q=topic:llm+created:%3E{30天前}&sort=stars&order=desc&per_page=5 | 近 30 天新建高星 LLM 项目 | REST，无需鉴权 | 200；total_count 24107；前列：walidboulanouar/freefall（42152★，2026-12-15 创建）、alesha-pro/llm.asm（9458★）、HKUDS/Game-Anything（9227★） | 有明显刷星/营销仓库（如描述含 uncensored 的项目 8564★）；`topic:llm` 范围偏宽 | 推荐，但必须加过滤（见 1.1） |
| GitHub Search：活跃 AI Agent | https://api.github.com/search/repositories?q=ai+agent+in:name,description+stars:%3E500+pushed:%3E{7天前}&sort=stars&order=desc&per_page=5 | 近期活跃的知名项目 | REST，无需鉴权 | 200；total_count 1208；前列：msitarzewski/agency-agents 177699★、langgenius/dify 163638★、langflow-ai/langflow 157464★ | 偏成熟大项目，适合周报 | 可选 |
| GitHub Trending 页面 | https://github.com/trending?since=daily | 趋势榜（含 stars today） | HTML 解析，无需鉴权 | 200；解析到 23 个仓库；前列 mlflow/mlflow 29,997★（14 stars today）、pydantic/pydantic | 无官方 API，页面结构变化会失效；日榜 AI 占比不稳定 | 备用 |
| GitHub Trending Python 周榜 | https://github.com/trending/python?since=weekly | 周趋势（含 stars this week） | HTML 解析 | 200；页面含 “stars this week” | 同上 | 备用（增速参考） |
| GitHub Releases Atom | https://github.com/huggingface/transformers/releases.atom | 仓库发版追踪 | Atom，无需鉴权，不占 API 配额 | 200；10 条；最新 “Patch release v5.27.1”（2026-12-11） | 非常稳定 | 推荐 |
| GitHub Releases Atom | https://github.com/ollama/ollama/releases.atom | 同上 | Atom | 200；最新 v0.40.26（2026-12-24） | 稳定 | 推荐 |
| GitHub Releases Atom | https://github.com/ggml-org/llama.cpp/releases.atom | 同上 | Atom | 200；10 条；最新 b13685（2026-12-24） | 发布极频繁，需只报大版本 | 推荐（需降噪） |
| GitHub Releases Atom | https://github.com/openai/openai-python/releases.atom | OpenAI SDK 更新 | Atom | 200；最新 v3.76.1（2026-12-23） | 稳定 | 推荐 |
| GitHub Releases Atom | https://github.com/openai/codex/releases.atom | Codex 更新 | Atom | 200；最新 0.181.0-alpha.15（2026-12-24） | alpha 版本多，需过滤 | 推荐（需降噪） |
| GitHub Releases Atom | https://github.com/anthropics/anthropic-sdk-python/releases.atom | Anthropic SDK 更新 | Atom | 200；最新 v2.25.0（2026-12-22） | 稳定 | 推荐 |
| GitHub Releases Atom | https://github.com/googleapis/python-genai/releases.atom | Gemini SDK 更新 | Atom | 200；最新 v3.12.0（2026-12-18） | 稳定 | 推荐 |
| GitHub Releases Atom | https://github.com/deepseek-ai/DeepSeek-V3/releases.atom | DeepSeek 仓库发版 | Atom | 200；仅 1 条 v1.0.0（2025-06-27） | 长期不更新 | 不推荐，改用 DeepSeek 文档 Change Log |
| GitHub Commits Atom | https://github.com/openai/openai-cookbook/commits/main.atom | openai-cookbook 更新 | Atom | 200 | 稳定 | 可选 |
| HF 趋势模型 | https://huggingface.co/api/models?sort=trendingScore&limit=5 | HF 趋势模型 | JSON API，无需鉴权 | 200；前列 mistralai/NemoChonk-Nano-95B-A7B-Preview（trendingScore 2218）、deepseek-ai/DeepSeek-V4.1-Flash-1214、Qwen/Qwen4-35B-A3B | 稳定 | 推荐 |
| HF 趋势 Spaces | https://huggingface.co/api/spaces?sort=trendingScore&limit=5 | 趋势 AI 应用 | JSON API | 200；前列 OpenEvals/local-llm-leaderboard（trendingScore 763） | 稳定 | 推荐 |
| HF 趋势数据集 | https://huggingface.co/api/datasets?sort=trendingScore&limit=5 | 趋势数据集 | JSON API | 200；前列含第三方整理的数据集，质量参差 | 稳定但相关性一般 | 可选（默认关闭） |
| HF 模型按 7 日点赞 | https://huggingface.co/api/models?sort=likes7d&limit=3 | 备选排序 | JSON API | 200 | 稳定 | 备用 |
| HF Daily Papers | https://huggingface.co/api/daily_papers | 每日论文 | JSON API | 200；50 条；如 “Session Master Kit: Running a Long-Lived Autonomous Loop” | 稳定，偏论文 | 可选 |
| HF 模型趋势页 | https://huggingface.co/models?sort=trending | 页面版 | HTML | 200；可见文本约 3920 字符 | 用 API 更好 | 不推荐（用 API） |
| HF Blog | https://huggingface.co/blog/feed.xml | 官方博客 | RSS | 200；100 条；最新 2026-12-21 | 稳定 | 推荐 |
| HN Firebase topstories | https://hacker-news.firebaseio.com/v0/topstories.json | HN 热门 ID | JSON，无需鉴权 | 200；返回 ID 数组 | 稳定；需逐条取详情 | 备用 |
| HN Firebase item | https://hacker-news.firebaseio.com/v0/item/1.json | 单条详情 | JSON | 200；`{"by":"pg",…,"title":"Y Combinator"}` | 稳定 | 备用 |
| HN Algolia 最新 AI | https://hn.algolia.com/api/v1/search_by_date?query=AI&tags=story&hitsPerPage=5 | HN AI 相关新帖 | JSON | 200；返回标题、points、时间；多数 1–3 分 | 稳定；噪音多，需按分数过滤 | 推荐（配合 min_points） |
| HN Algolia 首页 | https://hn.algolia.com/api/v1/search?tags=front_page&hitsPerPage=5 | HN 首页 | JSON | 200；如 “Moonshot Kimi 3.2 Flash” 517 分 | 稳定 | 推荐 |
| HNRSS 首页 | https://hnrss.org/frontpage | HN RSS | RSS（第三方） | 200；20 条 | 第三方服务 | 备用 |
| Simon Willison | https://simonwillison.net/atom/everything/ | 独立开发者博客 | Atom | 200；30 条；最新 2026-12-23 | 稳定、更新频繁 | 推荐 |
| OpenAI News | https://openai.com/news/rss.xml | OpenAI 官方新闻 | RSS | 200；1492 条；最新 “Animating worlds”（2026-12-23） | 稳定；文件较大（约 0.9 MB） | 推荐 |
| Google AI Blog | https://blog.google/technology/ai/rss/ | Google 官方 AI 博客 | RSS | 200；20 条；最新 2026-12-21 | 稳定 | 推荐 |
| Google DeepMind | https://deepmind.google/blog/rss.xml | DeepMind 新闻 | RSS | 200；100 条；最新 2026-12-22 | 稳定 | 推荐 |
| Latent Space | https://www.latent.space/feed | AI 工程 newsletter | RSS | 200；20 条；最新 2026-12-24 | 稳定；文件约 1.2 MB | 推荐 |
| Lil'Log | https://lilianweng.github.io/index.xml | 技术长文 | RSS | 200；53 条；最新 2026-07-04 | 更新少 | 可选 |
| Ahead of AI | https://magazine.sebastianraschka.com/feed | 研究解读 | RSS | 200；20 条；最新 2026-12-21 | 稳定；文件约 2.6 MB | 可选 |
| arXiv cs.AI | https://rss.arxiv.org/rss/cs.AI | 论文 | RSS | 200；453 条 | 量大、噪音高 | 可选（默认关闭） |
| GitHub Blog AI | https://github.blog/ai-and-ml/feed/ | GitHub 官方 AI 博客 | RSS | 200；10 条；最新 2026-12-22 | 稳定 | 推荐 |
| Product Hunt | https://www.producthunt.com/feed | 新产品 | Atom | 200；50 条；最新 2026-12-23 | 不全是 AI | 可选（默认关闭） |
| Anthropic News RSS（猜测地址） | https://www.anthropic.com/news/rss.xml | Anthropic 新闻 RSS | RSS | 404 | 该地址不存在 | 改用 https://www.anthropic.com/news 页面（200）或 https://claude.com/changelog/rss.xml（200） |
| Import AI | https://importai.substack.com/feed | 周报 | RSS | 200；20 条；最新 2026-12-07 | 稳定、周更 | 可选 |
| Interconnects | https://www.interconnects.ai/feed | 开源模型评论 | RSS | 200；20 条；最新 2026-12-19 | 稳定 | 可选 |
| Ollama Blog | https://ollama.com/blog/rss.xml | Ollama 官方博客 | RSS | 200；64 条；最新 2026-11-16 | 稳定 | 推荐 |
| Qwen Blog | https://qwenlm.github.io/blog/index.xml | Qwen 官方博客 | RSS | 200；44 条；最新 2025-09-23 | 已一年多未更新 | 不推荐作为主要源 |
| Mistral News RSS（猜测地址） | https://mistral.ai/news/rss.xml | Mistral 新闻 | RSS | 404 | 地址不存在 | 暂不收录 |

### 1.1 GitHub 高增速 AI 项目筛选策略（建议）

1. 用 Search API 按 `created:>{30天前}` + AI 相关 topic/关键词取候选，按 stars 排序。未认证 search 只有 10 次/分钟，每次运行控制在几次查询内；GitHub Actions 可使用自动注入的 `GITHUB_TOKEN`（认证后 search 30 次/分钟）。
2. 过滤噪音：最低星标、最低 fork 数、排除 archived、排除 fork/star 比例极低的疑似刷星仓库、排除营销关键词（实测样本中出现了 “uncensored” 类高星项目）。
3. 增速：Search API 不直接提供增速。建议每天保存星标快照（`data/` 下 JSON），用“今日星标 − 昨日星标”计算日增速；GitHub Trending 页面的 “stars today / this week” 可作为补充。
4. Trending 页面没有官方 API，作为备用，页面改版时降级到 Search API。

---

## 2. X (Twitter) 值得跟踪的账号与免费替代

账号存在性于 2026-12-24 通过 X 公开读取接口核对（只读，未登录任何账号）。**交付项目不依赖付费 X API。**

免费 RSS 桥接实测结果（均不可用）：

| 桥接 | URL | 实测 | 说明 |
|---|---|---|---|
| RSSHub 公共实例 | https://rsshub.app/twitter/user/OpenAI | 404（跳到 google.com/404） | 公共实例不提供该路由 |
| XCancel | https://xcancel.com/OpenAI/rss | 451 | 页面：“XCancel service is suspended … due to a new development in the ongoing legal proceedings” |
| Nitter | https://nitter.net/OpenAI/rss | 410 | 已下线 |
| Nitter 镜像 | https://nitter.poast.org/OpenAI/rss | 连接失败（SSL EOF） | 不可用 |
| x.com 个人页 | https://x.com/OpenAI | 200，但可见文本只有 “X” | 内容靠 JS 加载且需登录态，不适合静态抓取 |

| X 账号 | 核对结果（名称 / 粉丝数） | 免费替代追踪方式（均已实测） |
|---|---|---|
| @OpenAI | OpenAI / 5,762,449 | https://openai.com/news/rss.xml ；https://help.openai.com/en/articles/9624314-model-release-notes |
| @OpenAIDevs | OpenAI Developers / 513,859 | https://github.com/openai/openai-python/releases.atom ；https://github.com/openai/codex/releases.atom |
| @sama | Sam Altman / 6,587,385 | 无等价免费源（个人账号） |
| @AnthropicAI | Anthropic / 2,164,527 | https://www.anthropic.com/news ；https://claude.com/changelog/rss.xml |
| @claudeai | Claude / 2,247,251 | https://claude.com/changelog/rss.xml |
| @GoogleDeepMind | Google DeepMind / 1,690,275 | https://deepmind.google/blog/rss.xml |
| @GoogleAI | Google AI / 2,519,717 | https://blog.google/technology/ai/rss/ |
| @GeminiApp | Google Gemini / 706,236 | https://ai.google.dev/gemini-api/docs/changelog |
| @deepseek_ai | DeepSeek / 1,263,873 | https://api-docs.deepseek.com/updates |
| @xai | xAI / 0，简介 “Now at @SpaceXAI” | https://docs.x.ai/docs/release-notes （@SpaceXAI 在接口中未找到，可能已改名或不可见） |
| @grok | Grok / 9,557,358 | https://docs.x.ai/docs/release-notes |
| @huggingface | Hugging Face / 887,247 | https://huggingface.co/blog/feed.xml ；HF 趋势 API |
| @MistralAI | Mistral / 256,801 | 未找到可用 RSS（猜测地址 404） |
| @AIatMeta | AI at Meta / 912,729 | 未单独实测替代源 |
| @Alibaba_Qwen | Qwen / 339,855 | https://qwenlm.github.io/blog/index.xml （更新停滞）＋ HF 趋势 API |
| @Kimi_Moonshot | Kimi.ai / 403,292 | 未单独实测替代源 |
| @simonw | Simon Willison / 281,564 | https://simonwillison.net/atom/everything/ |
| @karpathy | Andrej Karpathy / 4,565,315 | 无等价免费源 |
| @AndrewYNg | Andrew Ng / 2,041,005 | 无等价免费源 |
| @ylecun | Yann LeCun / 1,444,184 | 无等价免费源 |
| @_akhaliq | AK / 555,054 | https://huggingface.co/api/daily_papers |
| @swyx | swyx / 229,356 | https://www.latent.space/feed |
| @DrJimFan | Jim Fan / 618,218 | 无等价免费源 |
| @ollama | ollama / 199,544 | https://ollama.com/blog/rss.xml ；https://github.com/ollama/ollama/releases.atom |
| @LangChain | LangChain / 283,697 | 未单独实测替代源（@LangChainAI 不存在） |
| @hwchase17 | Harrison Chase / 149,859 | 无等价免费源 |
| @perplexity_ai | Perplexity / 520,838 | 未单独实测替代源 |
| @OfficialLoganK | Logan Kilpatrick / 449,750 | https://ai.google.dev/gemini-api/docs/changelog |
| @rasbt | Sebastian Raschka / 564,145 | https://magazine.sebastianraschka.com/feed |
| @emollick | Ethan Mollick / 455,301 | 无等价免费源 |
| @demishassabis | Demis Hassabis / 1,990,259 | https://deepmind.google/blog/rss.xml |

建议：公司/产品账号基本都能用官方博客、Changelog、GitHub Releases 替代；个人研究者账号没有稳定的免费替代，只能放弃自动追踪或人工查看。若用户愿意自建 RSSHub 实例，可作为后续可选项，但公共实例目前不可靠。

---

## 3. 金融投资赛道

| 信源 | URL | 用途 | 鉴权 | 实测结果 / 样本 | 稳定性说明 | 结论 |
|---|---|---|---|---|---|---|
| Yahoo Chart API（yfinance 底层） | https://query1.finance.yahoo.com/v8/finance/chart/%5EGSPC?range=5d&interval=1d | 全球指数/ETF/汇率/黄金 | 无需 Key | 403，返回“Yahoo 不再对中国大陆提供服务”页面 | 地区限制 | 本机不可用；GitHub Actions 美国节点可能可用，Phase 3 复核 |
| Yahoo Chart（其他标的） | query1 …/%5ENDX、HSTECH.HK、000300.SS、CNY%3DX、GC%3DF、DX-Y.NYB、%5ETNX、SPY | 同上 | 无需 Key | 全部 403（同上） | 同上 | 同上 |
| Yahoo Chart query2 | https://query2.finance.yahoo.com/v8/finance/chart/%5EGSPC?range=5d&interval=1d | 备用域名 | 无需 Key | 403（同上） | 同上 | 同上 |
| Yahoo Chart 非浏览器 UA | 同上（UA 为 python-httpx） | 检查 UA 影响 | 无需 Key | 429 “Edge: Too Many Requests” | — | 同上 |
| Yahoo v7 quote | https://query1.finance.yahoo.com/v7/finance/quote?symbols=%5EGSPC,%5ENDX | 批量报价 | 需要 crumb | 403 | 同上 | 不推荐 |
| yfinance 库 | PyPI yfinance 1.9.0 | Python 封装 | 无需 Key | 安装成功；调用 `Ticker("^GSPC").history` 报 `YFRateLimitError: Too Many Requests. Rate limited.` | 受 Yahoo 限制影响 | 作为 GitHub Actions 上的候选，必须准备回退源 |
| 腾讯行情 | https://qt.gtimg.cn/q=sh000300,hkHSTECH,usINX | 沪深 300、恒生科技、标普 500 | 无需 Key | 200；`v_sh000300="1~沪深300~000300~3929.50~3929.45~3933.50~…"`；`v_usINX="200~标普500~.INX~7378.44~…~2026-12-23 16:31:24~60.37~0.82…"` | 非官方公开接口，GBK 编码 | 推荐（主源之一） |
| 腾讯行情（更多） | https://qt.gtimg.cn/q=usDJI,usIXIC,usINX,hkHSI,sz399006 | 道指、纳斯达克综合等 | 无需 Key | 200；`v_usDJI="200~道琼斯~.DJI~50106.46~…"`、`v_usIXIC="200~纳斯达克~.IXIC~25028.96…"` | 同上 | 推荐 |
| 新浪行情 | https://hq.sinajs.cn/list=sh000300,sz399006,rt_hkHSTECH,gb_$inx | A 股/港股/美股指数 | 无需 Key，需 Referer: https://finance.sina.com.cn | 200；`var hq_str_sh000300="沪深300,3933.4995,3929.4490,3929.4973,…,2026-12-24,15:35:39,00,"`；`hq_str_gb_$inx="标普500指数,7378.4399,0.82,2026-12-24 05:31:44,…"` | 非官方公开接口，GBK 编码 | 推荐（主源之一） |
| 新浪外盘/汇率/美债 | https://hq.sinajs.cn/list=hf_GC,hf_XAU,fx_susdcny,DINIW ；https://hq.sinajs.cn/list=gb_tnx,globalbd_us10yt | 纽约黄金、在岸人民币、美国 10 年期国债 | 同上 | 200；`hq_str_hf_GC="3669.950,,3669.000,…,纽约黄金,0"`；`hq_str_fx_susdcny="18:16:11,6.6790…在岸人民币…"`；`hq_str_globalbd_us10yt="美国10年期国债,5.020,…"`；`gb_tnx` 返回空 | 同上 | 推荐 |
| 中证指数官网 | https://www.csindex.com.cn/csindex-home/perf/index-perf?indexCode=000300&startDate=20261201&endDate=20261224 | 沪深 300 历史日线 | 无需 Key | 200；17 行；最后一行 20261223 close 3929.45，changePct -0.68 | 官方，日频 | 推荐（备用/历史） |
| 东方财富 push2 | https://push2.eastmoney.com/api/qt/stock/get?secid=1.000300&fields=f43,f57,f58,f169,f170,f60 | A 股指数 | 无需 Key | 连续 3 次 502 Bad Gateway（httpx 与 curl 均如此） | 可能拒绝该出口或临时故障 | 暂不启用 |
| 东方财富 push2 批量 | https://push2.eastmoney.com/api/qt/ulist.np/get?secids=1.000300,100.HSTECH,1.000001&fields=f2,f3,f4,f12,f14 | 批量行情 | 无需 Key | 连续 3 次 502 | 同上 | 暂不启用 |
| 东方财富 push2delay | https://push2delay.eastmoney.com/api/qt/stock/get?secid=1.000300&fields=f43,f57,f58,f169,f170,f60 | 延迟行情 | 无需 Key | 502 | 同上 | 暂不启用 |
| 东方财富 K 线 | https://push2his.eastmoney.com/api/qt/stock/kline/get?secid=1.000300&fields1=f1,f2,f3&fields2=f51,f52,f53,f54,f55,f56&klt=101&fqt=1&end=20500101&lmt=5 | 历史 K 线 | 无需 Key | 连接被断开（RemoteProtocolError） | 同上 | 暂不启用 |
| 东方财富资金流 | https://push2.eastmoney.com/api/qt/kamt.rtmin/get?fields1=f1,f2,f3,f4&fields2=f51,f52 | 沪深港通资金 | 无需 Key | 200（自动跳到 push2delay），但不是 Phase 3 必需指标 | — | 可选 |
| akshare | https://pypi.org/pypi/akshare/json | A 股/宏观 Python 库 | 无需 Key | PyPI 200；最新版 1.20.94，requires_python >=3.11.5 | 库本身封装东方财富、新浪等接口；底层源可用性随上面结果变化 | 可选依赖；核心指标建议直接调用新浪/腾讯 |
| FRED CSV：10 年期美债 | https://fred.stlouisfed.org/graph/fredgraph.csv?id=DGS10 | 10 年期美债收益率 | 无需 Key | 带浏览器 UA：httpx/requests 连续 3 次超时，curl 也失败；**默认 UA：200**，`observation_date,DGS10 … 2026-12-21,5.02 / 2026-12-22,5.02` | 稳定，但**必须不用浏览器 UA**；日频，有 1–2 天滞后 | 推荐 |
| FRED CSV：广义美元指数 | https://fred.stlouisfed.org/graph/fredgraph.csv?id=DTWEXBGS | 美元指数替代 | 无需 Key | 浏览器 UA 下 3 次超时；curl 默认 UA 200，最新 `2026-12-18,125.8799` | 更新滞后约一周 | 推荐 |
| FRED CSV：人民币汇率 | https://fred.stlouisfed.org/graph/fredgraph.csv?id=DEXCHUS | 美元/人民币（日频） | 无需 Key | 浏览器 UA 下 3 次超时；curl 默认 UA 200，最新 `2026-12-18,6.7030` | 同上 | 备用 |
| FRED API | https://api.stlouisfed.org/fred/series/observations?series_id=DGS10&file_type=json | 官方 API | 需要 Key | 400 “Variable api_key is not set.” | — | 不使用（用 CSV） |
| Frankfurter 汇率 | https://api.frankfurter.dev/v1/latest?base=USD&symbols=CNY ；https://api.frankfurter.app/latest?from=USD&to=CNY | 汇率备用 | 无需 Key | 200；`{"amount":1.0,"base":"USD","date":"2026-12-23","rates":{"CNY":6.703}}` | 欧洲央行参考汇率，日频 | 推荐（备用） |
| Stooq CSV | https://stooq.com/q/l/?s=%5Espx&f=sd2t2ohlcv&h&e=csv ；xauusd | 指数/黄金备用 | 无需 Key | 连续 3 次 SSL 连接失败（UNEXPECTED_EOF），curl 同样失败 | 该出口无法连接 | 不可用 |
| 财经日历 JSON | https://nfs.faireconomy.media/ff_calendar_thisweek.json | 本周全球财经事件 | 无需 Key | 200；51 条；覆盖 USD 16、EUR 7、JPY 7、GBP 6、CNY 4 等；高影响事件如 “USD Core PCE Price Index m/m” | 第三方镜像 ForexFactory 数据，非官方 | 推荐（注意第三方依赖） |
| 美联储 FOMC 日程 | https://www.federalreserve.gov/monetarypolicy/fomccalendars.htm | FOMC 会议日期 | 无需 Key | 200；页面含 “2026 FOMC Meetings January 27-28 …” | 官方，静态 HTML | 推荐 |
| BLS 发布日程 ICS | https://www.bls.gov/schedule/news_release/bls.ics | 美国劳工数据发布日程 | 无需 Key | 403 Access Denied | 拒绝该出口 | 不可用 |
| Investing 财经日历 | https://www.investing.com/economic-calendar/ | 财经日历 | 无需 Key | 403 | 反爬严格 | 不可用 |
| Nasdaq 财报日历 | https://api.nasdaq.com/api/calendar/earnings?date=2026-12-23 | 财报日历 | 无需 Key | 连续超时（httpx/requests/curl） | 该出口无法连接 | 不可用 |
| 中国货币网中间价页 | https://www.chinamoney.com.cn/chinese/bkccpr/ | 人民币中间价页面 | 无需 Key | 200；页面标题“人民币汇率中间价…” | 数据通过页面脚本加载，未进一步验证接口 | 可选，暂不采用 |

金融指标 → 推荐源映射：

| 指标 | 主源 | 备用 |
|---|---|---|
| 标普 500 | 腾讯 `usINX` | 新浪 `gb_$inx`；（GitHub Actions 上）Yahoo `^GSPC` |
| 纳斯达克综合 | 腾讯 `usIXIC` | Yahoo（待复核）。纳斯达克 100 的腾讯/新浪代码 Phase 0 未验证 |
| 沪深 300 | 腾讯/新浪 `sh000300` | 中证指数官网 |
| 恒生科技 | 腾讯 `hkHSTECH` | 新浪 `rt_hkHSTECH` |
| 10 年期美债收益率 | FRED `DGS10`（默认 UA） | 新浪 `globalbd_us10yt` |
| 美元指数 | FRED `DTWEXBGS` | — |
| 黄金 | 新浪 `hf_GC` | — |
| 美元/人民币 | 新浪 `fx_susdcny` | Frankfurter / FRED `DEXCHUS` |
| 财经日历 | ForexFactory 周历 JSON | FOMC 日程页 |

---

## 4. 网页监控默认目标（AI 厂商 Changelog / Pricing）

静态测试：httpx + 浏览器 UA。“可见文本”指去掉 script/style 后的文本。

| 厂商 | 目标 | URL | 静态 HTTP | 渲染方式判断 | 实测样本 | 结论 |
|---|---|---|---|---|---|---|
| OpenAI | API Changelog | https://platform.openai.com/docs/changelog | 403（连续 3 次） | Cloudflare “Sorry, you have been blocked”；Playwright 同样 403 | “Attention Required! … Sorry, you have been blocked” | 不可用 |
| OpenAI | API Pricing（文档） | https://platform.openai.com/docs/pricing | 403（连续 3 次） | 同上；Playwright 同样 403 | 同上 | 不可用 |
| OpenAI | 开发者文档 Changelog | https://developers.openai.com/api/docs/changelog | 403（连续 3 次） | “Forbidden … iad1::…”；Playwright 同样 403 | — | 不可用 |
| OpenAI | 开发者文档 Pricing | https://developers.openai.com/api/docs/pricing | 403 | 同上 | — | 不可用 |
| OpenAI | 模型发布说明（替代） | https://help.openai.com/en/articles/9624314-model-release-notes | 200，218 KB | 静态可读，可见文本约 43,507 字符 | “Model Release Notes … Updated: 13 hours ago December 23, 2026 Retiring GPT-5.6 Sol and Terra in ChatGPT and Codex…” | **推荐（Changelog 替代）** |
| OpenAI | API 定价（官网） | https://openai.com/api/pricing/ | 200，864 KB，跳转到 openai.com/business/pricing/#api | 可见文本只有席位价（Standard seat $20 / month 等）；API 单价在原始 HTML 脚本数据中：`"Input:\n$8.00 / 1M tokens\n\nCached input:\n$0.40 / 1M tokens\n\nOutput:\n$40.00 / 1M tokens"` | 见左 | **推荐，但需从原始 HTML 提取**；Playwright 访问该页反而遇到 403 “Just a moment...” |
| OpenAI | ChatGPT 定价 | https://openai.com/chatgpt/pricing/ | 403，跳转 chatgpt.com/pricing | 拒绝 | “Unable to load site” | 不可用 |
| OpenAI | 新闻 RSS | https://openai.com/news/rss.xml | 200 | RSS | 最新 2026-12-23 | 推荐 |
| OpenAI | 状态页历史 | https://status.openai.com/history.rss | 200 | RSS，96 条 | 最新 “Elevated errors and latency across several APIs” | 可选 |
| Anthropic | API Release Notes | https://docs.anthropic.com/en/release-notes/api | 200，但跳转到 claude.com/app-unavailable-in-region | 地区不可用页；Playwright 同样 | “App unavailable in region” | 本机不可用；美国 runner 待复核 |
| Anthropic | API Release Notes（新域名） | https://platform.claude.com/docs/en/release-notes/overview ；https://docs.claude.com/en/release-notes/api | 200，同样跳到地区不可用页 | 同上 | 同上 | 同上 |
| Anthropic | API 定价文档 | https://docs.anthropic.com/en/docs/about-claude/pricing ；https://platform.claude.com/docs/en/about-claude/pricing ；https://docs.claude.com/en/docs/about-claude/pricing | 200，同样跳到地区不可用页 | 同上 | 同上 | 同上 |
| Anthropic | 文档 Markdown 版 | https://platform.claude.com/docs/en/release-notes/overview.md ；https://platform.claude.com/docs/en/about-claude/pricing.md | 200，同样跳到地区不可用页 | 同上 | 同上 | 同上 |
| Anthropic | 文档索引 llms.txt | https://docs.anthropic.com/llms.txt | 200，跳到 platform.claude.com/docs/llms.txt，text/plain | 静态 | 列出 Pricing、Release notes 等文档链接 | 可作索引，但正文页仍受限 |
| Anthropic | Claude 产品 Release Notes | https://docs.anthropic.com/en/release-notes/claude-apps | 404（跳到 support.claude.com） | — | — | 不用 |
| Anthropic | Claude Changelog（替代） | https://support.claude.com/en/articles/12138966-release-notes → https://claude.com/changelog | 200，869 KB | 静态可读，可见文本约 9,729 字符；Playwright 渲染 6,146 字符 | “Dec 19, 2026 … Also shipped this week: December 14–18 …” | **推荐** |
| Anthropic | Claude Changelog RSS | https://claude.com/changelog/rss.xml | 200 | RSS，50 条 | 最新 “The experimental advisor in Claude Code turns off in January”（2026-12-22） | **推荐** |
| Anthropic | 定价页 | https://www.anthropic.com/pricing → https://claude.com/pricing | 200，1.49 MB | 静态可读，可见文本约 24,807 字符 | “Pricing Individual Team & Enterprise API Free Try Claude $0 …” | 推荐（套餐定价；API 单价是否完整在此页未逐项核对） |
| Anthropic | Newsroom | https://www.anthropic.com/news | 200 | 静态可读 | “Dec 21, 2026 Introducing Claude Opus 5.6 and Claude Sonnet 5.6” | 推荐 |
| Anthropic | 状态页 | https://status.anthropic.com/history.rss → status.claude.com | 200 | RSS | “Claude Status - Incident History” | 可选 |
| Anthropic | Claude Code CHANGELOG | https://raw.githubusercontent.com/anthropics/claude-code/main/CHANGELOG.md | 200 | Markdown | “# Changelog ## 2.1.358 …” | 推荐（Claude Code） |
| Google | Gemini API Changelog | https://ai.google.dev/gemini-api/docs/changelog → https://aistudio.google.com/docs/changelog | 200，167 KB | 可见文本仅 45 字符（标题）；正文以 Markdown 嵌在原始 HTML：`## December 18, 2026 … Gemini Helium (gemini-helium) generally available`；Playwright 渲染后可见文本 72,842 字符 | 见左 | **推荐**：静态提取嵌入内容即可，Playwright 可选 |
| Google | Gemini API Pricing | https://ai.google.dev/gemini-api/docs/pricing → aistudio.google.com/docs/pricing | 200，228 KB | 可见文本仅 60 字符；原始 HTML 含 `Paid Tier, per 1M tokens in USD … Input price … $4.00`；Playwright 渲染后 52,208 字符 | 见左 | **推荐**，同上 |
| Google | Gemini 弃用说明 | https://ai.google.dev/gemini-api/docs/deprecations | 200 | 同上类型 | 标题 “Gemini deprecations” | 可选 |
| Google | .md 后缀 | https://ai.google.dev/gemini-api/docs/changelog.md ；pricing.md | 200，但返回的是 HTML 页面 | — | — | 无额外价值 |
| DeepSeek | Change Log | https://api-docs.deepseek.com/updates → /updates/ | 200，61 KB | 静态可读，可见文本约 22,579 字符 | “Change Log Date: 2026-12-14 DeepSeek-V4.1-Flash-1214 Update…” | **推荐** |
| DeepSeek | Change Log Markdown | https://api-docs.deepseek.com/updates.md | 200，text/markdown | 直接 Markdown | “# Change Log *** ## Date: 2026-12-14 ### DeepSeek-V4.1-Flash-1214 Update” | 推荐（最干净） |
| DeepSeek | Models & Pricing | https://api-docs.deepseek.com/quick_start/pricing → 末尾带 / | 200，30 KB | 静态可读 | 标题 “Models & Pricing \| DeepSeek API Docs”，含 1M / PRICE 字样 | **推荐** |
| DeepSeek | 状态页 | https://status.deepseek.com/ | 200 | 静态可读 | “Everything is running smoothly” | 可选 |
| xAI | Release notes | https://docs.x.ai/docs/release-notes → https://docs.grok.com/developers/release-notes | 200，497 KB | 静态可读，可见文本约 18,230 字符 | 标题 “Release notes \| SpaceXSI Docs” | **推荐** |
| xAI | Release notes Markdown | https://docs.x.ai/docs/release-notes.md → docs.grok.com | 200，text/markdown | 直接 Markdown | “# Release notes ## December ### Ramp limits …” | 推荐 |
| xAI | Models & pricing | https://docs.x.ai/docs/models → docs.grok.com/developers/models | 200 | 静态可读 | “grok-4.7 … Context 500k tokens Input $2.00 / 1M tokens Output $6.00 / 1M tokens” | **推荐** |
| xAI | API 产品页 | https://x.ai/api → https://grok.com/product/api | 200 | 静态可读 | “Grok API … one usage-based API” | 可选 |
| xAI | 状态页 | https://status.x.ai/ | 200 | 静态 | “SpaceXSI Status” | 可选 |

Playwright 结论：本轮没有任何页面“静态拿不到、Playwright 能拿到”。Playwright 能渲染 Gemini 页面，但 Gemini 的正文本来就在原始 HTML 里；OpenAI 文档站和 Anthropic 开发者文档在 Playwright 下同样被拦或跳转。因此 Phase 2 可以默认 HTTP，把 Playwright 作为可选回退。

---

## 5. 失败与替代汇总

| 失败源 | 现象 | 尝试次数 | 替代 |
|---|---|---|---|
| Yahoo Chart / yfinance | 403 中国大陆不可访问页；非浏览器 UA 429；yfinance 报 Rate limited | 每个 URL 1 次（原因明确为地区限制）+ 库调用 1 次 | 腾讯 qt.gtimg.cn、新浪 hq.sinajs.cn、中证指数；GitHub Actions 上再复核 Yahoo |
| FRED CSV（浏览器 UA） | 读取超时 | 3 | 改用默认 UA 即 200（同一 URL） |
| 东方财富 push2 / push2his | 502 / 连接断开 | 3 | 新浪、腾讯、中证指数 |
| Stooq | SSL 连接失败 | 3 | 新浪外盘 hf_GC、FRED |
| BLS / Investing / Nasdaq 日历 | 403 / 403 / 超时 | 1–3 | ForexFactory 周历 JSON、FOMC 日程页 |
| OpenAI platform/developers 文档 Changelog & Pricing | 403 拦截 | 3 | help.openai.com 模型发布说明、openai.com/news/rss.xml、openai.com/api/pricing/（原始 HTML）、openai-python releases.atom |
| Anthropic 开发者文档 | 跳转地区不可用页 | 每个 URL 1 次（原因明确） | claude.com/changelog（+RSS）、claude.com/pricing、anthropic.com/news、anthropic-sdk-python releases.atom |
| Anthropic News RSS 猜测地址 | 404 | 1 | anthropic.com/news 页面、claude.com/changelog/rss.xml |
| X RSS 桥接（RSSHub / XCancel / Nitter） | 404 / 451 / 410 / 连接失败 | 各 1 | 官方博客、Changelog、GitHub Releases |
| Qwen 博客 RSS | 可访问但 2025-09 后未更新 | 1 | HF 趋势 API |

---

## 6. 待确认问题 —— 用户答复（2026-12-24，Phase 0 验收）

1. **纳斯达克 100**：先用已测通的综合指数（腾讯 `usIXIC`）；Phase 3 在 GitHub Actions 美国节点再视情况补充纳斯达克 100。
2. **Yahoo/yfinance 与 Anthropic 开发者文档**：同意先用替代源；等上 GitHub Actions 美国节点后再复核。
3. **财经日历**：接受 ForexFactory 周历 JSON；实现时加超时与异常跳过保护，并保留 FOMC 官方页兜底。
4. **X 个人研究者账号**：接受不自动追踪；坚持完全免费、稳定的官方/开源替代源。

另有 2 点开发优化（已在 Phase 1 落实）：
- 精简主 `requirements.txt`（移除 akshare；playwright / yfinance 移至 `requirements-optional.txt`）；DeepSeek 用 httpx 调官方 OpenAI 兼容接口。
- GitHub Search URL 用 `q_template` 字面量 `>` 一次编码；`sources.yaml` / `monitors.yaml` 分工见各自文件头注释；DeepSeek / xAI 监控优先 `markdown_url`。
